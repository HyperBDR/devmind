"""Purely local analytics over an authorized immutable native publication."""

import uuid
from datetime import timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework.exceptions import APIException

from agione_ops.client import AgioneOpsError
from agione_ops.models import ConnectionGrant, DatasetVersion
from agione_ops.native_account_scope import (
    FINANCE_SCOPE_VERSION, external_rows, tenant_classification,
)
from agione_ops.native_analytics import (
    LiveAnalytics, entity, parse_time, summary,
)
from agione_ops.native_finance import finance_for_window, unavailable_finance
from agione_ops.native_sync import digest, validate_snapshot_data
from agione_ops.native_sync_models import NativePublishedSnapshot
from agione_ops.permissions import get_connection_for
from agione_ops.snapshot_chunks import snapshot_rows

OPERATIONS = frozenset({
    "dashboard", "schema", "analysis", "trend", "customers", "profile",
    "requests", "evidence", "finance", "dashboard_core",
    "dashboard_comparison",
})


def _fail(code, status=409):
    raise AgioneOpsError(code, status_code=status)


def _authorized(connection, user):
    """Never trust the request's stale active flag or Django perm cache."""
    fresh = get_user_model().objects.filter(pk=getattr(user, "pk", None)).first()
    if fresh is None or not fresh.is_active:
        _fail("ACCESS_REVOKED", 403)
    current = get_connection_for(fresh, connection.pk, "view_business")
    if current.source_kind != "native":
        _fail("SOURCE_KIND_FORBIDDEN", 403)
    return current, fresh



def _composite_parts(connection, row, start, end, include_newer=False):
    """Choose immutable complete snapshots, with one source per time slice."""
    candidates = NativePublishedSnapshot.objects.filter(
        version__connection=connection,
        version__run__status="succeeded",
        version__run__config_version=connection.config_version,
        version__run__credential_version=connection.credential_version,
        version__window_start__lt=end,
        version__window_end__gt=start,
    )
    if not include_newer:
        candidates = candidates.filter(
            Q(version__published_at__lt=row["version__published_at"])
            | Q(version__published_at=row["version__published_at"],
                version_id__lte=row["version_id"])
        )
    candidates = list(candidates.order_by(
        "-version__published_at", "-version_id",
    ).values(
        "version_id", "content_digest", "version__window_start",
        "version__window_end", "version__coverage",
    ))
    parts = []
    at = start
    zone = ZoneInfo("Asia/Shanghai")
    while at < end:
        local = at.astimezone(zone)
        midnight = local.replace(hour=0, minute=0, second=0,
                                 microsecond=0) + timedelta(days=1)
        stop = min(midnight, end)
        match = next((item for item in candidates if (
            item["version__window_start"] <= at
            and item["version__window_end"] >= stop
            and item["version__coverage"].get("pagingComplete")
            and not item["version__coverage"].get("partial")
        )), None)
        parts.append({
            "version": str(match["version_id"]) if match else None,
            "digest": match["content_digest"] if match else None,
            "start": at.isoformat(), "end": stop.isoformat(),
        })
        at = stop
    return parts if any(part["version"] for part in parts) else None

