"""Native background collection with resumable shards and atomic publication."""

import hashlib
import json
import logging
import math
import re
import sys
import time
from bisect import bisect_left
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from datetime import timedelta
from itertools import islice
from threading import Lock
from time import perf_counter
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.fields.json import KeyTransform
from django.utils import timezone
from rest_framework.exceptions import APIException

from agione_ops.client import AgioneOpsError
from agione_ops.models import ConnectionGrant, DatasetVersion, SourceConnection
from agione_ops.models import SyncRun
from agione_ops.native_analytics import (
    business_text, entity, normalize_log, parse_time, tenant_display_name, token,
)
from agione_ops.native_finance import amount
from agione_ops.native_client import NativeClient
from agione_ops.native_sync_models import (
    NativePublishedSnapshot, NativeStagedRecord, NativeSyncShard,
    NativeSyncState,
)
from agione_ops.permissions import get_connection_for

logger = logging.getLogger(__name__)

ROW_FIELDS = frozenset({
    "record_id", "customer_id", "model_id", "user_id", "project_id",
    "subject_type", "occurred_at", "result", "input_tokens",
    "output_tokens", "total_tokens", "failureKey", "latencyState",
})
RETRY_CODES = frozenset({
    "SOURCE_TIMEOUT", "SOURCE_RATE_LIMITED", "SOURCE_UNAVAILABLE",
    "SOURCE_UNREACHABLE", "SOURCE_REJECTED",
    "SOURCE_CHANGED_DURING_PAGING", "SOURCE_INCOMPLETE_PAGING",
    "NATIVE_SYNC_DEADLINE",
})
FINANCE_FIELDS = frozenset({
    "available", "readOnly", "mode", "independentOfFilters", "scopeLabel",
    "totalCustomers", "coveredCustomers", "balanceCustomers",
    "cycleCustomers", "accountCount", "requestedMonth",
    "balanceDistributions", "periodSummaries", "balances", "cycles",
    "trend", "trendTotal", "trendCustomers", "trendReason", "oldestReadAt",
    "latestReadAt", "fetchedAt", "partial", "nextOffset",
    "processedCustomers", "offset", "latestObservations", "coverageBasis",
    "reason", "customerFinance", "classificationVersion",
    "balanceSnapshotOnly",
})


@contextmanager
def _timed(timings, stage):
    if timings is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        timings[stage] = timings.get(stage, 0) + (perf_counter() - started)


def _worker_peak_rss_kib():
    """Report the process high-water mark, not an isolated attempt peak."""
    try:
        from resource import RUSAGE_SELF, getrusage
    except ImportError:
        return None
    peak = getrusage(RUSAGE_SELF).ru_maxrss
    return peak // 1024 if sys.platform == "darwin" else peak


def digest(data):
    """Digest only canonical normalized JSON, never transport payloads."""
    encoder = json.JSONEncoder(
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    )
    result = hashlib.sha256()
    for chunk in encoder.iterencode(data):
        result.update(chunk.encode("utf-8"))
    return result.hexdigest()


def digest_snapshot_rows(metadata, rows):
    """Hash canonical snapshot JSON without retaining all rows in memory."""
    if "rows" in metadata:
        raise ValueError("Snapshot metadata must not contain rows")
    encoder = json.JSONEncoder(
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    )
    result = hashlib.sha256()

    def write(value):
        for chunk in encoder.iterencode(value):
            result.update(chunk.encode("utf-8"))

    result.update(b"{")
    for index, key in enumerate(sorted((*metadata.keys(), "rows"))):
        if index:
            result.update(b",")
        write(key)
        result.update(b":")
        if key != "rows":
            write(metadata[key])
            continue
        result.update(b"[")
        for row_index, row in enumerate(rows):
            if row_index:
                result.update(b",")
            write(row)
        result.update(b"]")
    result.update(b"}")
    return result.hexdigest()


