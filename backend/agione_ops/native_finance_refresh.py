"""Independent, authorized finance refresh for native snapshots."""

import logging
import re
import time
import uuid
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import APIException

from agione_ops.client import AgioneOpsError
from agione_ops.collection_diagnostics import finance_diagnostic
from agione_ops.models import SourceConnection, SyncRun
from agione_ops.native_account_scope import FINANCE_SCOPE_VERSION
from agione_ops.native_finance import (
    finance_directory_digest, unavailable_finance,
)
from agione_ops.native_finance_limits import retryable_finance_error
from agione_ops.native_sync_models import (
    NativeFinanceProjection, NativeFinanceRun, NativePublishedSnapshot,
)
from agione_ops.observability import safe_code
from agione_ops.permissions import connections_for, get_connection_for

logger = logging.getLogger(__name__)
ACTIVE_FINANCE_STATES = frozenset({"queued", "running", "retrying"})
AUTHORITY_ERRORS = {
    "ACCESS_REVOKED", "CLASSIFICATION_CHANGED", "CONFIGURATION_CHANGED",
    "CONNECTION_CHANGED", "FINANCE_AUTHORITY_CHANGED", "NATIVE_DISABLED",
    "SOURCE_AUTH_FAILED", "SOURCE_CUSTOMER_MISMATCH", "SOURCE_FORBIDDEN",
    "SOURCE_IDENTITY_MISMATCH", "SOURCE_ROLE_NOT_VERIFIED",
}


def recover_expired_finance():
    """Record finance jobs abandoned beyond the worker's hard time limit."""
    cutoff = timezone.now() - timedelta(minutes=22)
    ids = NativeFinanceProjection.objects.filter(
        status__in=["queued", "running", "retrying"], updated_at__lt=cutoff,
    ).values_list("pk", flat=True)[:200]
    for pk in list(ids):
        with transaction.atomic():
            row = NativeFinanceProjection.objects.select_for_update().filter(
                pk=pk, status__in=["queued", "running", "retrying"],
                updated_at__lt=cutoff,
            ).first()
            if row is None:
                continue
            row.status = "failed"
            row.error_code = "FINANCE_REFRESH_TIMEOUT"
            row.preview = None
            row.diagnostic = {}
            row.save(update_fields=[
                "status", "error_code", "preview", "diagnostic", "updated_at",
            ])
            NativeFinanceRun.objects.filter(
                connection_id=row.connection_id, user_id=row.user_id,
                run_id=row.run_id, status__in=["queued", "running", "retrying"],
            ).update(status="failed", error_code="FINANCE_REFRESH_TIMEOUT",
                     finished_at=timezone.now())
            from agione_ops.models import NotificationRules
            from agione_ops.notification_delivery import notify_collection_failure

            rules = NotificationRules.objects.select_related("connection").filter(
                connection_id=row.connection_id, user_id=row.user_id,
            ).first()
            notify_collection_failure(rules, "finance", "FINANCE_REFRESH_TIMEOUT")


def _operator(connection, user):
    candidates = list(connections_for(user, "view_business").filter(
        platform=connection.platform, principal_kind="operator",
        source_kind="native", enabled=True, endpoint=connection.endpoint,
    )[:2])
    if connection.principal_kind == "operator":
        return get_connection_for(user, connection.pk, "view_business")
    return candidates[0] if len(candidates) == 1 else None


def _valid(projection, connection, user):
    if (
        projection.config_version != connection.config_version
        or projection.credential_version != connection.credential_version
    ):
        return False
    operator = _operator(connection, user)
    return bool(
        operator and operator.pk == projection.operator_id
        and operator.config_version == projection.operator_config_version
        and operator.credential_version ==
        projection.operator_credential_version
    )


def _refresh_status(row):
    expired = (
        row.status in ACTIVE_FINANCE_STATES
        and row.updated_at <= timezone.now() - timedelta(minutes=20)
    )
    error = "FINANCE_REFRESH_TIMEOUT" if expired else row.error_code
    return {
        "refreshState": "failed" if expired else row.status,
        "refreshError": (
            error if re.fullmatch(r"[A-Z0-9_]{1,80}", error) else None
        ),
        "refreshUpdatedAt": row.updated_at.isoformat(),
    }


def _refresh_scope(row, classification):
    from agione_ops.native_sync import digest

    return digest([
        row.pk, row.config_version, row.credential_version,
        str(row.operator_id),
        row.operator_config_version, row.operator_credential_version,
        classification,
    ])


