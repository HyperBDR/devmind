"""Version-bound Feishu submission, reconciliation and release."""

import json
import re
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlencode

from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from quotation.audit import record_audit_event
from quotation.models import (
    AuditEvent,
    Quotation,
    QuoteApproval,
    QuoteApprovalConfig,
)
from quotation.models import QuoteApprovalStatus as State
from quotation.services.approval_basis import describe_basis
from quotation.services.approval_form import FormError, build_form, fingerprint
from quotation.services.approval_gate import (
    LOCKED,
    NON_FORMAL,
    RELEASED,
    ApprovalBlocked,
    current_version,
    require_writer,
)
from quotation.services.approval_settings import (
    binding_scope,
    config_for_desk,
    same_scope,
    sync_active,
)
from quotation.services.authorization import evaluate_quote_authorization
from quotation.services.feishu_approval import ApprovalAPI, ApprovalRemoteError

REMOTE_STATES = {
    "PENDING": State.PENDING,
    "APPROVED": State.APPROVED,
    "REJECTED": State.REJECTED,
    "CANCELED": State.CANCELED,
    "DELETED": State.DELETED,
}
TERMINAL = {State.REJECTED, State.CANCELED, State.DELETED}
RETRYABLE = {State.CONFIG_ERROR, State.FAILED} | TERMINAL
POLL_DELAY = timedelta(minutes=2)
LEASE = timedelta(minutes=2)
DEFINITE_CREATE_ERRORS = {1390001, 1390002, 1390009, 1390013, 1390015}


def queue_check(attempt_id, *, force=False, resend=False):
    """Nudge a worker after commit; periodic recovery owns lost messages."""
    from quotation.tasks import process_quote_approval

    transaction.on_commit(
        lambda: process_quote_approval.apply_async(
            args=[str(attempt_id)],
            kwargs={"force": force, "resend": resend},
            queue="quotation_sync",
            retry=False,
        ),
        robust=True,
    )


def _audit(attempt, action, actor=None):
    record_audit_event(
        request=SimpleNamespace(user=actor, META={}),
        module="quotation",
        action=action,
        result=AuditEvent.RESULT_SUCCEEDED,
        target_type="quote_approval",
        target_id=str(attempt.pk),
        quotation_id=attempt.version.quotation_id,
        actor_type=AuditEvent.ACTOR_USER if actor else AuditEvent.ACTOR_TASK,
        reason_code=attempt.status,
    )


def _last(version):
    return version.approvals.order_by("-round").first() if version else None


def _new_attempt(version, actor, decision, previous=None, email=None, *, defer=False):
    status = (
        State.UNSUBMITTED if defer else State.QUEUED
    ) if decision["requires_approval"] else State.EXEMPT
    now = timezone.now()
    attempt = QuoteApproval.objects.create(
        version=version,
        actor=actor,
        submitter_email=email or actor.email,
        approval_note=(previous.approval_note if previous and previous.actor_id == actor.pk else ""),
        round=previous.round + 1 if previous else 1,
        authorization=decision,
        status=status,
        next_check_at=now if status == State.QUEUED else None,
        finished_at=now if status == State.EXEMPT else None,
        archive_pending=status == State.EXEMPT,
    )
    version.approval_status = status
    version.save(update_fields=["approval_status"])
    _audit(attempt, "approval_prepared" if status == State.UNSUBMITTED else "approval_submitted", actor)
    if status == State.QUEUED:
        queue_check(attempt.pk)
    elif status == State.EXEMPT:
        transaction.on_commit(
            lambda: archive_released(attempt.pk), robust=True
        )
    return attempt


def submit_version(quote, version, actor, *, defer=False):
    """Called with the quotation locked in its formal-save transaction."""
    require_writer(actor)
    previous = _last(version)
    if previous:
        return previous
    return _new_attempt(
        version,
        actor,
        evaluate_quote_authorization(
            actor,
            quote,
            version.snapshot_json["items"],
        ),
        defer=defer,
    )


def save_submission_note(
    quote_id, version_no, actor, note, *, submit=False, user_id="",
):
    """Resolve the directory member before taking database locks."""
    require_writer(actor)
    selected = _directory_submitter(user_id) if submit and user_id else None
    return _save_submission_note(
        quote_id, version_no, actor, note, submit=submit, selected=selected
    )