def validate_snapshot_data(data, content_digest):
    """Reject unknown persisted fields and credential-like free-form data."""
    def invalid():
        raise ValidationError("Invalid normalized native snapshot.")

    if isinstance(data, dict) and "chunkDigests" in data:
        from agione_ops.snapshot_chunks import valid_chunk_reference

        hashes = data["chunkDigests"]
        if (data.get("rows") != [] or not isinstance(hashes, list)
                or not all(valid_chunk_reference(x) for x in hashes)
                or digest(data) != content_digest):
            invalid()
        header = dict(data)
        del header["chunkDigests"]
        return validate_snapshot_data(header, digest(header))
    if not isinstance(data, dict) or set(data) not in ({
        "metadata", "rows", "customers", "models",
    }, {
        "metadata", "rows", "customers", "models", "finance",
    }):
        invalid()
    if digest(data) != content_digest:
        invalid()
    metadata = data["metadata"]
    if not isinstance(metadata, dict) or set(metadata) != {
        "configVersion", "credentialVersion", "roleState", "collectedAt",
    }:
        invalid()
    if any(type(metadata[x]) is not int or metadata[x] < 1 for x in (
        "configVersion", "credentialVersion",
    )) or metadata["roleState"] not in {"verified", "not_verified"}:
        invalid()
    parse_time(metadata["collectedAt"])
    if "finance" in data:
        finance = data["finance"]
        version = finance.get("classificationVersion") if isinstance(finance, dict) else None
        if version is not None and (
            not isinstance(version, str) or not re.fullmatch(r"[0-9a-f]{64}", version)
        ):
            invalid()
        if (
            not isinstance(finance, dict)
            or not set(finance).issubset(FINANCE_FIELDS)
            or not {
                "available", "readOnly", "mode", "balanceDistributions",
                "periodSummaries", "balances", "cycles", "trend",
            }.issubset(finance)
            or finance["mode"] != "snapshot"
            or not isinstance(finance["trend"], list)
            or len(finance["trend"]) > 62
            or len(json.dumps(finance, ensure_ascii=True)) > 262144
        ):
            invalid()
        if "balanceSnapshotOnly" in finance and (
            finance["balanceSnapshotOnly"] is not True
            or finance.get("partial") is not True
        ):
            invalid()
        for row in finance["trend"]:
            if (
                not isinstance(row, dict)
                or set(row) not in (
                    {"date", "value"}, {"date", "value", "topUp"},
                )
                or not isinstance(row["date"], str)
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", row["date"])
                or amount(row["value"]) is None or amount(row["value"]) < 0
                or (row.get("topUp") is not None and (
                    amount(row["topUp"]) is None or amount(row["topUp"]) < 0
                ))
            ):
                invalid()
        shapes = (
            ("balanceDistributions", {
                "unit", "threshold", "healthyCustomers", "lowCustomers",
                "zeroCustomers", "negativeCustomers",
                "belowThresholdCustomers", "negativeTotal",
            }),
            ("periodSummaries", {
                "period", "unit", "topUp", "consumed", "adjustment",
                "roundOff", "consumingCustomers", "topUpCustomers",
                "coveredCustomers",
            }),
            ("balances", {"unit", "value"}),
            ("cycles", {"period", "unit", "value"}),
        )
        for field, keys in shapes:
            if not isinstance(finance[field], list) or any(
                not isinstance(row, dict) or (
                    set(row) != keys and not (
                        field == "balanceDistributions"
                        and set(row) == keys | {"normalCustomers"}
                    )
                )
                for row in finance[field]
            ):
                invalid()
        customer_finance = finance.get("customerFinance", {})
        if not isinstance(customer_finance, dict):
            invalid()
        for customer_id, value in customer_finance.items():
            entity(customer_id)
            if not isinstance(value, dict) or set(value) not in (
                {"accounts", "overview"},
                {"accounts", "overview", "recharge", "rechargeError"},
            ):
                invalid()
            recharge = value.get("recharge")
            error = value.get("rechargeError")
            if error is not None and (not isinstance(error, str) or not
                                      re.fullmatch(r"[A-Z_0-9]{1,80}", error)):
                invalid()
            if recharge is not None:
                if (not isinstance(recharge, dict) or set(recharge) != {
                    "orders", "successfulCount", "paidTotals",
                } or type(recharge["successfulCount"]) is not int
                    or recharge["successfulCount"] < 0
                    or not isinstance(recharge["orders"], list)
                    or len(recharge["orders"]) > min(5, recharge["successfulCount"])
                    or not isinstance(recharge["paidTotals"], list)
                    or len(recharge["paidTotals"]) > 100):
                    invalid()
                for row in recharge["paidTotals"]:
                    if (not isinstance(row, dict) or set(row) != {"currency", "amount"}
                        or not isinstance(row["currency"], str)
                        or not re.fullmatch(r"[A-Z]{1,16}", row["currency"])
                        or amount(row["amount"]) is None or amount(row["amount"]) < 0):
                        invalid()
                for row in recharge["orders"]:
                    if (not isinstance(row, dict) or set(row) != {
                        "orderNo", "payAmt", "payCurrency", "payChannel", "payTime",
                    } or not isinstance(row["orderNo"], str)
                        or not 1 <= len(row["orderNo"]) <= 100
                        or not isinstance(row["payCurrency"], str)
                        or not re.fullmatch(r"[A-Z]{1,16}", row["payCurrency"])
                        or amount(row["payAmt"]) is None or amount(row["payAmt"]) < 0
                        or (row["payChannel"] is not None and (
                            not isinstance(row["payChannel"], str)
                            or len(row["payChannel"]) > 100))
                        or (row["payTime"] is not None and (
                            isinstance(row["payTime"], bool)
                            or not isinstance(row["payTime"], (int, str))
                            or len(str(row["payTime"])) > 40))):
                        invalid()
            if not isinstance(value["accounts"], list) or any(
                not isinstance(account, dict)
                or set(account) != {
                    "accountPurpose", "currency", "balance",
                }
                or account["accountPurpose"] != "USER_AVAILABLE"
                or not isinstance(account["currency"], str)
                or amount(account["balance"]) is None
                for account in value["accounts"]
            ):
                invalid()
            overview = value["overview"]
            allowed_overview = {
                "currentCycle", "cycleTopUpCredit",
                "cycleConsumedCredit", "cycleAdjustmentCredit",
                "cycleRoundOffCredit",
            }
            if (
                not isinstance(overview, dict)
                or not set(overview).issubset(allowed_overview)
                or (
                    overview
                    and not isinstance(overview.get("currentCycle"), str)
                )
                or any(
                    amount(item) is None
                    for key, item in overview.items()
                    if key != "currentCycle"
                )
            ):
                invalid()
    if not isinstance(data["customers"], dict):
        invalid()
    for key, value in data["customers"].items():
        entity(key)
        if not isinstance(value, dict) or set(value) != {
            "name", "organizationName",
        }:
            invalid()
        for label in value.values():
            if (
                label is not None
                and business_text(label, allow_email=True) != label
            ):
                invalid()
    if not isinstance(data["models"], dict):
        invalid()
    for key, value in data["models"].items():
        entity(key)
        if business_text(value) != value:
            invalid()
    if not isinstance(data["rows"], list):
        invalid()
    seen = set()
    for row in data["rows"]:
        if not isinstance(row, dict) or set(row) != ROW_FIELDS:
            invalid()
        entity(row["record_id"])
        if row["record_id"] in seen:
            invalid()
        seen.add(row["record_id"])
        for field in ("customer_id", "model_id", "user_id", "project_id"):
            entity(row[field], optional=True)
        if row["customer_id"] not in data["customers"]:
            invalid()
        parse_time(row["occurred_at"])
        if row["result"] not in {"SUCCESS", "FAILURE", "UNKNOWN"}:
            invalid()
        if row["subject_type"] not in {"USER", "PROJECT"}:
            invalid()
        if row["latencyState"] != "UNIT_UNCONFIRMED":
            invalid()
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            if row[key] is not None and token(row[key]) is None:
                invalid()

        if not isinstance(row["failureKey"], str) or not re.fullmatch(
            r"(?:NOT_APPLICABLE|UNKNOWN|source:[A-Za-z0-9_:-]{1,60})",
            row["failureKey"],
        ):
            invalid()


