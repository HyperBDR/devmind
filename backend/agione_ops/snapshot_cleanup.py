"""Bound retention cleanup without loading immutable snapshot payloads."""

import logging
from contextlib import contextmanager
from datetime import timedelta
from threading import Lock
from time import monotonic

from django.conf import settings
from django.core.cache import cache
from django.db import connection, models, transaction
from django.db.models import Case, Exists, OuterRef, Subquery, Value, When
from django.utils import timezone

from agione_ops.native_sync_models import (
    NativePublishedSnapshot,
    NativeSnapshotChunk,
    NativeSnapshotLease,
)

logger = logging.getLogger(__name__)

_BATCH_SIZE = 50
_MAX_BATCHES = 4
_RUN_BUDGET_SECONDS = 45
_COOLDOWN_KEY = "agione:snapshot-cleanup:cooldown"
_ATTEMPTS_KEY = "agione:snapshot-cleanup:unfinished"
_COOLDOWN_SECONDS = 300
_FAILURE_LIMIT = 3
_ATTEMPTS_SECONDS = 7 * 86400
_PAUSE_SECONDS = 2 * 86400
_local_lock = Lock()


@contextmanager
def _cleanup_slot():
    """Try an independent session lock without holding a long transaction."""
    if connection.vendor == "postgresql":
        acquire = "SELECT pg_try_advisory_lock(%s, %s)"
        release = "SELECT pg_advisory_unlock(%s, %s)"
        params = (0x4147494F, 101)
    elif connection.vendor == "mysql":
        acquire = "SELECT GET_LOCK(%s, 0)"
        release = "SELECT RELEASE_LOCK(%s)"
        params = ("devmind_agione_snapshot_cleanup",)
    else:
        acquired = _local_lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                _local_lock.release()
        return

    with connection.cursor() as cursor:
        cursor.execute(acquire, params)
        acquired = cursor.fetchone()[0] == 1
    session = connection.connection
    try:
        yield acquired
    finally:
        if acquired and connection.connection is session:
            with connection.cursor() as cursor:
                cursor.execute(release, params)


@contextmanager
def _cleanup_transaction(deadline):
    """Limit PostgreSQL statements even if the task process is lost."""
    with transaction.atomic():
        if connection.vendor == "postgresql":
            remaining_ms = max(1, int((deadline - monotonic()) * 1000))
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    [str(remaining_ms)],
                )
        yield


def _expired_snapshots(now, days, manual_days):
    """Filter by source-specific retention, current leases and latest ID."""
    snapshots = NativePublishedSnapshot.objects.all()
    latest = snapshots.filter(
        version__connection_id=OuterRef("version__connection_id"),
    ).order_by("-version__published_at", "-pk").values("pk")[:1]
    active_lease = NativeSnapshotLease.objects.filter(
        version_id=OuterRef("pk"), expires_at__gt=now,
    )
    cutoff = Case(
        When(
            version__coverage__trigger="manual",
            then=Value(now - timedelta(days=manual_days)),
        ),
        default=Value(now - timedelta(days=days)),
    )
    return snapshots.filter(
        ~Exists(active_lease), version__published_at__lt=cutoff,
    ).exclude(pk=Subquery(latest))


def _delete_snapshot(version_id, days, manual_days, deadline):
    """Lock the leased row, recheck it, and delete payloads together."""
    skip_locked = connection.features.has_select_for_update_skip_locked
    with _cleanup_transaction(deadline):
        locked = (
            NativePublishedSnapshot.objects.filter(pk=version_id)
            .select_for_update(skip_locked=skip_locked)
            .values_list("pk", flat=True)
            .first()
        )
        if locked is None or not _expired_snapshots(
            timezone.now(), days, manual_days,
        ).filter(pk=version_id).exists():
            return 0

        # Only retention cleanup may bypass the immutable manager.
        models.QuerySet(
            model=NativeSnapshotChunk, using=connection.alias,
        ).only("pk").filter(version_id=version_id).delete()
        count, _ = models.QuerySet(
            model=NativePublishedSnapshot, using=connection.alias,
        ).only("pk").filter(pk=version_id).delete()
        return count


def _sweep(deadline):
    """Examine each candidate at most once, with bounded pages and time."""
    days = getattr(settings, "AGIONE_OPS_SNAPSHOT_RETENTION_DAYS", 90)
    manual_days = getattr(
        settings, "AGIONE_OPS_MANUAL_SNAPSHOT_RETENTION_DAYS", 30,
    )
    if type(days) is not int or days < 30:
        days = 90
    if type(manual_days) is not int or manual_days < 7:
        manual_days = 30

    examined = []
    removed = 0
    for _ in range(_MAX_BATCHES):
        if monotonic() >= deadline:
            return removed, len(examined), "time_budget"
        with _cleanup_transaction(deadline):
            ids = list(
                _expired_snapshots(timezone.now(), days, manual_days)
                .exclude(pk__in=examined)
                .order_by("version__published_at", "pk")
                .values_list("pk", flat=True)[:_BATCH_SIZE]
            )
        for version_id in ids:
            if monotonic() >= deadline:
                return removed, len(examined), "time_budget"
            examined.append(version_id)
            removed += _delete_snapshot(
                version_id, days, manual_days, deadline,
            )
        if len(ids) < _BATCH_SIZE:
            return removed, len(examined), "complete"
    return removed, len(examined), "batch_limit"


def _skip(task_id, reason):
    """Report skipped delivery without marking it as a failure."""
    logger.info(
        "AGIOne snapshot cleanup skipped task_id=%s reason=%s",
        task_id, reason,
    )
    return 0


def run_snapshot_cleanup(task_id):
    """Admit at most one bounded cleanup and remember interrupted runs."""
    started = monotonic()
    with _cleanup_slot() as acquired:
        if not acquired:
            return _skip(task_id, "locked")
        if not cache.add(_COOLDOWN_KEY, True, timeout=_COOLDOWN_SECONDS):
            return _skip(task_id, "cooldown")
        unfinished = cache.get(_ATTEMPTS_KEY, 0)
        if unfinished == "paused":
            return _skip(task_id, "paused")
        if unfinished >= _FAILURE_LIMIT:
            cache.set(_ATTEMPTS_KEY, "paused", timeout=_PAUSE_SECONDS)
            logger.error(
                "AGIOne snapshot cleanup paused task_id=%s "
                "reason=consecutive_failures unfinished=%s seconds=%s",
                task_id, unfinished, _PAUSE_SECONDS,
            )
            return 0

        # A killed child cannot report failure, but leaves this marker.
        cache.set(
            _ATTEMPTS_KEY, unfinished + 1, timeout=_ATTEMPTS_SECONDS,
        )
        removed, examined, reason = _sweep(started + _RUN_BUDGET_SECONDS)
        cache.delete(_ATTEMPTS_KEY)
        logger.info(
            "AGIOne snapshot cleanup task_id=%s reason=%s examined=%s "
            "removed=%s elapsed_ms=%s",
            task_id, reason, examined, removed,
            round((monotonic() - started) * 1000),
        )
        return removed
