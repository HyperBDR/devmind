"""One authenticated entry point for local immutable query projections."""

from datetime import timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import connection as db_connection, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from agione_ops.client import AgioneOpsError
from agione_ops.observability import set_fields, stage
from agione_ops.permissions import get_connection_for
from agione_ops.query_cache import cached_operation, current_authorization_scope


def protect_native_snapshots(versions):
    """Fence retention inside the caller's transaction."""
    if not versions:
        return
    from agione_ops.native_sync_models import (
        NativePublishedSnapshot, NativeSnapshotLease,
    )

    if db_connection.vendor == "postgresql":
        table = db_connection.ops.quote_name(
            NativePublishedSnapshot._meta.db_table,
        )
        placeholders = ",".join(["%s"] * len(versions))
        with db_connection.cursor() as cursor:
            cursor.execute(
                f"SELECT version_id FROM {table} "
                f"WHERE version_id IN ({placeholders}) FOR KEY SHARE",
                sorted(versions),
            )
            locked = {str(item[0]) for item in cursor.fetchall()}
    else:
        locked = {
            str(value) for value in
            NativePublishedSnapshot.objects.select_for_update()
            .filter(version_id__in=versions)
            .values_list("version_id", flat=True)
        }
    if locked != versions:
        raise AgioneOpsError("DATA_VERSION_EXPIRED", status_code=409)
    current = timezone.now()
    protected = {
        str(value) for value in NativeSnapshotLease.objects.filter(
            version_id__in=versions,
            expires_at__gt=current + timedelta(hours=12),
        ).values_list("version_id", flat=True)
    }
    if protected != versions:
        NativeSnapshotLease.objects.bulk_create(
            [NativeSnapshotLease(version_id=value,
                                 expires_at=current + timedelta(days=1))
             for value in versions - protected],
            update_conflicts=True, update_fields=["expires_at"],
            unique_fields=["version"],
        )


def query_operation(connection, user, query):
    """Never use a shared projection without current connection authority."""
    connection = get_connection_for(user, connection.pk, "view_business")
    if connection.source_kind == "native":
        from agione_ops.native_snapshot_queries import (
            query_native_snapshot,
            validate_native_snapshot,
        )

        compute = query_native_snapshot
        validate = validate_native_snapshot
    else:
        raise AgioneOpsError("SOURCE_KIND_FORBIDDEN", status_code=403)
    with transaction.atomic():
        signature = validate(connection, user, query)
        versions = {signature.get("dataVersion"), signature.get("previousVersion")}
        for key in ("parts", "previousParts"):
            versions.update(part.get("version") for part in signature.get(key, []))
        versions.discard(None)
        if versions:
            protect_native_snapshots(versions)
            validate(connection, user, query, expected=signature)
        return cached_operation(
            connection, user, query, compute, validate,
            expected_signature=signature,
        )


def _fallback_coverage(coverage, requested_start, requested_end, window):
    """Report omitted dates without widening the usable fallback window."""
    zone = ZoneInfo("Asia/Shanghai")
    at = requested_start.astimezone(zone)
    missing = set(coverage.get("missingDays", []))
    while at < requested_end:
        midnight = at.replace(hour=0, minute=0, second=0, microsecond=0)
        stop = min(midnight + timedelta(days=1), requested_end)
        if at < window["start"] or stop > window["end_exclusive"]:
            missing.add(at.date().isoformat())
        at = stop
    return {
        **coverage, "partial": bool(missing) or coverage.get("partial", False),
        "missingDays": sorted(missing),
    }



def _not_collected(connection, user, core_only):
    response = {
        "state": "not_collected", "dataVersion": None,
        "summary": None, "window": None,
        "provenance": {"kind": "native_snapshot"}, "capabilities": {},
    }
    if core_only:
        response["authorizationScope"] = current_authorization_scope(
            connection, user,
        )
    return response