def finance_status(connection, user):
    """Read no call or finance JSON while watching an authorized refresh."""
    from agione_ops.tenant_directory import classification_version

    row = NativeFinanceProjection.objects.filter(
        connection=connection, user=user,
    ).only(
        "config_version", "credential_version", "operator_id",
        "operator_config_version", "operator_credential_version",
        "status", "error_code", "updated_at",
    ).first()
    if not row or not _valid(row, connection, user):
        return {"refreshState": "not_collected", "refreshError": None}
    return {
        **_refresh_status(row),
        "refreshScope": _refresh_scope(
            row, classification_version(connection, user),
        ),
    }


def _complete_at(data, month, directory_digest=None):
    """Use a previous total only when the entire eligible cohort matches."""
    customers = data.get("customerFinance", {})
    if (
        not data.get("available") or data.get("partial") is not False
        or data.get("requestedMonth") != month or not customers
        or len(customers) != data.get("totalCustomers")
        or any(row.get("overview", {}).get("currentCycle") != month
               for row in customers.values())
        or (directory_digest is not None
            and directory_digest != finance_directory_digest(customers))
    ):
        return None
    fetched_at = data.get("fetchedAt")
    try:
        parsed = parse_datetime(fetched_at) if isinstance(fetched_at, str) else None
    except ValueError:
        return None
    return fetched_at if parsed and timezone.is_aware(parsed) else None


def finance_for(connection, user):
    """Return only the requesting user's current authorized finance result."""
    from agione_ops.native_sync import digest
    from agione_ops.tenant_directory import classification_version

    row = NativeFinanceProjection.objects.filter(
        connection=connection, user=user,
    ).first()
    if not row or not _valid(row, connection, user):
        return {**unavailable_finance("NATIVE_FINANCE_NOT_COLLECTED"),
                "mode": "snapshot", "lastSuccessAt": None}, None
    current = classification_version(connection, user)
    month = timezone.now().astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m")

    def checked(value, checksum):
        if not value:
            return unavailable_finance("NATIVE_FINANCE_NOT_COLLECTED")
        if not isinstance(value, dict) or digest(value) != checksum:
            return unavailable_finance("NATIVE_FINANCE_INVALID")
        recorded = value.get("classificationVersion")
        if recorded != current and (recorded or current != digest([{}, None])):
            return unavailable_finance("CLASSIFICATION_CHANGED")
        if value.get("available") and (
            value.get("coverageBasis") != FINANCE_SCOPE_VERSION
            or value.get("requestedMonth", month) != month
        ):
            return unavailable_finance("NATIVE_FINANCE_NOT_COLLECTED")
        return value

    last = checked(row.data, row.content_digest)
    status = _refresh_status(row)
    state = status["refreshState"]
    error = status["refreshError"]
    verified = row.diagnostic.get("directory_digest")
    last_success = (
        _complete_at(last, month)
        if state == "ready" else
        _complete_at(last, month, verified) if verified else None
    )
    preview = row.preview or {}
    stale = False
    if state == "ready":
        result = last
    elif state in {"running", "partial"} and preview:
        result = checked(preview.get("data"), preview.get("digest"))
    elif last_success:
        result, stale = last, True
    else:
        result = unavailable_finance(
            last.get("reason") or "NATIVE_FINANCE_NOT_COLLECTED"
        )
    result = {
        **result, "mode": "snapshot", "refreshState": state,
        "refreshError": error, "dataStale": stale,
        "lastSuccessAt": last_success,
        "refreshUpdatedAt": status["refreshUpdatedAt"],
        "refreshScope": _refresh_scope(row, current),
        "refreshDiagnostic": finance_diagnostic(row.diagnostic) if error else {},
    }
    version = f"{row.pk}:{row.updated_at.isoformat()}:{state}:{month}"
    return result, version