@transaction.atomic
def _save_submission_note(
    quote_id, version_no, actor, note, *, submit=False, selected=None,
):
    """Save the note against the exact current, unsent version."""
    user_id = (selected or {}).get("user_id", "")
    quote = Quotation.objects.select_for_update().get(pk=quote_id)
    version = current_version(quote)
    if not version or version.version_no != version_no or quote.status in NON_FORMAL:
        raise ApprovalBlocked("stale_quotation_revision")
    attempt = _last(version)
    if not attempt or attempt.actor_id != actor.pk:
        raise PermissionDenied("Only the submitter may edit the approval note.")
    if attempt.status != State.UNSUBMITTED:
        if (
            submit and attempt.approval_note == note
            and attempt.authorization.get("feishu_submitter", {}).get(
                "user_id", ""
            ) == user_id
            and attempt.status in LOCKED | {State.APPROVED}
        ):
            return attempt
        raise ApprovalBlocked("approval_not_editable")
    attempt.approval_note = note
    fields = ["approval_note"]
    if submit:
        attempt.status = State.QUEUED
        attempt.submitter_email = actor.email
        attempt.next_check_at = timezone.now()
        fields += ["status", "submitter_email", "next_check_at"]
        if selected:
            attempt.authorization = {
                **attempt.authorization,
                "feishu_submitter": selected,
            }
            fields.append("authorization")
        version.approval_status = State.QUEUED
        version.save(update_fields=["approval_status"])
    attempt.save(update_fields=fields)
    if submit:
        _audit(attempt, "approval_submitted", actor)
        queue_check(attempt.pk)
    return attempt


@transaction.atomic
def request_retry(quote_id, version_no, actor, *, admin=False):
    """Retry definitively unsent work or start a new round after a decision."""
    require_writer(actor)
    quote = Quotation.objects.select_for_update().get(pk=quote_id)
    version = current_version(quote)
    if (
        not version
        or version.version_no != version_no
        or quote.status in NON_FORMAL
    ):
        raise ApprovalBlocked("stale_quotation_revision")
    previous = _last(version)
    if previous is None and version.approval_status == State.UNSUBMITTED:
        return submit_version(quote, version, actor)
    if previous is None:
        raise ApprovalBlocked()
    if previous.actor_id != actor.pk and not admin:
        raise PermissionDenied("Only the submitter may retry this approval.")
    if previous.status == State.REVIEW:
        queue_check(previous.pk, force=True, resend=True)
        return previous
    if previous.status not in RETRYABLE:
        return previous
    if previous.status in TERMINAL:
        decision = evaluate_quote_authorization(
            actor,
            quote,
            version.snapshot_json["items"],
        )
        if previous.actor_id == actor.pk:
            selected = previous.authorization.get("feishu_submitter")
            if selected:
                decision = {**decision, "feishu_submitter": selected}
        return _new_attempt(version, actor, decision, previous)
    if not previous.actor:
        raise ApprovalBlocked("approval_submitter_unavailable")
    return _new_attempt(
        version,
        previous.actor,
        previous.authorization,
        previous,
        email=previous.submitter_email,
    )


def _locked_attempt(attempt_id):
    quote_id = (
        QuoteApproval.objects.filter(pk=attempt_id)
        .values_list(
            "version__quotation_id",
            flat=True,
        )
        .first()
    )
    if quote_id is None:
        return None, None
    quote = Quotation.objects.select_for_update().filter(pk=quote_id).first()
    if quote is None:
        return None, None
    return (
        quote,
        QuoteApproval.objects.select_related(
            "version",
            "actor",
            "mapping__connection",
        )
        .filter(pk=attempt_id)
        .first(),
    )


@transaction.atomic
def _claim(attempt_id, force):
    quote, attempt = _locked_attempt(attempt_id)
    now = timezone.now()
    if not attempt or quote.status in NON_FORMAL or attempt.status in TERMINAL:
        return None
    if attempt.lease_until and attempt.lease_until > now:
        return None
    if attempt.status not in LOCKED | {State.APPROVED} or (
        not force
        and (not attempt.next_check_at or attempt.next_check_at > now)
    ):
        return None
    if attempt.status == State.QUEUED and (
        quote.version_current != attempt.version.version_no
    ):
        return None
    attempt.lease += 1
    attempt.lease_until = now + LEASE
    attempt.save(update_fields=["lease", "lease_until"])
    return attempt


