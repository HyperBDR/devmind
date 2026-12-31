"""Feishu Approval v4 transport using the existing enterprise connection."""

from urllib.parse import quote

import httpx
from django.core.cache import cache

from quotation.models import StorageAuthMode, StorageConnectionStatus
from quotation.services.approval_form import FormError, fingerprint
from quotation.services.feishu_client import FeishuAPIError
from quotation.services.storage_control import FeishuStorageProvider


class ApprovalRemoteError(RuntimeError):
    """Record the upstream numeric code without the response or request."""

    def __init__(self, code=None):
        super().__init__("Feishu Approval API request failed")
        self.code = code if isinstance(code, int) else None


def check_connection(connection):
    """Require app credentials and an explicitly identified tenant."""
    if not (
        connection.provider == "feishu"
        and connection.auth_mode == StorageAuthMode.TENANT_APP
        and connection.status == StorageConnectionStatus.ACTIVE
        and connection.external_tenant_id
        and connection.app_id
        and connection.app_secret
    ):
        raise FormError("connection_unavailable")


class ApprovalAPI:
    """Use one tenant token per operation; never use Drive user credentials."""

    def __init__(self, connection, *, verify=False):
        check_connection(connection)
        try:
            provider = FeishuStorageProvider(connection)
            self.client = provider.client
            self.token = provider.access_token()
        except (ValueError, FeishuAPIError, httpx.HTTPError) as exc:
            raise ApprovalRemoteError(getattr(exc, "code", None)) from None
        scope = fingerprint(
            [
                connection.pk,
                connection.app_id,
                connection.external_tenant_id,
                connection.app_secret,
            ]
        )
        cache_key = f"quote-approval-tenant:{scope}"
        if verify or not cache.get(cache_key):
            tenant = self.request("GET", "/tenant/v2/tenant/query").get(
                "tenant"
            )
            if (
                not tenant
                or tenant.get("tenant_key") != connection.external_tenant_id
            ):
                raise FormError("tenant_mismatch")
            cache.set(cache_key, True, timeout=300)

    def request(self, method, path, *, params=None, body=None):
        try:
            payload = self.client._request(
                method,
                f"/open-apis{path}",
                token=self.token,
                params=params,
                json_body=body,
                timeout=8.0,
            )
            if payload.get("code") != 0:
                raise ApprovalRemoteError(payload.get("code"))
            data = payload.get("data", {})
            if not isinstance(data, dict):
                raise ApprovalRemoteError()
            return data
        except (
            FeishuAPIError,
            httpx.HTTPError,
            ValueError,
            AttributeError,
        ) as exc:
            raise ApprovalRemoteError(getattr(exc, "code", None)) from None

    def definition(self, approval_code):
        return self.request(
            "GET",
            f"/approval/v4/approvals/{quote(approval_code, safe='')}",
            params={"nested_mutable_group": "true"},
        )

    def approver_name(self, open_id):
        """Read only a display name within this app's tenant."""
        data = self.request(
            "GET",
            f"/contact/v3/users/{quote(open_id, safe='')}",
            params={"user_id_type": "open_id"},
        )
        user = data.get("user")
        if isinstance(user, dict) and user.get("open_id") == open_id:
            name = user.get("name")
            if isinstance(name, str):
                return name.strip()[:255]
        return ""

    def submitter(self, email):
        try:
            data = self.request(
                "POST",
                "/contact/v3/users/batch_get_id",
                params={"user_id_type": "open_id"},
                body={"emails": [email]},
            )
        except ApprovalRemoteError as exc:
            if exc.code == 99991672:
                raise FormError("identity_permission_missing") from None
            raise
        users = data.get("user_list") or []
        if len(users) != 1 or not isinstance(users[0], dict):
            raise FormError("identity_missing")
        user = users[0]
        open_id = user.get("user_id")
        state = user.get("status") or {}
        if (
            str(user.get("email") or "").casefold() != email.casefold()
            or not isinstance(open_id, str)
            or not open_id.startswith("ou_")
            or any(
                state.get(key)
                for key in (
                    "is_frozen",
                    "is_resigned",
                    "is_exited",
                    "is_unjoin",
                )
            )
        ):
            raise FormError("identity_missing")
        return open_id

    def create(self, payload):
        return self.request("POST", "/approval/v4/instances", body=payload)

    def instance(self, identifier):
        return self.request(
            "GET",
            f"/approval/v4/instances/{quote(identifier, safe='')}",
        )

    def cancel(
        self, approval_code, instance_code, identifier, *, user_id_type="open_id"
    ):
        return self.request(
            "POST",
            "/approval/v4/instances/cancel",
            params={"user_id_type": user_id_type},
            body={
                "approval_code": approval_code,
                "instance_code": instance_code,
                "user_id": identifier,
            },
        )

    def subscribe(self, approval_code):
        code = quote(approval_code, safe="")
        try:
            self.request("POST", f"/approval/v4/approvals/{code}/subscribe")
        except ApprovalRemoteError as exc:
            if exc.code != 1390007:
                raise