def dashboard_frame(
    connection, user, version_id=None, window_start=None, window_end=None,
    *, core_only=False,
):
    """Pin the requested window, with an optional fast first-screen DTO."""
    from agione_ops.native_sync_models import NativePublishedSnapshot

    connection = get_connection_for(user, connection.pk, "view_business")
    composite = False
    fallback_reason = None
    if connection.source_kind == "native" and version_id is None:
        eligible = NativePublishedSnapshot.objects.filter(
            version__connection=connection, version__run__status="succeeded",
            version__run__config_version=connection.config_version,
            version__run__credential_version=connection.credential_version,
        )
        snapshots = eligible
        if window_start is not None and window_end is not None:
            snapshots = snapshots.filter(
                version__window_start__lte=window_start,
                version__window_end__gte=window_end,
            )
        published = snapshots.order_by("-version__published_at").values_list(
            "version_id", flat=True
        ).first()
        if (
            published is None
            and window_start is not None and window_end is not None
        ):
            composite = eligible.filter(
                version__window_start__lt=window_end,
                version__window_end__gt=window_start,
            ).order_by("-version__published_at", "-version_id").values(
                "version_id", "version__window_start", "version__window_end",
                "version__coverage",
            ).first()
            if composite:
                published = composite["version_id"]
        if published is None:
            if window_start is not None or core_only:
                return _not_collected(connection, user, core_only)
            from agione_ops.native_snapshot_queries import query_native_snapshot

            response = query_native_snapshot(
                connection, user, {"operation": "dashboard", "payload": {}}
            )
            return {
                **response.get("overview", {}),
                "state": "not_collected", "dataVersion": None,
                "summary": None, "provenance": response.get("provenance"),
                "capabilities": response.get("capabilities", {}),
            }
        version_id = published
    try:
        version = UUID(str(version_id))
    except (ValueError, TypeError, AttributeError):
        raise NotFound("Snapshot not found.") from None
    if core_only and window_start is not None and not composite:
        composite = NativePublishedSnapshot.objects.filter(
            pk=version, version__connection=connection,
            version__window_start__lt=window_end,
            version__window_end__gt=window_start,
        ).exclude(
            version__window_start__lte=window_start,
            version__window_end__gte=window_end,
        ).values("version__window_start", "version__window_end",
                 "version__coverage").first()
    operation = "dashboard_core" if core_only else "dashboard"
    query = {"operation": operation, "data_version": version, "payload": {}}
    if composite or (core_only and window_start is not None):
        query["window"] = {
            "start": window_start, "end_exclusive": window_end,
            "timezone": "Asia/Shanghai",
        }
    if composite:
        coverage = composite["version__coverage"]
        if core_only or (
            coverage.get("pagingComplete") and not coverage.get("partial")
        ):
            query["_cache_directory_conflict"] = True
    with stage("snapshot_dashboard_query"):
        try:
            response = query_operation(connection, user, query)
        except AgioneOpsError as error:
            if error.code != "SNAPSHOT_WINDOW_NOT_COLLECTED":
                raise
            return _not_collected(connection, user, core_only)
    if response.get("reason") == "SNAPSHOT_DIRECTORY_CHANGED":
        fallback_reason = response["reason"]
        query.pop("_cache_directory_conflict")
        query["window"] = {
            "start": max(window_start, composite["version__window_start"]),
            "end_exclusive": min(window_end, composite["version__window_end"]),
            "timezone": "Asia/Shanghai",
        }
        with stage("snapshot_dashboard_fallback"):
            response = query_operation(connection, user, query)
    coverage = response.get("coverage")
    if fallback_reason and core_only:
        coverage = _fallback_coverage(
            coverage, window_start, window_end, query["window"],
        )
        response = {**response, "coverage": coverage}
    set_fields(operation=operation, data_version=version)
    return {
        **response["overview"],
        **({"fallbackReason": fallback_reason} if fallback_reason else {}),
        "state": "ready",
        "window": response.get("window"),
        "coverage": coverage,
        "provenance": response.get("provenance", {}),
        "snapshotResponse": response,
        **({"authorizationScope": response["authorizationScope"]}
           if "authorizationScope" in response else {}),
        "capabilities": response.get("capabilities", {}),
        "publishedAt": (
            response.get("provenance", {}).get("publishedAt")
            or response.get("provenance", {}).get("collectedAt")
        ),
    }