@transaction.atomic
def _update(attempt, status, *, issue=None, instance=None, progress=None):
    quote, row = _locked_attempt(attempt.pk)
    if row is None or row.lease != attempt.lease:
        return False
    previous = row.status
    row.status = status
    row.issue = issue or {}
    row.lease_until = None
    now = timezone.now()
    if status in LOCKED:
        row.next_check_at = now + POLL_DELAY
        row.finished_at = None
    else:
        row.next_check_at = None
        row.finished_at = row.finished_at or now
    if instance:
        row.instance_code = instance
    if progress is not None:
        row.progress = progress
    if status == State.APPROVED and previous != status:
        row.archive_pending = True
    if status not in RELEASED:
        row.archive_pending = False
    row.save(
        update_fields=[
            "status",
            "issue",
            "lease_until",
            "next_check_at",
            "finished_at",
            "instance_code",
            "progress",
            "archive_pending",
        ]
    )
    if _last(row.version).pk == row.pk:
        row.version.approval_status = status
        row.version.save(update_fields=["approval_status"])
    if previous != status:
        _audit(row, "approval_status_changed")
    if row.archive_pending:
        transaction.on_commit(lambda: archive_released(row.pk), robust=True)
    return True


def _has_submitter_email(actor):
    """Accept verified emails or unique DevMind-managed account emails."""
    addresses = EmailAddress.objects.filter(user=actor)
    if addresses.filter(email__iexact=actor.email, verified=True).exists():
        return True
    if addresses.exists():
        return False
    try:
        validate_email(actor.email)
    except ValidationError:
        return False
    # DevMind account management writes User.email without allauth.
    users = get_user_model().objects.exclude(pk=actor.pk)
    return not (
        users.filter(email__iexact=actor.email).exists()
        or EmailAddress.objects.filter(email__iexact=actor.email).exists()
    )


def _directory_submitter(user_id, mapping=None):
    from cloud_billing.services.recharge_approval import (
        _get_feishu_config,
        list_feishu_users,
    )

    mapping = mapping or config_for_desk().active
    if not mapping or mapping.app_id != _get_feishu_config()["app_id"]:
        raise FormError("identity_missing")
    users = [
        row for row in list_feishu_users()
        if row.get("user_id") == user_id
    ]
    if len(users) != 1:
        raise FormError("identity_missing")
    user = users[0]
    return {
        "user_id": user_id,
        "app_id": mapping.app_id,
        "tenant_key": mapping.tenant_key,
        "name": user.get("display_name") or user.get("name") or user_id,
        "email": user.get("email") or "",
    }


def _identifiable_actor(attempt):
    actor = attempt.actor
    if (
        not actor
        or not actor.is_active
        or (actor.email.casefold() != attempt.submitter_email.casefold())
        or (
            not attempt.authorization.get("feishu_submitter")
            and not _has_submitter_email(actor)
        )
    ):
        raise FormError("identity_missing")
    try:
        require_writer(actor)
    except PermissionDenied:
        raise FormError("identity_missing") from None


def _values(attempt):
    snapshot = attempt.version.snapshot_json
    payment = snapshot.get("payment_terms") or snapshot.get(
        "payment_term_option"
    )
    preview_url = (
        f"{settings.FRONTEND_URL.rstrip('/')}/quotation/details/"
        f"{attempt.version.quotation_id}?revision={attempt.version.version_no}"
    )
    return {
        **snapshot,
        "payment_terms": payment,
        "submitter_email": (
            attempt.authorization.get("feishu_submitter", {}).get("email")
            if attempt.authorization.get("feishu_submitter")
            else attempt.submitter_email
        ),
        "approval_note": attempt.approval_note,
        "preview_url": preview_url,
        "approval_language": attempt.authorization.get("language", "zh"),
        "max_discount": attempt.authorization.get("max_discount"),
        "approval_reasons": describe_basis(
            attempt.authorization, snapshot["currency"], snapshot["grand_total"]
        ),
    }


@transaction.atomic
def _freeze(attempt, mapping, payload):
    quote, row = _locked_attempt(attempt.pk)
    if (
        not row
        or row.lease != attempt.lease
        or row.status != State.QUEUED
        or quote.version_current != row.version.version_no
    ):
        return False
    config = QuoteApprovalConfig.objects.select_for_update().get(pk=1)
    if not config.enabled or config.active_id != mapping.pk:
        raise FormError("stale_configuration")
    row.mapping = mapping
    row.payload = payload
    row.status = State.SENDING
    row.submitted_at = timezone.now()
    row.save(update_fields=["mapping", "payload", "status", "submitted_at"])
    row.version.approval_status = State.SENDING
    row.version.save(update_fields=["approval_status"])
    return True