def require_native(connection):
    """A native gate is separate from, never a relaxation of synthetic gates."""
    if getattr(settings, "AGIONE_OPS_NATIVE_ENABLED", False) is not True:
        raise AgioneOpsError("NATIVE_DISABLED", status_code=503)
    if connection.source_kind != "native" or not connection.enabled:
        raise AgioneOpsError("SOURCE_KIND_FORBIDDEN", status_code=403)
    if not connection.endpoint or not connection.expected_tenant_id:
        raise AgioneOpsError("SOURCE_NOT_CONFIGURED", status_code=503)


def authorize_native_run(run, connection):
    """Reload active-user and grant authority at each checkpoint/publication."""
    require_native(connection)
    user = get_user_model().objects.filter(pk=run.initiated_by_id).first()
    if user is None or not user.is_active:
        raise AgioneOpsError("ACCESS_REVOKED", status_code=403)
    try:
        get_connection_for(user, connection.pk, "run_sync")
    except APIException:
        raise AgioneOpsError("ACCESS_REVOKED", status_code=403) from None
    grant = ConnectionGrant.objects.filter(
        connection=connection, user=user, can_sync=True,
    ).first()
    if grant is None or grant.revision != run.grant_revision:
        raise AgioneOpsError("ACCESS_REVOKED", status_code=403)
    if (
        connection.config_version != run.config_version
        or connection.credential_version != run.credential_version
    ):
        raise AgioneOpsError("CONFIGURATION_CHANGED", status_code=409)