def validate_native_snapshot(connection, user, query, expected=None):
    """Read only small version/authority fields before a DTO cache lookup."""
    if not isinstance(query, dict) or query.get("operation") not in OPERATIONS:
        _fail("OPERATION_NOT_SUPPORTED", 400)
    current, fresh = _authorized(connection, user)
    selected = query.get("data_version", query.get("dataVersion"))
    snapshots = NativePublishedSnapshot.objects.filter(
        version__connection=current,
        version__run__status="succeeded",
    )
    if selected is not None:
        try:
            selected = uuid.UUID(str(selected))
        except (ValueError, TypeError, AttributeError):
            _fail("DATA_VERSION_NOT_FOUND", 404)
        snapshots = snapshots.filter(version_id=selected)
    row = snapshots.order_by("-version__published_at").values(
        "version_id", "content_digest", "version__window_start",
        "version__window_end", "version__published_at",
        "version__run__config_version", "version__run__credential_version",
    ).first()
    grant_revision = ConnectionGrant.objects.filter(
        connection=current, user=fresh, can_view=True,
    ).values_list("revision", flat=True).first()
    if grant_revision is None:
        _fail("ACCESS_REVOKED", 403)
    signature = {
        "state": "not_collected", "dataVersion": None,
        "contentDigest": None, "connectionId": str(current.pk),
        "userId": str(fresh.pk), "configVersion": current.config_version,
        "credentialVersion": current.credential_version,
        "grantRevision": grant_revision,
    }
    if row is not None:
        if (
            row["version__run__config_version"] != current.config_version
            or row["version__run__credential_version"]
            != current.credential_version
        ):
            if selected is not None:
                _fail("SNAPSHOT_EPOCH_CHANGED")
        else:
            signature.update({
                "state": "ready", "dataVersion": str(row["version_id"]),
                "contentDigest": row["content_digest"],
                "windowStart": row["version__window_start"].isoformat(),
                "windowEndExclusive": row["version__window_end"].isoformat(),
                "publishedAt": row["version__published_at"].isoformat(),
            })
    elif selected is not None:
        if DatasetVersion.objects.filter(pk=selected, connection=current).exists():
            _fail("DATA_VERSION_EXPIRED")
        _fail("DATA_VERSION_NOT_FOUND", 404)
    if signature["state"] == "ready" and query.get("window"):
        raw = query["window"]
        if not isinstance(raw, dict):
            _fail("LIVE_WINDOW_INVALID", 400)
        requested_start = parse_time(raw.get("start"))
        requested_end = parse_time(raw.get("end_exclusive", raw.get("endExclusive")))
        if not (parse_time(signature["windowStart"]) <= requested_start
                and requested_end <= parse_time(signature["windowEndExclusive"])):
            if (raw.get("timezone", "Asia/Shanghai") != "Asia/Shanghai"
                    or not timedelta(0) < requested_end - requested_start
                    <= timedelta(days=31)):
                _fail("LIVE_WINDOW_INVALID", 400)
            parts = _composite_parts(current, row, requested_start, requested_end)
            if not parts:
                _fail("SNAPSHOT_WINDOW_NOT_COLLECTED")
            signature["parts"] = parts
            signature["missingDays"] = [
                parse_time(part["start"]).astimezone(
                    ZoneInfo("Asia/Shanghai"),
                ).date().isoformat()
                for part in parts if not part["version"]
            ]
            signature["windowStart"] = requested_start.isoformat()
            signature["windowEndExclusive"] = requested_end.isoformat()
    if signature["state"] == "ready" and query["operation"] in {
        "dashboard", "dashboard_comparison",
    }:
        start, end = _window(query, signature)
        prior_start = start - (end - start)
        if prior_start < parse_time(signature["windowStart"]):
            previous = NativePublishedSnapshot.objects.filter(
                version__connection=current,
                version__run__status="succeeded",
                version__run__config_version=current.config_version,
                version__run__credential_version=current.credential_version,
                version__window_start__lte=prior_start,
                version__window_end__gte=start,
            ).order_by("-version__published_at").values(
                "version_id", "content_digest",
            ).first()
            if previous:
                signature["previousVersion"] = str(previous["version_id"])
                signature["previousDigest"] = previous["content_digest"]
            else:
                parts = _composite_parts(
                    current, row, prior_start, start, include_newer=True,
                )
                if parts and all(part["version"] for part in parts):
                    signature["previousParts"] = parts
    if expected is not None and signature != expected:
        _fail("SNAPSHOT_CHANGED")
    return signature


def _window(query, signature):
    start = parse_time(signature["windowStart"])
    end = parse_time(signature["windowEndExclusive"])
    raw = query.get("window")
    if raw is None:
        return start, end
    if not isinstance(raw, dict) or raw.get(
        "timezone", "Asia/Shanghai",
    ) != "Asia/Shanghai":
        _fail("LIVE_WINDOW_INVALID", 400)
    requested_start = parse_time(raw.get("start", start))
    requested_end = parse_time(raw.get(
        "end_exclusive", raw.get("endExclusive", end),
    ))
    if not start <= requested_start < requested_end <= end:
        _fail("SNAPSHOT_WINDOW_NOT_COLLECTED")
    return requested_start, requested_end