def _send(attempt, api, payload, *, resend=False):
    try:
        response = api.create(payload)
        instance = response.get("instance_code")
        if not isinstance(instance, str) or not 0 < len(instance) <= 64:
            raise ApprovalRemoteError()
    except ApprovalRemoteError as exc:
        status = (
            State.FAILED
            if exc.code in DEFINITE_CREATE_ERRORS and not resend
            else State.REVIEW
        )
        _update(
            attempt,
            status,
            issue={
                "code": (
                    "create_rejected"
                    if status == State.FAILED
                    else "create_uncertain"
                ),
                "provider_code": exc.code,
            },
        )
    else:
        _update(attempt, State.PENDING, instance=instance)


def _prepare(attempt):
    try:
        _identifiable_actor(attempt)
        config = config_for_desk()
        if not config.enabled or not config.active:
            raise FormError("integration_disabled")
        api = ApprovalAPI(config.active.connection)
        mapping = sync_active(config, api)
        selected = attempt.authorization.get("feishu_submitter")
        if selected:
            resolved = _directory_submitter(selected["user_id"], mapping)
            if any(
                selected[key] != resolved[key]
                for key in ("app_id", "tenant_key", "email")
            ):
                raise FormError("identity_missing")
            identity = {"user_id": resolved["user_id"]}
        else:
            identity = {"open_id": api.submitter(attempt.submitter_email)}
        form = build_form(
            mapping.definition, mapping.mapping, _values(attempt),
            identity.get("open_id"),
        )
        payload = {
            "uuid": str(attempt.pk),
            "approval_code": mapping.approval_code,
            **identity,
            "form": json.dumps(
                form, ensure_ascii=False, separators=(",", ":")
            ),
            "allow_resubmit": False,
            "allow_submit_again": False,
            "forbid_revoke": True,
        }
        if len(payload["form"].encode()) > 256_000:
            raise FormError("form_too_long")
        if not _freeze(attempt, mapping, payload):
            return
    except FormError as exc:
        _update(attempt, State.CONFIG_ERROR, issue=exc.issue)
        return
    except ApprovalRemoteError as exc:
        _update(
            attempt,
            State.FAILED,
            issue={
                "code": "feishu_unavailable",
                "provider_code": exc.code,
            },
        )
        return
    _send(attempt, api, payload)


def _task_people(data, api, mapping):
    """Resolve pending users first without exposing provider identifiers."""
    tasks = [t for t in data.get("task_list") or [] if isinstance(t, dict)]
    people = {}
    budget = 3
    scope = binding_scope(mapping.connection, mapping.approval_code)
    # The requester need not appear among the approval tasks. Use the same
    # scoped cache and bounded request budget, prioritizing pending approvers.
    tasks.append({"open_id": data.get("open_id")})
    for task in sorted(tasks, key=lambda t: t.get("status") != "PENDING"):
        oid = task.get("open_id")
        if not isinstance(oid, str) or not re.fullmatch(r"ou_[\w-]{1,128}", oid):
            continue
        if oid in people:
            continue
        provided_name = task.get("approver_name")
        if isinstance(provided_name, str) and provided_name.strip():
            people[oid] = {"approver_name": provided_name.strip()[:255]}
            continue
        key = "approval-name:" + fingerprint([scope, oid])
        name = cache.get(key)
        if name is None and budget:
            budget -= 1
            try:
                name = api.approver_name(oid)
            except ApprovalRemoteError as exc:
                if exc.code == 99991672:
                    budget = 0
                name = ""
            cache.set(key, name, timeout=600 if name else 60)
        if name:
            people[oid] = {"approver_name": name}
        elif oid == data.get("open_id"):
            people[oid] = {"is_submitter": True}
    return people


def _remote_progress(data, api, mapping):
    """Associate decision comments only with their exact provider task."""
    people = _task_people(data, api, mapping)
    comments = {
        str(event["task_id"]): event["comment"][:4000]
        for event in data.get("timeline") or []
        if isinstance(event, dict)
        and event.get("task_id")
        and isinstance(event.get("comment"), str)
    }
    return {
        "synced_at": timezone.now().isoformat(),
        "submitter_name": people.get(str(data.get("open_id")), {}).get(
            "approver_name", ""
        ),
        "tasks": [
            {
                "comment": comments.get(str(task.get("id")), ""),
                **{k: task[k] for k in (
                    "approver_name",
                    "node_id",
                    "node_name",
                    "status",
                    "start_time",
                    "end_time",
                )
                if isinstance(task.get(k), str)},
                **people.get(str(task.get("open_id")), {}),
            }
            for task in (data.get("task_list") or [])
            if isinstance(task, dict)
        ],
        "comments": [
            {
                "text": comment["comment"][:4000],
                "created_at": str(comment.get("create_time") or ""),
            }
            for comment in (data.get("comment_list") or [])
            if isinstance(comment, dict)
            and isinstance(comment.get("comment"), str)
        ],
    }