def _setting(name, default, minimum, maximum):
    value = getattr(settings, name, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise AgioneOpsError("NATIVE_SYNC_CONFIG_INVALID", status_code=503)
    return value


def _identity(client, connection, checkpoint=None):
    previous_guard = getattr(client, "io_guard", None)
    if checkpoint is not None:
        client.io_guard = lambda: checkpoint("identity")
    try:
        value = client.identity()
    finally:
        if checkpoint is not None:
            client.io_guard = previous_guard
    if not isinstance(value, dict) or any(
        value.get(key) != getattr(connection, field)
        for key, field in (
            ("tenant_id", "expected_tenant_id"),
            ("platform", "platform"),
            ("principal_kind", "principal_kind"),
        )
    ):
        raise AgioneOpsError("SOURCE_IDENTITY_MISMATCH", status_code=403)
    return value


@contextmanager
def _owned_run(run):
    """Fence writes from workers that no longer own this run."""
    from agione_ops.sync import _assert_lease

    with transaction.atomic():
        connection = SourceConnection.objects.select_for_update().get(
            pk=run.connection_id,
        )
        current = SyncRun.objects.select_for_update().get(pk=run.pk)
        _assert_lease(connection, current, run._token, run._epoch)
        authorize_native_run(current, connection)
        yield


def _prepare(run, connection, client, checkpoint, read_page=None):
    """Persist directory/model versions before starting call-log shards."""
    get = read_page or client.get
    with _owned_run(run):
        state, _ = NativeSyncState.objects.get_or_create(run=run)
    if not state.directory_complete:
        checkpoint("directory")
        operator = connection.principal_kind == "operator"
        key = "tenantId" if operator else "customerTenantId"
        path = "/coperation/tenant/" + (
            "op-customers" if operator else "provider-customers"
        )
        directory, seen, total = {}, set(), None
        for page in range(1, 101):
            checkpoint("directory")
            raw = get(path, {
                **({"identityCode": "EU"} if operator else {}),
                "pageIndex": page, "pageSize": 50,
            })
            checkpoint("directory")
            if not isinstance(raw, dict):
                raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
            rows, current_total = raw.get("data"), raw.get("total")
            if (
                not isinstance(rows, list) or len(rows) > 50
                or type(current_total) is not int
                or not 0 <= current_total <= 5000
            ):
                raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
            if total is None:
                total = current_total
            elif total != current_total:
                raise AgioneOpsError("SOURCE_CHANGED_DURING_PAGING")
            for row in rows:
                if not isinstance(row, dict):
                    raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
                cid = entity(row.get(key))
                if cid in seen:
                    raise AgioneOpsError("SOURCE_DUPLICATE_PAGE")
                seen.add(cid)
                directory[cid] = {
                    "name": tenant_display_name(row, cid, allow_email=True),
                    "organizationName": business_text(
                        row.get("organizationName"),
                    ),
                }
            if len(seen) == total:
                break
            if not rows or len(seen) > total:
                raise AgioneOpsError("SOURCE_INCOMPLETE_PAGING")
        else:
            raise AgioneOpsError("SOURCE_PAGE_LIMIT")
        count = len(directory)
        if not operator:
            cid = entity(connection.expected_tenant_id)
            directory.setdefault(cid, {"name": cid, "organizationName": None})
        checkpoint("models")
        raw_models = get("/xapi/observability/models/options")
        checkpoint("models")
        if not isinstance(raw_models, list) or len(raw_models) > 10000:
            raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
        models = {}
        for row in raw_models:
            if not isinstance(row, dict):
                raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
            mid = entity(row.get("modelId", row.get("id")))
            if mid in models:
                raise AgioneOpsError("SOURCE_DUPLICATE_DIRECTORY")
            models[mid] = business_text(
                row.get("metaModelName") or row.get("modelName"), mid,
            )
        state.directory = directory
        state.directory_count = count
        state.model_names = models
        state.directory_complete = True
        with _owned_run(run):
            state.save()
    with _owned_run(run):
        if not run.native_shards.exists():
            zone = ZoneInfo("Asia/Shanghai")
            at = run.window_start.astimezone(zone)
            while at < run.window_end:
                midnight = at.replace(
                    hour=0, minute=0, second=0, microsecond=0,
                ) + timedelta(days=1)
                stop = min(midnight, run.window_end)
                NativeSyncShard.objects.get_or_create(
                    run=run, window_start=at, window_end=stop,
                )
                at = stop
    return state



def _seed_timed_out(run, state, checkpoint, timings=None):
    """Resume fully staged slices from an earlier timed-out collection."""
    if run.attempt != 1 and run.native_shards.filter(status="succeeded").exists():
        return 0
    reused = 0
    previous = SyncRun.objects.filter(
        connection_id=run.connection_id,
        config_version=run.config_version,
        credential_version=run.credential_version,
        initiated_by_id=run.initiated_by_id,
        grant_revision=run.grant_revision,
        created_at__gte=timezone.now() - timedelta(days=1),
        status__in=("failed", "interrupted"),
        error_code__in=("NATIVE_SYNC_DEADLINE", "SYNC_FAILED", "LEASE_EXPIRED"),
        native_state__directory_complete=True,
    ).exclude(pk=run.pk).select_related("native_state").only(
        "pk", "native_state__directory",
    ).order_by("-created_at")
    for old in previous.iterator(chunk_size=8):
        if set(old.native_state.directory) != set(state.directory):
            continue
        for shard in run.native_shards.filter(status="pending"):
            source = old.native_shards.filter(
                status="succeeded", window_start=shard.window_start,
                window_end=shard.window_end,
            ).first()
            if source is None:
                continue
            records = list(source.records.all())
            if len(records) != source.record_count or any(
                not isinstance(record.data, dict)
                or record.content_digest != digest(record.data)
                or not shard.window_start <= record.occurred_at < shard.window_end
                or record.data.get("record_id") != record.record_id
                or record.data.get("customer_id") not in state.directory
                or parse_time(record.data.get("occurred_at")) != record.occurred_at
                for record in records
            ):
                continue
            checkpoint("incremental")
            reused += _stage(
                run, shard, (record.data for record in records), 0,
                source.excluded_count, checkpoint, timings,
            )
    return reused


def _seed_incremental(run, state, checkpoint, timings=None):
    """Reuse only old fully covered shards; overlap is freshly re-collected."""
    from agione_ops.snapshot_chunks import snapshot_rows
    from agione_ops.snapshot_queries import protect_native_snapshots

    if run.attempt != 1 and run.native_shards.filter(status="succeeded").exists():
        return 0
    snapshots = NativePublishedSnapshot.objects.filter(
        version__connection_id=run.connection_id,
        version__run__config_version=run.config_version,
        version__run__credential_version=run.credential_version,
        version__window_start__lt=run.window_end,
        version__window_end__gt=run.window_start,
        version__run__status="succeeded",
    ).select_related("version").only(
        "version_id", "content_digest", "version__coverage",
        "version__window_start", "version__window_end",
    ).order_by("-version__published_at", "-pk")
    overlap = _setting(
        "AGIONE_OPS_NATIVE_OVERLAP_SECONDS", 3600, 3600, 2678400,
    )
    if run.idempotency_key.startswith("agione-scheduled-"):
        overlap = max(overlap, 86400)
    cutoff = run.window_end - timedelta(seconds=overlap)
    crossing = run.native_shards.filter(
        status="pending", window_start__lt=cutoff, window_end__gt=cutoff,
    ).first()
    if crossing is not None:
        with _owned_run(run):
            NativeSyncShard.objects.get_or_create(
                run=run,
                window_start=crossing.window_start,
                window_end=cutoff,
            )
            NativeSyncShard.objects.get_or_create(
                run=run,
                window_start=cutoff,
                window_end=crossing.window_end,
            )
            NativeSyncShard.objects.filter(pk=crossing.pk).update(
                status="split", error_code="INCREMENTAL_CUTOFF",
            )
    pending = {
        shard.pk: shard for shard in run.native_shards.filter(
            status="pending", window_end__lte=cutoff,
        )
    }
    if not pending:
        return 0
    directory_ids = set(state.directory)
    reused = 0
    with closing(snapshots.iterator(chunk_size=8)) as candidates:
        for previous in candidates:
            checkpoint("incremental")
            version = previous.version
            coverage = version.coverage
            if not coverage.get("pagingComplete") or coverage.get("partial"):
                continue
            matching = [
                shard for shard in pending.values()
                if version.window_start <= shard.window_start
                and shard.window_end <= version.window_end
            ]
            if not matching:
                continue
            directory = (
                NativePublishedSnapshot.objects.filter(pk=previous.pk)
                .annotate(reuse_directory=KeyTransform("customers", "data"))
                .values_list("reuse_directory", flat=True).first()
            )
            if (
                not isinstance(directory, dict)
                or set(directory) != directory_ids
            ):
                continue
            try:
                with transaction.atomic():
                    protect_native_snapshots({str(previous.pk)})
            except AgioneOpsError as error:
                if error.code != "DATA_VERSION_EXPIRED":
                    raise
                continue

            data = previous.data
            validate_snapshot_data(data, previous.content_digest)
            chunked = "chunkDigests" in data
            if not chunked:
                indexed = sorted(
                    ((parse_time(row["occurred_at"]), row)
                     for row in data["rows"]),
                    key=lambda item: item[0],
                )
                times = [item[0] for item in indexed]
            for shard in matching:
                checkpoint("incremental")
                if chunked:
                    selected = (
                        row for row in snapshot_rows(
                            previous, shard.window_start, shard.window_end,
                        )
                        if shard.window_start <= parse_time(row["occurred_at"])
                        < shard.window_end
                        and row["customer_id"] in directory_ids
                    )
                else:
                    first = bisect_left(times, shard.window_start)
                    last = bisect_left(times, shard.window_end)
                    selected = (
                        row for _, row in indexed[first:last]
                        if row["customer_id"] in directory_ids
                    )
                reused += _stage(
                    run, shard, selected, 0, 0, checkpoint, timings,
                )
                del pending[shard.pk]
            if not pending:
                break
            if not chunked:
                del indexed, times
            # Keep at most one historical payload in memory.
            del data, previous, selected
    return reused


def _read_shard(client, shard, workers, checkpoint, read_page=None):
    """Fetch bounded page batches with one shared thread-safe HTTP/token pool."""
    get = read_page or client.get
    size = 200
    limit = _setting("AGIONE_OPS_NATIVE_SHARD_MAX_PAGES", 8, 1, 100)
    zone = ZoneInfo("Asia/Shanghai")
    start = shard.window_start.astimezone(zone)
    stop = shard.window_end.astimezone(zone)
    month_end = (start.replace(day=28) + timedelta(days=4)).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0,
    )
    clipped = stop == month_end
    upper = stop - timedelta(seconds=1) if clipped else stop
    params = {
        "startTime": start.strftime(
            "%Y-%m-%d %H:%M:%S"
        ),
        "endTime": upper.strftime(
            "%Y-%m-%d %H:%M:%S"
        ),
        "size": size,
    }
    path = "/xapi/observability/call-logs"
    checkpoint("calls")
    first = get(path, {**params, "current": 1})
    checkpoint("calls")

    def validate(raw, expected=None):
        if not isinstance(raw, dict):
            raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
        rows, total = raw.get("records"), raw.get("total")
        if (
            not isinstance(rows, list) or len(rows) > size
            or type(total) is not int or total < 0
        ):
            raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
        if expected is not None and expected != total:
            raise AgioneOpsError("SOURCE_CHANGED_DURING_PAGING")
        return rows, total

    rows, total = validate(first)
    pages = max(1, math.ceil(total / size))
    if pages > limit:
        raise AgioneOpsError("SOURCE_PAGE_LIMIT", status_code=409)
    page_rows = {1: rows}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        pending = {}
        next_page = 2
        while next_page <= pages or pending:
            checkpoint("calls")
            while next_page <= pages and len(pending) < workers:
                future = executor.submit(
                    get, path, {**params, "current": next_page},
                )
                pending[future] = next_page
                next_page += 1
            if not pending:
                break
            done, _ = wait(pending, timeout=2, return_when=FIRST_COMPLETED)
            for future in done:
                page = pending.pop(future)
                batch, _ = validate(future.result(), total)
                page_rows[page] = batch
            checkpoint("calls")
    all_rows = [row for page in range(1, pages + 1)
                for row in page_rows[page]]
    keys = set()
    for row in all_rows:
        if not isinstance(row, dict):
            raise AgioneOpsError("SOURCE_SHAPE_CHANGED")
        if (
            clipped and type(row.get("createTime")) in (int, float)
            and row["createTime"] % 1000
        ):
            raise AgioneOpsError("SOURCE_TIME_PRECISION_CHANGED", status_code=409)
        key = entity(row.get("id", row.get("record_id")))
        if key in keys:
            raise AgioneOpsError("SOURCE_DUPLICATE_PAGE")
        keys.add(key)
    if len(all_rows) != total:
        raise AgioneOpsError("SOURCE_INCOMPLETE_PAGING")
    return all_rows, pages