def _composite_rows(parts, snapshot, snapshot_version):
    """Load each version once and retain only rows in requested intervals."""
    grouped = {}
    for index, part in enumerate(parts):
        version = part.get("version")
        if version:
            grouped.setdefault(version, []).append((index, part))
    rows = {}
    for version, slices in grouped.items():
        source = snapshot if version == str(snapshot_version) else (
            NativePublishedSnapshot.objects.select_related("version")
            .get(version_id=version)
        )
        expected = {item["digest"] for _, item in slices}
        if len(expected) != 1:
            _fail("SNAPSHOT_CONTENT_INVALID")
        try:
            validate_snapshot_data(source.data, next(iter(expected)))
        except (ValueError, APIException, ValidationError) as error:
            raise AgioneOpsError(
                "SNAPSHOT_CONTENT_INVALID", status_code=409,
            ) from error
        if set(source.data["customers"]) != set(snapshot.data["customers"]):
            _fail("SNAPSHOT_DIRECTORY_CHANGED")
        intervals = [
            (index, parse_time(item["start"]), parse_time(item["end"]))
            for index, item in slices
        ]
        merged = []
        for start, end in sorted((start, end) for _, start, end in intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        rows_for_parts = _verified_rows(source, intervals=merged)
        for position, item in enumerate(rows_for_parts):
            at = parse_time(item["occurred_at"])
            match = next((index for index, start, end in intervals
                          if start <= at < end), None)
            if match is None:
                continue
            existing = rows.get(item["record_id"])
            if existing is not None and existing[2] != item:
                _fail("SOURCE_DUPLICATE_PAGE")
            if existing is None or (match, position) < existing[:2]:
                rows[item["record_id"]] = (match, position, item)
        del source
    return [item for _, _, item in sorted(rows.values(), key=lambda x: x[:2])]


def _base(connection, operation, signature):
    return {
        "operation": operation, "state": signature["state"],
        "dataVersion": signature["dataVersion"], "data": None,
        "provenance": {
            "mode": "snapshot", "kind": "native_snapshot",
            "transport": "local_database", "platform": connection.platform,
            "account": connection.principal_kind,
            "publishedAt": signature.get("publishedAt"),
        },
        "capabilities": {
            "directUpstream": False, "readOnly": True,
            "operations": sorted(OPERATIONS), "refreshAsync": True,
        },
        "coverage": {
            "mode": "snapshot", "pagingComplete": False,
            "partial": False,
        },
    }


def _all_results(filters):
    return not filters.get(
        "failure_types", filters.get("failureTypes", []),
    ) and set(filters.get("statuses", [])) in (
        set(), {"SUCCESS", "FAILURE", "UNKNOWN"},
    )


def _inactivity(rows, end):
    last = max(parse_time(row["occurred_at"]) for row in rows)
    zone = ZoneInfo("Asia/Shanghai")
    days = (end.astimezone(zone).date() - last.astimezone(zone).date()).days
    return {
        "state": "READY", "daysWithoutCalls": max(0, days - 1),
        "lastObservedAt": last.isoformat(),
        "limitedSample": len(rows) < 3, "reason": None,
    }


def _complete(coverage):
    return coverage.get("pagingComplete") and not coverage.get("partial")


def _comparison(previous, conflict=False, complete=True):
    if previous is not None:
        return {
            "state": "READY", "reason": None,
            "basis": "LOCAL_PUBLISHED_SNAPSHOT",
            "summary": summary(previous.global_rows),
        }
    result = {
        "state": "UNAVAILABLE",
        "reason": "前期缺少完整快照，暂不可比",
        "basis": "LOCAL_PUBLISHED_SNAPSHOT", "summary": None,
    }
    if conflict:
        result.update(
            reason="租户目录已变化，前期暂不可比",
            reasonCode="SNAPSHOT_DIRECTORY_CHANGED",
        )
    elif not complete:
        result.update(
            reason="本期数据覆盖不完整，暂不可比",
            reasonCode="CURRENT_WINDOW_PARTIAL",
        )
    return result


def apply_dashboard_observations(data, engine, previous, coverage):
    """Expose only observations backed by complete collected windows."""
    complete = _complete(coverage)
    all_results = _all_results(engine.filters)
    if previous is not None and complete:
        data["comparison"] = _comparison(previous)
    for customer in data["customers"]:
        cid = customer["customerTenantId"]
        current_rows = engine.customer_global_rows.get(cid, [])
        prior_rows = (
            previous.customer_global_rows.get(cid, []) if previous else []
        )
        if previous is not None and complete:
            before = summary(prior_rows)
            count = before["requestCount"]
            customer["previous"] = before
            customer["comparisonState"] = "READY" if count else "NO_BASELINE"
            customer["comparisonReason"] = (
                None if count else "此客户前期无调用记录，无法计算变化比例"
            )
            customer["changePercent"] = (
                100 * (len(current_rows) - count) / count if count else None
            )
        observed = current_rows + prior_rows
        if complete and all_results and observed:
            customer["inactivity"] = _inactivity(observed, engine.end)
        elif not all_results:
            customer["inactivity"] = {
                "state": "FILTER_NOT_APPLICABLE", "daysWithoutCalls": None,
                "reason": "仅筛选部分结果，不能判断近期无调用",
            }
    data["signalState"] = (
        "APPLICABLE" if all_results and not data["summary"]["unknownCount"]
        else "RESULT_FILTER_OR_UNKNOWN_STATUS"
    )
    states = [row["inactivity"]["state"] for row in data["customers"]]
    data["inactivityState"] = (
        "READY" if all(x == "READY" for x in states) else "PARTIAL"
    )


def _read_snapshot(version_id, content_digest):
    snapshot = NativePublishedSnapshot.objects.select_related(
        "version",
    ).get(version_id=version_id)
    try:
        validate_snapshot_data(snapshot.data, content_digest)
    except (ValueError, APIException, ValidationError) as error:
        raise AgioneOpsError(
            "SNAPSHOT_CONTENT_INVALID", status_code=409,
        ) from error
    return snapshot


def _verified_rows(snapshot, *args, **kwargs):
    try:
        yield from snapshot_rows(snapshot, *args, **kwargs)
    except (ValueError, ValidationError) as error:
        raise AgioneOpsError(
            "SNAPSHOT_CONTENT_INVALID", status_code=409,
        ) from error


def _rows_in_window(snapshot, start, end):
    return (
        row for row in _verified_rows(snapshot, start, end)
        if start <= parse_time(row["occurred_at"]) < end
    )


def _previous_rows(snapshot, signature, prior_start, start):
    """Read only the comparable prior window, not the current call rows."""
    if signature.get("previousParts"):
        return _composite_rows(
            signature["previousParts"], snapshot, signature["dataVersion"],
        )
    if prior_start >= parse_time(signature["windowStart"]):
        prior = snapshot
    elif signature.get("previousVersion"):
        prior = _read_snapshot(
            signature["previousVersion"], signature["previousDigest"],
        )
    else:
        return None
    if not _complete(prior.version.coverage):
        return None
    if prior.data["customers"].keys() != snapshot.data["customers"].keys():
        _fail("SNAPSHOT_DIRECTORY_CHANGED")
    return _rows_in_window(prior, prior_start, start)


def _previous_engine(snapshot, signature, start, end, query, customers,
                     account_types, overrides):
    prior_start = start - (end - start)
    try:
        rows = _previous_rows(snapshot, signature, prior_start, start)
        if rows is None:
            return None, False
        previous = LiveAnalytics(
            customers, snapshot.data["models"],
            external_rows(rows, account_types, overrides),
            prior_start, start, query,
        )
    except AgioneOpsError as error:
        if error.code != "SNAPSHOT_DIRECTORY_CHANGED":
            raise
        return None, True
    return previous, False


def _comparison_data(previous, conflict, end, complete):
    """Return prior observations for merging into the validated core result."""
    data = {
        "comparison": _comparison(previous, conflict, complete),
        "customers": {},
    }
    if previous is None:
        return data
    for cid in previous.selected or previous.customers:
        rows = previous.customer_global_rows.get(cid, [])
        data["customers"][cid] = {
            "summary": summary(rows),
            "inactivity": (
                _inactivity(rows, end)
                if rows and _all_results(previous.filters) else None
            ),
        }
    return data


def _snapshot_finance(
    snapshot, connection, user, start, end, *, profile=False,
):
    from agione_ops.native_finance_refresh import _operator, finance_for
    from agione_ops.tenant_directory import classification_version

    finance = snapshot.data.get("finance", {})
    recorded = finance.get("classificationVersion")
    current = classification_version(connection, user)
    changed = recorded != current and (
        recorded or current != digest([{}, None])
    )
    if changed:
        finance = unavailable_finance("CLASSIFICATION_CHANGED")
    if finance.get("available") and (
        finance.get("coverageBasis") != FINANCE_SCOPE_VERSION
        or not _operator(connection, user)
    ):
        finance = unavailable_finance("NATIVE_FINANCE_NOT_COLLECTED")
    if (changed and current != digest([{}, None])) or not getattr(
        settings, "AGIONE_OPS_FINANCE_REFRESH_ON_SYNC", True,
    ):
        finance, _ = finance_for(connection, user)
    if finance and not profile:
        finance = finance_for_window(finance, start, end)
    return {
        **(finance or unavailable_finance("NATIVE_FINANCE_NOT_COLLECTED")),
        "mode": "snapshot",
    }


def query_native_snapshot(connection, user, query):
    """Compute legacy operation DTOs without constructing any source client."""
    signature = validate_native_snapshot(connection, user, query)
    operation = query["operation"]
    payload = query.get("payload", {})
    if not isinstance(payload, dict) or not isinstance(
        query.get("filters", {}), dict,
    ):
        _fail("INVALID_PAYLOAD", 400)
    result = _base(connection, operation, signature)
    if signature["state"] == "not_collected":
        result["reason"] = "NATIVE_SNAPSHOT_NOT_COLLECTED"
        validate_native_snapshot(connection, user, query, signature)
        return result
    snapshot = _read_snapshot(
        signature["dataVersion"], signature["contentDigest"],
    )
    start, end = _window(query, signature)
    coverage = snapshot.version.coverage
    if signature.get("parts"):
        missing = signature.get("missingDays", [])
        coverage = {
            **coverage, "partial": bool(missing), "missingDays": missing,
        }
    current_snapshot = snapshot
    if signature.get("parts") and operation not in {
        "finance", "dashboard_comparison",
    }:
        try:
            rows = _composite_rows(
                signature["parts"], snapshot, signature["dataVersion"],
            )
        except AgioneOpsError as error:
            if (
                operation not in {"dashboard", "dashboard_core"}
                or not query.get("_cache_directory_conflict")
                or error.code != "SNAPSHOT_DIRECTORY_CHANGED"
            ):
                raise
            # Cache the decision with the validated snapshot signature.
            result["reason"] = error.code
            validate_native_snapshot(connection, user, query, signature)
            return result
        current_snapshot = SimpleNamespace(
            data={**snapshot.data, "rows": rows},
        )
        current_snapshot.data.pop("chunkDigests", None)
    if operation == "finance":
        data = _snapshot_finance(snapshot, connection, user, start, end)
        return _finish(result, data, snapshot, coverage, start, end,
                       connection, user, query, signature)

    from agione_ops.native_account_refresh import scope_for
    from agione_ops.tenant_directory import overrides_for

    account_types, names_version = scope_for(connection, user)
    overrides = overrides_for(connection, user)
    customers = {
        key: value for key, value in snapshot.data["customers"].items()
        if tenant_classification(key, account_types, overrides)[0]
        != "internal"
    }
    previous, conflict = (None, False)
    complete = _complete(coverage)
    if operation in {"dashboard", "dashboard_comparison"} and complete:
        previous, conflict = _previous_engine(
            snapshot, signature, start, end, query, customers,
            account_types, overrides,
        )
    if operation == "dashboard_comparison":
        data = _comparison_data(previous, conflict, end, complete)
        return _finish(result, data, snapshot, coverage, start, end,
                       connection, user, query, signature)

    rows = external_rows(
        _rows_in_window(current_snapshot, start, end),
        account_types, overrides,
    )
    engine = LiveAnalytics(
        customers, snapshot.data["models"], rows,
        start, end, query,
    )
    from agione_ops.native_sync_models import NativeAccountScope

    if names_version and operation in {
        "schema", "analysis", "profile", "requests", "evidence",
    }:
        scope = NativeAccountScope.objects.filter(
            connection=connection, user=user,
        ).values_list("names", flat=True).first()
        if scope and digest(scope) == names_version.rsplit(":", 1)[-1]:
            engine.user_names = scope
    if operation in {"dashboard", "dashboard_core"}:
        data = engine.dashboard()
        apply_dashboard_observations(data, engine, previous, coverage)
        data["comparison"] = _comparison(previous, conflict, complete)
        if operation == "dashboard":
            data["finance"] = _snapshot_finance(
                snapshot, connection, user, start, end,
            )
        elif complete:
            data["comparison"].update(
                state="PENDING", reason="正在读取前期数据",
            )
    elif operation == "schema":
        data = engine.schema()
    elif operation == "analysis":
        data = engine.analysis()
    elif operation == "customers":
        data = engine.page(engine.customer_rows())
        data["selectedCustomerTenantId"] = (
            data["items"][0]["customerTenantId"] if data["items"] else None
        )
        data["clearProfile"] = not data["items"]
    elif operation == "trend":
        data = {
            "summary": summary(engine.local_rows),
            "globalSummary": summary(engine.global_rows),
            "series": engine.trend(
                series_by=payload.get("series_by", payload.get("seriesBy")),
                granularity=payload.get("granularity", "day"),
            ),
            "previousSeries": None,
            "comparisonReason": "前期尚未采集",
            "comparisonBasis": "LOCAL_PUBLISHED_SNAPSHOT",
        }
    elif operation == "profile":
        cid = entity(payload.get("customer_id", payload.get("customerId")))
        data = engine.profile(cid)
        finance = _snapshot_finance(
            snapshot, connection, user, start, end, profile=True,
        )
        customer_finance = finance.get("customerFinance", {}).get(cid)
        if customer_finance is None:
            data["value"]["finance"] = unavailable_finance(
                "FINANCE_PARTIAL" if finance.get("reason") == "FINANCE_PARTIAL"
                else "NATIVE_FINANCE_NOT_COLLECTED"
                if not finance.get("available") else "CUSTOMER_FINANCE_NOT_AVAILABLE",
            )
        else:
            fetched_at = finance.get("fetchedAt")
            state = "STALE" if finance.get("dataStale") else "FRESH"
            overview_state = (
                "ERROR" if finance.get("balanceSnapshotOnly") else state
            )
            data["value"]["finance"] = {
                "available": True,
                "reason": None,
                "finance": {
                    **customer_finance,
                    "fetchedAt": fetched_at,
                    "summarySections": {
                        "accounts": {
                            "state": state, "read_at": fetched_at,
                        },
                        "overview": {
                            "state": overview_state, "read_at": fetched_at,
                        },
                        "recharge": {
                            "state": "ERROR" if customer_finance.get(
                                "rechargeError"
                            ) else state,
                            "read_at": fetched_at,
                            "error": {"code": customer_finance.get("rechargeError")},
                        },
                    },
                },
            }
    elif operation == "requests":
        data = engine.requests()
    else:
        rid = entity(payload.get("evidence_id", payload.get("evidenceId")))
        record = next(
            (row for row in engine.local_rows if row["record_id"] == rid), None,
        )
        if record is None:
            _fail("EVIDENCE_NOT_FOUND", 404)
        data = {"record": engine.evidence(record)}
    return _finish(result, data, snapshot, coverage, start, end,
                   connection, user, query, signature)


def _finish(result, data, snapshot, coverage, start, end,
            connection, user, query, signature):
    """Keep response metadata tied to the data version and effective window."""
    result.update({
        "data": data,
        "window": {
            "start": start.isoformat(), "endExclusive": end.isoformat(),
            "timezone": "Asia/Shanghai",
        },
        "coverage": {
            **coverage, "mode": "snapshot",
            "fetchedAt": snapshot.data["metadata"]["collectedAt"],
        },
    })
    result["provenance"].update({
        "roleState": snapshot.data["metadata"]["roleState"],
        "fetchedAt": snapshot.data["metadata"]["collectedAt"],
    })
    if result["operation"] in {"dashboard", "dashboard_core"}:
        count = coverage["directoryTotal"]
        stats = data["summary"]
        result["overview"] = {
            "summary": stats, "metrics": stats,
            "directory": {
                "total": count, "confirmed": count,
                "excludedUnconfirmed": 0,
            },
            "readOnly": True, "mode": "snapshot",
            "dataVersion": signature["dataVersion"],
            "provenance": result["provenance"],
        }
    validate_native_snapshot(connection, user, query, signature)
    return result