def _try_resend(attempt, api):
    """Only a definitive not-found, and never a new UUID or stale form."""
    if (
        attempt.instance_code
        or not attempt.submitted_at
        or (timezone.now() - attempt.submitted_at < 2 * POLL_DELAY)
    ):
        return False
    try:
        _identifiable_actor(attempt)
        mapping = sync_active(config_for_desk())
    except (FormError, ApprovalRemoteError):
        return False
    if (
        mapping.pk != attempt.mapping_id
        or not QuoteApprovalConfig.objects.filter(
            pk=1,
            enabled=True,
            active=mapping,
        ).exists()
    ):
        return False
    _send(attempt, api, attempt.payload, resend=True)
    return True


def _reconcile(attempt, *, resend=False, withdrawal=False):
    api = None
    try:
        mapping = attempt.mapping
        if not mapping or not same_scope(
            mapping,
            binding_scope(
                mapping.connection,
                mapping.approval_code,
            ),
        ):
            raise FormError("tenant_mismatch")
        api = ApprovalAPI(mapping.connection)
        data = api.instance(attempt.instance_code or str(attempt.pk))
    except (ApprovalRemoteError, FormError) as exc:
        if (
            api
            and isinstance(exc, ApprovalRemoteError)
            and exc.code == 1390003
            and resend
            and _try_resend(attempt, api)
        ):
            return
        # An outage cannot undo a verified decision. A successful but
        # mismatched or unknown response below cannot grant formal access.
        fallback = (
            attempt.status
            if attempt.status in {State.APPROVED, State.PENDING}
            else State.REVIEW
        )
        _update(
            attempt,
            fallback,
            issue=(
                exc.issue
                if isinstance(exc, FormError)
                else {
                    "code": "reconcile_unavailable",
                    "provider_code": exc.code,
                }
            ),
        )
        return
    _apply_remote_instance(attempt, data, api, mapping, withdrawal=withdrawal)


def _instance_matches(attempt, data, mapping):
    instance = data.get("instance_code")
    return (
        isinstance(instance, str)
        and 0 < len(instance) <= 64
        and (not attempt.instance_code or instance == attempt.instance_code)
        and data.get("approval_code") == mapping.approval_code
        and str(data.get("uuid") or "").lower() == str(attempt.pk)
        and (
            data.get("user_id") == attempt.payload["user_id"]
            if "user_id" in attempt.payload
            else data.get("open_id") == attempt.payload.get("open_id")
        )
    )


def _apply_remote_instance(attempt, data, api, mapping, *, withdrawal=False):
    if not _instance_matches(attempt, data, mapping):
        _update(attempt, State.REVIEW, issue={"code": "instance_mismatch"})
        return
    state = REMOTE_STATES.get(data.get("status"), State.REVIEW)
    issue = {"code": "unknown_remote_status"} if state == State.REVIEW else None
    if withdrawal and state == State.PENDING:
        issue = {"code": "withdraw_unconfirmed"}
    _update(
        attempt,
        state,
        instance=data["instance_code"],
        progress=_remote_progress(data, api, mapping),
        issue=issue,
    )


def process(attempt_id, *, force=False, resend=False):
    """Recover external work without holding database locks across HTTP."""
    attempt = _claim(attempt_id, force)
    if attempt is None:
        return
    if attempt.status == State.QUEUED:
        _prepare(attempt)
    else:
        _reconcile(attempt, resend=resend)