def schedule_finance(run_id):
    """Schedule at most one active collection per connection and user."""
    from agione_ops.tasks import refresh_native_finance

    run = SyncRun.objects.select_related("connection", "initiated_by").get(
        pk=run_id,
    )
    connection, user = run.connection, run.initiated_by
    try:
        operator = _operator(connection, user)
        if not operator:
            return
        with transaction.atomic():
            SourceConnection.objects.select_for_update().get(pk=connection.pk)
            row = NativeFinanceProjection.objects.select_for_update().filter(
                connection=connection, user=user,
            ).first()
            if row and _valid(row, connection, user):
                if row.status in {"queued", "running", "retrying"} and row.updated_at > (
                    timezone.now() - timedelta(minutes=20)
                ):
                    return
                previous = row.data
                previous_digest = row.content_digest
                directory = row.diagnostic.get("directory_digest")
            else:
                previous = None
                previous_digest = ""
                directory = None
            values = {
                "operator": operator, "run": run, "status": "queued",
                "error_code": "", "data": previous,
                "content_digest": previous_digest,
                "preview": None, "diagnostic": {"directory_digest": directory},
                "config_version": connection.config_version,
                "credential_version": connection.credential_version,
                "operator_config_version": operator.config_version,
                "operator_credential_version": operator.credential_version,
            }
            row, _ = NativeFinanceProjection.objects.update_or_create(
                connection=connection, user=user, defaults=values,
            )
            row_id = row.pk
            generation = uuid.uuid4().hex
            NativeFinanceRun.objects.filter(
                connection=connection, user=user,
                status__in=["queued", "running", "retrying"],
            ).update(status="interrupted", error_code="FINANCE_REFRESH_TIMEOUT",
                     finished_at=timezone.now())
            NativeFinanceRun.objects.create(
                connection=connection, user=user, run=run,
                generation=generation,
            )

            def dispatch():
                try:
                    refresh_native_finance.delay(row_id, str(run.pk), generation)
                except Exception:
                    NativeFinanceProjection.objects.filter(
                        pk=row_id, run_id=run.pk, status="queued",
                    ).update(status="failed", error_code="DISPATCH_FAILED",
                             updated_at=timezone.now())
                    NativeFinanceRun.objects.filter(generation=generation).update(
                        status="failed", error_code="DISPATCH_FAILED",
                        finished_at=timezone.now(),
                    )
                    logger.exception("Native finance dispatch failed")

            transaction.on_commit(dispatch)
    except APIException:
        logger.warning("Native finance refresh is not authorized")