def _stage(run, shard, rows, pages, excluded, checkpoint, timings=None):
    """Commit one successful shard and its normalized rows as one unit."""
    from agione_ops.sync import _assert_lease

    checkpoint("staging")
    with _timed(timings, "staging"), transaction.atomic():
        locked = SourceConnection.objects.select_for_update().get(
            pk=run.connection_id,
        )
        current = SyncRun.objects.select_for_update().get(pk=run.pk)
        _assert_lease(locked, current, run._token, run._epoch)
        authorize_native_run(current, locked)
        NativeStagedRecord.objects.filter(run=run, shard=shard).delete()
        stream = iter(rows)
        count = 0
        while batch := list(islice(stream, 500)):
            ids = [row["record_id"] for row in batch]
            if len(ids) != len(set(ids)) or NativeStagedRecord.objects.filter(
                run=run, record_id__in=ids,
            ).exists():
                raise AgioneOpsError("SOURCE_DUPLICATE_PAGE", status_code=409)
            NativeStagedRecord.objects.bulk_create([
                NativeStagedRecord(
                    run=run, shard=shard, record_id=row["record_id"],
                    occurred_at=parse_time(row["occurred_at"]),
                    content_digest=digest(row), data=row,
                )
                for row in batch
            ])
            count += len(batch)
        NativeSyncShard.objects.filter(pk=shard.pk).update(
            status="succeeded", pages_read=pages, record_count=count,
            excluded_count=excluded, error_code="",
            completed_at=timezone.now(),
        )
        watermark = run.window_start
        for status, start, end in run.native_shards.exclude(
            status="split",
        ).values_list("status", "window_start", "window_end"):
            if status != "succeeded" or start > watermark:
                break
            watermark = max(watermark, end)
        state = NativeSyncState.objects.filter(run=run)
        if not state.update(watermark=watermark):
            raise NativeSyncState.DoesNotExist
    return count