def withdraw(quote_id, version_no, actor):
    """Withdraw as the submitter and verify by reading the instance."""
    require_writer(actor)
    with transaction.atomic():
        quote = (
            Quotation.objects.select_for_update().filter(pk=quote_id).first()
        )
        if not quote or quote.version_current != version_no:
            raise ApprovalBlocked("stale_quotation_revision")
        latest = _last(current_version(quote))
        if not latest:
            raise ApprovalBlocked("approval_not_withdrawable")
        if latest.actor_id != actor.pk:
            raise PermissionDenied(
                "Only the submitter may withdraw this approval."
            )
        if latest.status == State.QUEUED and not latest.payload:
            # Invalidate any worker still preparing the unsent form.
            latest.lease += 1
            latest.save(update_fields=["lease"])
            _update(latest, State.CANCELED)
            _audit(latest, "approval_withdraw_requested", actor)
            return
        if latest.status != State.PENDING or not latest.instance_code:
            raise ApprovalBlocked("approval_not_withdrawable")
    attempt = _claim(latest.pk, True)
    if not attempt:
        raise ApprovalBlocked("approval_check_in_progress")
    try:
        mapping = attempt.mapping
        if attempt.status != State.PENDING:
            raise FormError("approval_not_withdrawable")
        if not same_scope(
            mapping, binding_scope(mapping.connection, mapping.approval_code)
        ):
            raise FormError("tenant_mismatch")
        api = ApprovalAPI(mapping.connection)
        data = api.instance(attempt.instance_code)
        # A decision may have arrived since the list was displayed. Never
        # send a cancel request for a terminal or mismatched instance.
        if not _instance_matches(attempt, data, mapping) or data.get("status") != "PENDING":
            _apply_remote_instance(attempt, data, api, mapping, withdrawal=True)
            return
    except (ApprovalRemoteError, FormError) as exc:
        _update(attempt, attempt.status, issue={"code": "withdraw_unconfirmed"})
        queue_check(attempt.pk, force=True)
        raise FormError("withdraw_unconfirmed") from exc
    try:
        user_id = attempt.payload.get("user_id")
        if user_id:
            api.cancel(
                mapping.approval_code, attempt.instance_code, user_id,
                user_id_type="user_id",
            )
        else:
            api.cancel(
                mapping.approval_code, attempt.instance_code,
                attempt.payload["open_id"],
            )
    except ApprovalRemoteError:
        # A rejection or approval can race the cancel request. Reconcile
        # immediately rather than reporting a generic failure from its HTTP code.
        _reconcile(attempt, withdrawal=True)
        return
    _audit(attempt, "approval_withdraw_requested", actor)
    _reconcile(attempt, withdrawal=True)


def archive_released(attempt_id):
    """Hand off to the existing per-revision idempotent archive job."""
    from quotation.services.export_jobs import create_export_job

    attempt = (
        QuoteApproval.objects.select_related("version__quotation", "actor")
        .filter(
            pk=attempt_id,
            archive_pending=True,
            status__in=RELEASED,
        )
        .first()
    )
    if not attempt:
        return
    version = attempt.version
    try:
        if attempt.actor and version.quotation.status not in NON_FORMAL:
            require_writer(attempt.actor)
            create_export_job(
                quotation=version.quotation,
                formats=["pdf"],
                actor=attempt.actor,
                quotation_version_no=version.version_no,
                archive_to_feishu=True,
                automatic_archive=True,
            )
    except (ApprovalBlocked, PermissionDenied):
        pass
    QuoteApproval.objects.filter(pk=attempt.pk).update(archive_pending=False)


def approval_details(quote, *, actor, admin=False):
    version = current_version(quote)
    attempt = _last(version)
    if not attempt:
        return None
    return {
        "status": attempt.status,
        "round": attempt.round,
        "submitter": (
            attempt.progress.get("submitter_name")
            or attempt.authorization.get("feishu_submitter", {}).get("name")
            or attempt.submitter_email
        ),
        "approval_note": attempt.approval_note,
        "can_submit": attempt.actor_id == actor.pk and attempt.status == State.UNSUBMITTED,
        "submitted_at": attempt.submitted_at,
        "finished_at": attempt.finished_at,
        "version": version.version_no,
        "authorization": attempt.authorization,
        "issue": (
            attempt.issue if admin else {"code": attempt.issue.get("code")}
        ),
        "progress": attempt.progress,
        "instance_url": (
            "https://applink.feishu.cn/client/mini_program/open?"
            + urlencode(
                {
                    "mode": "appCenter",
                    "appId": "cli_9cb844403dbb9108",
                    "path": (
                        "pc/pages/in-process/index?"
                        + urlencode({"instanceId": attempt.instance_code})
                    ),
                }
            )
            if attempt.instance_code
            else None
        ),
        "can_withdraw": attempt.actor_id == actor.pk
        and (
            attempt.status == State.QUEUED and not attempt.payload
            or attempt.status == State.PENDING
            and bool(attempt.instance_code)
        ),
        "can_retry": (admin or attempt.actor_id == actor.pk)
        and attempt.status in RETRYABLE | {State.REVIEW},
        "can_refresh": attempt.status
        in {State.PENDING, State.REVIEW, State.APPROVED},
    }
