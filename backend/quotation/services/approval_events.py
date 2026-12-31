"""Verify Feishu webhooks and schedule authoritative state reads."""

import base64
import hmac
import json
import time
from hashlib import sha256
from uuid import UUID

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.conf import settings
from django.db import transaction

from quotation.models import (
    QuoteApproval,
    QuoteApprovalConfig,
    QuoteApprovalEvent,
)
from quotation.services.approvals import queue_check


def _message(request, app_id):
    credentials = settings.QUOTATION_APPROVAL_WEBHOOKS.get(app_id) or {}
    secret = credentials.get("encrypt_key")
    token = credentials.get("verification_token")
    if not secret or not token:
        raise ValueError
    body = request.body
    if len(body) > 256_000:
        raise ValueError
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ValueError
    if "encrypt" in value:
        encrypted = base64.b64decode(value["encrypt"], validate=True)
        cipher = Cipher(
            algorithms.AES(sha256(secret.encode()).digest()),
            modes.CBC(encrypted[:16]),
        ).decryptor()
        unpad = padding.PKCS7(128).unpadder()
        value = json.loads(
            unpad.update(cipher.update(encrypted[16:]) + cipher.finalize())
            + unpad.finalize()
        )
    if not isinstance(value, dict):
        raise ValueError
    if value.get("type") != "url_verification":
        stamp = request.headers.get("X-Lark-Request-Timestamp", "")
        nonce = request.headers.get("X-Lark-Request-Nonce", "")
        signature = request.headers.get("X-Lark-Signature", "")
        if (
            not nonce
            or not stamp.isascii()
            or not stamp.isdecimal()
            or len(stamp) > 12
        ):
            raise ValueError
        if abs(time.time() - int(stamp)) > 300:
            raise ValueError
        expected = sha256((stamp + nonce + secret).encode() + body).hexdigest()
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            raise ValueError
    header = value.get("header") or {}
    if not isinstance(header, dict):
        raise ValueError
    supplied = header.get("token", value.get("token"))
    if not isinstance(supplied, str) or not hmac.compare_digest(
        supplied.encode(),
        token.encode(),
    ):
        raise ValueError
    return value


def receive_event(request, connection):
    """Route exact tenant/app/template events to one immutable attempt."""
    from quotation.tasks import refresh_quote_approval_definition

    body = _message(request, connection.app_id)
    if body.get("type") == "url_verification":
        challenge = body.get("challenge")
        if not isinstance(challenge, str) or not 0 < len(challenge) <= 256:
            raise ValueError
        return {"challenge": challenge}
    data = body.get("event")
    if not isinstance(data, dict):
        raise ValueError
    if body.get("schema") == "2.0":
        scope = body.get("header") or {}
        event_type, event_id = scope.get("event_type"), scope.get("event_id")
    elif body.get("type") == "event_callback":
        scope = data
        event_type, event_id = scope.get("type"), body.get("uuid")
    else:
        raise ValueError
    if not (
        isinstance(event_id, str)
        and 0 < len(event_id) <= 128
        and scope.get("tenant_key") == connection.external_tenant_id
        and scope.get("app_id") == connection.app_id
    ):
        raise ValueError
    receipt = sha256(f"{connection.pk}:{event_id}".encode()).hexdigest()
    binding = {
        "connection": connection,
        "app_id": connection.app_id,
        "tenant_key": connection.external_tenant_id,
    }
    with transaction.atomic():
        if event_type == "approval.approval.updated_v4":
            obj = data.get("object") or {}
            if not isinstance(obj, dict) or not isinstance(
                obj.get("approval_code"), str
            ):
                raise ValueError
            approval_code = obj["approval_code"]
            config = (
                QuoteApprovalConfig.objects.select_related("active")
                .filter(
                    pk=1,
                    enabled=True,
                )
                .first()
            )
            if (
                not config
                or not config.active
                or (
                    config.active.connection_id != connection.pk
                    or config.active.approval_code != approval_code
                    or config.active.tenant_key
                    != connection.external_tenant_id
                    or config.active.app_id != connection.app_id
                )
            ):
                return {}
            if QuoteApprovalEvent.objects.get_or_create(pk=receipt)[1]:
                transaction.on_commit(
                    lambda: refresh_quote_approval_definition.apply_async(
                        args=[config.active_id],
                        queue="quotation_sync",
                        retry=False,
                    ),
                    robust=True,
                )
        elif event_type == "approval_instance":
            approval_code = (
                data.get("approval_code") if isinstance(data, dict) else None
            )
            instance = (
                data.get("instance_code") if isinstance(data, dict) else None
            )
            if not (
                isinstance(approval_code, str)
                and isinstance(instance, str)
                and 0 < len(instance) <= 64
            ):
                raise ValueError
            attempts = QuoteApproval.objects.filter(
                **{f"mapping__{key}": value for key, value in binding.items()},
                mapping__approval_code=approval_code,
            )
            if data.get("uuid"):
                attempt = attempts.filter(pk=UUID(data["uuid"])).first()
            else:
                attempt = attempts.filter(instance_code=instance).first()
            if not attempt or attempt.instance_code not in (None, instance):
                return {}
            if QuoteApprovalEvent.objects.get_or_create(pk=receipt)[1]:
                queue_check(attempt.pk, force=True)
    return {}