def execute_finance(row_id, run_id, *, checkpoint_scope=None):
    """Fence stale tasks and validate permissions around source IO."""
    from agione_ops.native_queries import collect_native_finance
    from agione_ops.native_sync import (
        authorize_native_run, digest, validate_snapshot_data,
    )

    started = time.perf_counter()
    observations = {}

    def owns_generation():
        return not checkpoint_scope or NativeFinanceRun.objects.filter(
            generation=checkpoint_scope, run_id=run_id, status="running",
        ).exists()

    with transaction.atomic():
        row = NativeFinanceProjection.objects.select_for_update().filter(
            pk=row_id, run_id=run_id, status__in=["queued", "retrying"],
        ).select_related("connection", "operator", "run", "user").first()
        if row is None:
            return
        if checkpoint_scope and not NativeFinanceRun.objects.filter(
            generation=checkpoint_scope, run_id=run_id,
            status__in=["queued", "retrying"],
        ).exists():
            if NativeFinanceRun.objects.filter(connection=row.connection, user=row.user).exists():
                return
            NativeFinanceRun.objects.create(
                connection=row.connection, user=row.user, run_id=run_id,
                generation=checkpoint_scope,
            )
        queue_ms = max(0, round(
            (timezone.now() - row.updated_at).total_seconds() * 1000
        ))
        row.status = "running"
        row.preview = None
        row.save(update_fields=["status", "preview", "updated_at"])
        if checkpoint_scope:
            history = NativeFinanceRun.objects.filter(
                generation=checkpoint_scope, run_id=run_id,
                status__in=["queued", "retrying"],
            )
            history.filter(started_at__isnull=True).update(started_at=timezone.now())
            history.update(status="running", attempt=F("attempt") + 1)
    try:
        user = get_user_model().objects.get(pk=row.user_id, is_active=True)
        connection = get_connection_for(
            user, row.connection_id, "view_business",
        )
        authorize_native_run(row.run, connection)
        if not _valid(row, connection, user):
            raise AgioneOpsError("FINANCE_AUTHORITY_CHANGED", status_code=403)

        def publish(data, *, terminal):
            from agione_ops.tenant_directory import classification_version

            snapshot = NativePublishedSnapshot.objects.get(version__run=row.run)
            sample = {**snapshot.data, "finance": data}
            validate_snapshot_data(sample, digest(sample))
            checksum = digest(data)
            with transaction.atomic():
                ids = sorted({row.connection_id, row.operator_id}, key=str)
                list(SourceConnection.objects.select_for_update().filter(
                    pk__in=ids,
                ).order_by("pk"))
                current = NativeFinanceProjection.objects.select_for_update().get(
                    pk=row_id,
                )
                if (str(current.run_id) != str(run_id)
                        or current.status != "running" or not owns_generation()):
                    return
                active = get_connection_for(user, row.connection_id, "view_business")
                authorize_native_run(row.run, active)
                if not _valid(current, active, user):
                    raise AgioneOpsError(
                        "FINANCE_AUTHORITY_CHANGED", status_code=403,
                    )
                version = classification_version(active, user)
                recorded = data.get("classificationVersion")
                if recorded != version and (recorded or version != digest([{}, None])):
                    raise AgioneOpsError("CLASSIFICATION_CHANGED", status_code=409)
                updates = {"updated_at": timezone.now()}
                if not terminal:
                    updates["preview"] = {"data": data, "digest": checksum}
                else:
                    partial = data.get("partial") is True
                    code = "FINANCE_PARTIAL" if partial else ""
                    diagnostics = finance_diagnostic({
                        **observations,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    })
                    updates.update(
                        status="partial" if partial else "ready",
                        error_code=code,
                        diagnostic={
                            **diagnostics,
                            "directory_digest": observations.get("directory_digest"),
                        },
                        preview={"data": data, "digest": checksum} if partial else None,
                    )
                    if not partial:
                        updates.update(data=data, content_digest=checksum)
                    if checkpoint_scope:
                        NativeFinanceRun.objects.filter(
                            generation=checkpoint_scope, status="running",
                        ).update(
                            status="partial" if partial else "succeeded",
                            error_code=code, diagnostic=diagnostics,
                            finished_at=updates["updated_at"],
                        )
                NativeFinanceProjection.objects.filter(pk=row_id).update(**updates)

        data = collect_native_finance(
            connection, user,
            reuse_cache=row.run.idempotency_key.startswith("agione-auto-"),
            on_balance=lambda data: publish(data, terminal=False),
            checkpoint_scope=checkpoint_scope,
            observations=observations,
        )
        publish(data, terminal=True)
    except Exception as error:
        diagnostics = finance_diagnostic({
            **{key: val for key, val in observations.items()
               if key.endswith("_customers") or key == "request_count"},
            **finance_diagnostic(getattr(error, "diagnostic", None)),
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        })
        code = safe_code(getattr(error, "code", None), "FINANCE_REFRESH_FAILED")
        status = diagnostics.get("http_status")
        authority_lost = (
            code in AUTHORITY_ERRORS or status in {401, 403}
            or isinstance(error, APIException)
            and error.status_code in {401, 403, 404}
        )
        if (not authority_lost and status is not None and 500 <= status < 600
                and code != "FINANCE_CURRENT_COOLDOWN"):
            code = "SOURCE_HTTP_5XX"
        if code == "not_found" and authority_lost:
            code = "ACCESS_REVOKED"
        can_fallback = isinstance(error, AgioneOpsError) and (
            retryable_finance_error(error) or code in {
                "FINANCE_CURRENT_COOLDOWN", "FINANCE_REFRESH_BUSY",
                "FINANCE_REFRESH_TIMEOUT",
            }
        )
        updates = {
            "status": "failed", "error_code": code, "preview": None,
            "updated_at": timezone.now(), "diagnostic": {
                **diagnostics,
                "directory_digest": observations.get("directory_digest")
                if can_fallback and not authority_lost else None,
            },
        }
        if authority_lost:
            updates.update(data=None, content_digest="")
        logger.warning(
            "AGIOne finance failure run=%s generation=%s code=%s facts=%s",
            run_id, checkpoint_scope, code, diagnostics,
        )
        with transaction.atomic():
            current = NativeFinanceProjection.objects.select_for_update().filter(
                pk=row_id, run_id=run_id, status="running",
            ).first()
            changed = 0
            if current and owns_generation():
                changed = NativeFinanceProjection.objects.filter(pk=row_id).update(
                    **updates,
                )
                if checkpoint_scope:
                    NativeFinanceRun.objects.filter(
                        generation=checkpoint_scope, status="running",
                    ).update(status="failed", error_code=code,
                             diagnostic=diagnostics, finished_at=timezone.now())
        if changed:
            try:
                from agione_ops.models import NotificationRules
                from agione_ops.notification_delivery import notify_collection_failure

                rules = NotificationRules.objects.select_related("connection").filter(
                    connection_id=row.connection_id, user_id=row.user_id,
                ).first()
                notify_collection_failure(
                    rules, "finance", code, diagnostic=diagnostics,
                    run_id=run_id,
                )
            except Exception:
                logger.exception("Finance failure notification could not be queued")
    finally:
        logger.info(
            "AGIOne finance timing run=%s queue_ms=%s total_ms=%s",
            run_id, queue_ms, round((time.perf_counter() - started) * 1000),
        )
