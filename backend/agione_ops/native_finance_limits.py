"""Bound upstream finance reads for each authorized Operator connection."""

import time
from contextlib import contextmanager
from threading import Lock
from uuid import uuid4

from django.core.cache import cache

from agione_ops.client import AgioneOpsError
from agione_ops.collection_diagnostics import safe_diagnostic
from agione_ops.query_cache import release_cache_lease

FINANCE_MAX_SECONDS = 1200
COOLDOWN_SECONDS = 120


def retryable_finance_error(error):
    """Use the observed HTTP status, not DevMind's outward HTTP status."""
    status = safe_diagnostic(getattr(error, "diagnostic", None)).get(
        "http_status"
    )
    if error.code in {"SOURCE_AUTH_FAILED", "SOURCE_FORBIDDEN"}:
        return False
    return status in {429, 500, 502, 503, 504} or error.code in {
        "SOURCE_TIMEOUT", "SOURCE_UNREACHABLE", "SOURCE_UNAVAILABLE",
    }


class CurrentOverviewCircuit:
    """Stop new monthly requests after three consecutive transient errors."""

    def __init__(self, key):
        self.key = key
        self.paused = cache.get(key)
        self.probe = self.paused is not None
        self.tripped = self.probe and time.time() < self.paused[0]
        self.probe_index = self.paused[2] if self.probe else 0
        self.failures = 0
        self.lock = Lock()

    def check(self):
        if self.tripped:
            error = AgioneOpsError("FINANCE_CURRENT_COOLDOWN", status_code=503)
            error.diagnostic = dict(self.paused[1])
            raise error

    def record(self, error=None):
        with self.lock:
            if self.tripped:
                return
            if error is None:
                self.failures = 0
                if self.probe:
                    cache.delete(self.key)
                    self.paused = None
                    self.probe = False
                return
            self.failures += 1
            if self.probe or self.failures >= 3:
                self.tripped = True
                self.paused = (
                    time.time() + COOLDOWN_SECONDS,
                    safe_diagnostic(error.diagnostic),
                    self.probe_index + int(self.probe),
                )
                cache.set(self.key, self.paused, timeout=86400)


@contextmanager
def finance_collection_slot(operator):
    """Share one in-flight customer pool across tasks for this Operator."""
    key = (
        f"agione:finance-current:v1:{operator.pk}:"
        f"{operator.config_version}:{operator.credential_version}"
    )
    lease = f"{key}:flight"
    owner = uuid4().hex
    try:
        acquired = cache.add(lease, owner, timeout=FINANCE_MAX_SECONDS + 120)
    except Exception:
        raise AgioneOpsError(
            "FINANCE_LIMIT_UNAVAILABLE", status_code=503,
        ) from None
    if not acquired:
        raise AgioneOpsError("FINANCE_REFRESH_BUSY", status_code=503)
    try:
        try:
            circuit = CurrentOverviewCircuit(key)
        except Exception:
            raise AgioneOpsError(
                "FINANCE_LIMIT_UNAVAILABLE", status_code=503,
            ) from None
        circuit.check()
        yield circuit
    finally:
        release_cache_lease(lease, owner)