def _split(run, shard):
    """Split days into hours, then bisect to one-second safety floor."""
    duration = shard.window_end - shard.window_start
    seconds = int(duration.total_seconds())
    if seconds <= 1:
        raise AgioneOpsError("SOURCE_SLICE_TOO_DENSE", status_code=409)
    step = 3600 if seconds > 3600 else max(1, seconds // 2)
    with _owned_run(run):
        at = shard.window_start
        while at < shard.window_end:
            stop = min(at + timedelta(seconds=step), shard.window_end)
            NativeSyncShard.objects.get_or_create(
                run=run, window_start=at, window_end=stop,
            )
            at = stop
        NativeSyncShard.objects.filter(pk=shard.pk).update(
            status="split", error_code="SOURCE_PAGE_LIMIT",
        )


def _publish(run, connection, state, finance, checkpoint, timings=None):
    """No DatasetVersion or snapshot is visible until all shards succeed."""
    from agione_ops.sync import (
        _assert_lease, _project, _release, _update_run,
    )

    checkpoint("publishing")
    with transaction.atomic():
        if timings is not None:
            commit_started = None

            def record_commit():
                timings["publish_commit"] = perf_counter() - commit_started

            transaction.on_commit(record_commit)
        with _timed(timings, "publish_db_locks"):
            connection = SourceConnection.objects.select_for_update().get(
                pk=connection.pk,
            )
            current = SyncRun.objects.select_for_update().get(pk=run.pk)
        _assert_lease(connection, current, run._token, run._epoch)
        authorize_native_run(current, connection)
        if run.native_shards.exclude(
            status__in=["succeeded", "split"],
        ).exists():
            raise AgioneOpsError("SOURCE_SHARDS_INCOMPLETE")
        from agione_ops.snapshot_chunks import BATCH_SIZE, write_chunks

        count = run.native_staging.count()
        rows = run.native_staging.order_by(
            "occurred_at", "record_id",
        ).values_list("data", flat=True).iterator(chunk_size=BATCH_SIZE)
        data = {
            "metadata": {
                "configVersion": run.config_version,
                "credentialVersion": run.credential_version,
                "roleState": state.role_state,
                "collectedAt": timezone.now().isoformat(),
            },
            "customers": state.directory,
            "models": state.model_names, "finance": finance,
        }
        shards = list(run.native_shards.exclude(status="split"))
        coverage = {
            "sourceKind": "native", "mode": "snapshot",
            "trigger": (
                "daily"
                if run.idempotency_key.startswith(
                    ("agione-scheduled-", "agione-prefetch-")
                )
                else "automatic"
                if run.idempotency_key.startswith("agione-auto-")
                else "manual"
            ),
            "pagingComplete": True, "partial": False,
            "directoryTotal": state.directory_count,
            "confirmedDirectoryCount": state.directory_count,
            "sourceRecordCount": count,
            "pagesRead": sum(x.pages_read for x in shards),
            "quarantinedRecordCount": sum(x.excluded_count for x in shards),
            "shardsComplete": len(shards),
            "watermark": state.watermark.isoformat()
            if state.watermark else None,
            "collectedAt": data["metadata"]["collectedAt"],
            "comparisonHistoryVerified": False,
            "latencyUnitVerified": False,
        }
        with _timed(timings, "publish_build"):
            version = DatasetVersion.objects.create(
                connection=connection, run=current,
                window_start=run.window_start, window_end=run.window_end,
                timezone=run.timezone, coverage=coverage,
            )
            if count > BATCH_SIZE:
                data = write_chunks(version, data, rows)
            else:
                data["rows"] = list(rows)
            checksum = digest(data)
        with _timed(timings, "publish_validate"):
            NativePublishedSnapshot.objects.create(
                version=version, data=data, content_digest=checksum,
            )
        authorize_native_run(current, connection)
        _update_run(
            current, status="succeeded", phase="succeeded", error_code="",
            processed_count=count, total_count=count,
            finished_at=timezone.now(), heartbeat_at=timezone.now(),
        )
        _release(connection)
        automatic = run.idempotency_key.startswith("agione-auto-")
        rule_config = {}
        if automatic:
            from agione_ops.models import NotificationRules

            rule = NotificationRules.objects.filter(
                connection=connection,
                user=run.initiated_by,
            ).first()
            rule_config = rule.config if rule else {}
        try:
            from agione_ops.native_account_refresh import (
                schedule_account_scope,
                schedule_cached_scope_analysis,
            )
            from agione_ops.native_sync_models import NativeAccountScope

            scope = NativeAccountScope.objects.filter(
                connection=connection,
                user=run.initiated_by,
            ).first()
            tenant_hours = int(rule_config.get("tenant_refresh_hours", 12))
            tenant_due = (
                not automatic
                or scope is None
                or scope.status != "ready"
                or scope.updated_at
                <= timezone.now() - timedelta(hours=tenant_hours)
            )
            if tenant_due:
                schedule_account_scope(run.pk)
            else:
                schedule_cached_scope_analysis(run.pk)
        except Exception:
            logger.exception("Native account classification scheduling failed")
        if not getattr(settings, "AGIONE_OPS_FINANCE_REFRESH_ON_SYNC", True):
            try:
                from agione_ops.native_finance_refresh import schedule_finance
                from agione_ops.native_sync_models import (
                    NativeFinanceProjection,
                )

                finance = NativeFinanceProjection.objects.filter(
                    connection=connection,
                    user=run.initiated_by,
                ).first()
                finance_hours = int(
                    rule_config.get("finance_refresh_hours", 12)
                )
                finance_due = (
                    not automatic
                    or finance is None
                    or finance.status != "ready"
                    or finance.updated_at
                    <= timezone.now() - timedelta(hours=finance_hours)
                )
                if finance_due:
                    with transaction.atomic():
                        schedule_finance(run.pk)
            except Exception:
                logger.exception("Native finance scheduling failed")
        commit_started = perf_counter()
    _project(run.pk)
    return {"status": "succeeded", "dataVersion": str(version.pk)}


def _make_progress_counter(run):
    """Avoid recounting staged rows at every lease heartbeat."""
    last_checked = float("-inf")
    last_count = 0

    def count(phase):
        nonlocal last_checked, last_count
        now = time.monotonic()
        if phase in {"staging", "finance"} or now - last_checked >= 15:
            last_count = run.native_staging.count()
            last_checked = now
        return last_count

    return count


def execute_native_sync(run_id, *, client_factory=None):
    """Resume only pending/failed shards under the existing domain lease."""
    from agione_ops.sync import (
        _checkpoint, _claim, _finish_failure, _project,
    )

    claimed = _claim(run_id)
    if claimed is None:
        current = SyncRun.objects.filter(pk=run_id).first()
        _project(run_id)
        return {"status": current.status if current else "not_found"}
    run, connection, lease_token, epoch = claimed
    run._token, run._epoch = lease_token, epoch

    duration = getattr(settings, "AGIONE_OPS_NATIVE_MAX_SECONDS", 1800)
    if type(duration) is not int or not 30 <= duration <= 1800:
        duration = 1800
    # Claim time starts this attempt; queue/backoff wait is not execution.
    elapsed = max(0, (timezone.now() - run.heartbeat_at).total_seconds())
    deadline = time.monotonic() + max(0, duration - elapsed)
    completed_before = run.native_shards.filter(status="succeeded").count()
    progress_count = _make_progress_counter(run)

    last_phase = "claim"
    failure_phase = None

    def checkpoint(phase):
        nonlocal last_phase
        last_phase = phase
        if time.monotonic() >= deadline:
            raise AgioneOpsError("NATIVE_SYNC_DEADLINE", status_code=504)
        _checkpoint(
            run.pk, lease_token, epoch, phase,
            progress_count(phase), None,
        )

    client = None
    timings = {}
    counts = {"upstream_pages": 0, "upstream_requests": 0, "reused_rows": 0,
              "recollected_rows": 0}
    io_lock = Lock()
    started = perf_counter()
    queue_ms = (
        max(0, round((run.heartbeat_at - run.created_at) / timedelta(milliseconds=1)))
        if run.attempt == 1
        else None
    )

    def read_page(path, *args):
        at = perf_counter()
        try:
            response = client.get(path, *args)
            with io_lock:
                counts["upstream_pages"] += path.endswith(
                    ("call-logs", "-customers"),
                )
            return response
        finally:
            with io_lock:
                counts["upstream_requests"] += 1
                timings["upstream_io_sum"] = (
                    timings.get("upstream_io_sum", 0) + perf_counter() - at
                )

    try:
        workers = _setting("AGIONE_OPS_NATIVE_CONCURRENCY", 3, 1, 8)
        client = (client_factory or NativeClient)(connection)
        checkpoint("identity")
        with _timed(timings, "identity"):
            identity = _identity(client, connection, checkpoint)
        checkpoint("identity")
        with _timed(timings, "directory_validation"):
            state = _prepare(run, connection, client, checkpoint, read_page)
        state.role_state = identity.get("role_state", "not_verified")
        if state.role_state not in {"verified", "not_verified"}:
            state.role_state = "not_verified"
        with _owned_run(run):
            state.save(update_fields=["role_state"])
        checkpoint("incremental")
        with _timed(timings, "history_reuse"):
            counts["reused_rows"] += _seed_timed_out(
                run, state, checkpoint, timings,
            )
            counts["reused_rows"] += _seed_incremental(
                run, state, checkpoint, timings,
            )
        shard_workers = _setting(
            "AGIONE_OPS_NATIVE_SHARD_CONCURRENCY", 3, 1, 3,
        )

        def fetch_checkpoint(_phase):
            if time.monotonic() >= deadline:
                raise AgioneOpsError("NATIVE_SYNC_DEADLINE", status_code=504)

        def finish_shard(shard, raw_rows, pages):
            rows, excluded = [], 0
            for raw in raw_rows:
                row = normalize_log(raw, shard.window_start, shard.window_end)
                if row is None:
                    continue
                if row["customer_id"] not in state.directory:
                    excluded += 1
                    continue
                rows.append(row)
            counts["recollected_rows"] += _stage(
                run, shard, rows, pages, excluded, checkpoint, timings,
            )

        collection_started = perf_counter()
        while True:
            shards = list(run.native_shards.filter(
                status__in=["pending", "failed", "running"],
            )[:shard_workers])
            if not shards:
                break
            checkpoint("calls")
            with _owned_run(run):
                for shard in shards:
                    NativeSyncShard.objects.filter(pk=shard.pk).update(
                        status="running", attempts=shard.attempts + 1,
                    )
            if len(shards) == 1:
                shard = shards[0]
                try:
                    raw_rows, pages = _read_shard(
                        client, shard, workers, checkpoint, read_page,
                    )
                    finish_shard(shard, raw_rows, pages)
                except APIException as error:
                    if getattr(error, "code", "") == "SOURCE_PAGE_LIMIT":
                        checkpoint("splitting")
                        _split(run, shard)
                        continue
                    with _owned_run(run):
                        NativeSyncShard.objects.filter(pk=shard.pk).update(
                            status="failed",
                            error_code=getattr(error, "code", "SOURCE_FAILED"),
                        )
                    raise
                continue
            with ThreadPoolExecutor(max_workers=len(shards)) as executor:
                pending = {
                    executor.submit(
                        _read_shard, client, shard, 1, fetch_checkpoint,
                        read_page,
                    ): shard
                    for shard in shards
                }
                while pending:
                    completed, _ = wait(pending, timeout=2,
                                        return_when=FIRST_COMPLETED)
                    checkpoint("calls")
                    for future in completed:
                        shard = pending.pop(future)
                        try:
                            raw_rows, pages = future.result()
                            finish_shard(shard, raw_rows, pages)
                        except APIException as error:
                            if getattr(error, "code", "") == "SOURCE_PAGE_LIMIT":
                                checkpoint("splitting")
                                _split(run, shard)
                                continue
                            with _owned_run(run):
                                NativeSyncShard.objects.filter(pk=shard.pk).update(
                                    status="failed",
                                    error_code=getattr(
                                        error, "code", "SOURCE_FAILED",
                                    ),
                                )
                            raise
        timings["collection_wall"] = perf_counter() - collection_started
        checkpoint("identity")
        with _timed(timings, "identity"):
            _identity(client, connection, checkpoint)
        checkpoint("identity")
        state.refresh_from_db(fields=["watermark"])
        checkpoint("finance")
        from agione_ops.native_finance import unavailable_finance
        finance = None
        if finance is None:
            finance = unavailable_finance("NATIVE_FINANCE_DEFERRED")
            finance["mode"] = "snapshot"

        heartbeat_lock = Lock()
        last_heartbeat = [0.0]

        def finance_heartbeat():
            """Renew the lease without a DB write around every HTTP call."""
            now = time.monotonic()
            with heartbeat_lock:
                if now - last_heartbeat[0] < 15:
                    return
                last_heartbeat[0] = now
            checkpoint("finance")

        if getattr(settings, "AGIONE_OPS_FINANCE_REFRESH_ON_SYNC", True):
            from agione_ops.native_queries import collect_native_finance
            try:
                with _timed(timings, "inline_finance"):
                    finance = collect_native_finance(
                        connection,
                        get_user_model().objects.get(pk=run.initiated_by_id),
                        client_factory=client_factory,
                        heartbeat=finance_heartbeat,
                    )
            except APIException as error:
                if getattr(error, "code", "") in {
                    "ACCESS_REVOKED", "CONNECTION_CHANGED",
                    "CONFIGURATION_CHANGED", "NATIVE_DISABLED",
                }:
                    raise
                finance = unavailable_finance(
                    getattr(error, "code", "NATIVE_FINANCE_NOT_COLLECTED")
                )
                finance["mode"] = "snapshot"
        checkpoint("finance")
        from agione_ops.publication_limits import publication_slot

        publish_wait_started = perf_counter()
        try:
            with publication_slot(checkpoint):
                timings["publish_slot_wait"] = (
                    perf_counter() - publish_wait_started
                )
                return _publish(
                    run, connection, state, finance, checkpoint, timings,
                )
        finally:
            timings.setdefault(
                "publish_slot_wait", perf_counter() - publish_wait_started,
            )
    except APIException as error:
        failure_phase = last_phase
        code = getattr(error, "code", "")
        if code == "NATIVE_SYNC_DEADLINE":
            # Resume useful durable work, never loop on a stalled attempt.
            error.retryable = (
                run.native_shards.filter(status="succeeded").count()
                > completed_before
            )
        elif code in RETRY_CODES:
            error.retryable = True
        return _finish_failure(
            run, connection, lease_token, epoch, error,
        )
    except Exception:
        failure_phase = last_phase
        logger.exception(
            "Unexpected native sync failure run_id=%s",
            run.pk,
        )
        return _finish_failure(
            run, connection, lease_token, epoch,
            AgioneOpsError("SYNC_FAILED", status_code=500),
        )
    finally:
        logger.info(
            "AGIOne sync timing run=%s attempt=%s queue_ms=%s stages=%s "
            "counts=%s failed_phase=%s worker_peak_rss_kib=%s total_ms=%s",
            run.pk, run.attempt, queue_ms,
            {f"{name}_ms": round(seconds * 1000)
             for name, seconds in timings.items()},
            counts, failure_phase, _worker_peak_rss_kib(),
            round((perf_counter() - started) * 1000),
        )
        if client is not None:
            client.close()
