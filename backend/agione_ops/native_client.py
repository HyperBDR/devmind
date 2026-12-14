"""Bounded, read-only AGIOne HTTPS transport owned by DevMind."""

import base64
import errno
import hashlib
import ipaddress
import json
import logging
import math
import re
import socket
import ssl
import time
from contextlib import contextmanager
from contextvars import copy_context
from datetime import datetime, timezone
from threading import BoundedSemaphore, Event, Lock, RLock, Thread
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.conf import settings

from agione_ops.client import AgioneOpsError
from agione_ops.collection_diagnostics import safe_diagnostic
from agione_ops.observability import add_counter

logger = logging.getLogger(__name__)

MAX_BYTES = 8 * 1024 * 1024
MAX_PAGES = 100
MAX_RESPONSE_SECONDS = 60
IDENTITY_TIMEOUT_SECONDS = 90
# Retain a slot until the underlying operation really exits, even on timeout.
# Python cannot kill a blocked resolver/transport thread safely. Fail closed
# at this per-process ceiling instead of accumulating abandoned threads.
_IO_SLOTS = BoundedSemaphore(8)
# Every client owns a slot until its real close finishes, bounding blocked
# cleanup threads. Celery recycles worker processes after a bounded task count.
_CLIENT_SLOTS = BoundedSemaphore(32)
READ_PATHS = re.compile(
    r"^(?:/admin/user/info|/admin/user/details/[0-9]{1,40}"
    r"|/coperation/tenant/(?:op-customers|provider-customers|"
    r"op-customer-overviews)"
    r"|/xapi/observability/(?:call-logs|models/options|inventory/users)"
    r"|/financial/api/finance/v1/provider/revenue/overview"
    r"|/financial/account/recharge/pageQuery"
    r"|/financial/api/finance/v1/admin/customers/[0-9]{1,40}/"
    r"(?:accounts|overview))$"
)


class ResponseDeadlineExceeded(httpx.TimeoutException):
    """The total time budget for one upstream response was exhausted."""


def _error(code, status=502):
    return AgioneOpsError(code, status_code=status)


def _network_failure(error):
    """Classify only structured exception evidence, never exception text."""
    seen = set()
    chain = []
    while isinstance(error, BaseException) and id(error) not in seen:
        seen.add(id(error))
        chain.append(error)
        error = error.__cause__ or error.__context__
    for item in chain:
        if isinstance(item, ssl.SSLCertVerificationError):
            return {10: "tls_cert_expired", 62: "tls_hostname"}.get(
                getattr(item, "verify_code", None), "tls_certificate",
            )
    for item in chain:
        if isinstance(item, ssl.SSLError):
            return "tls"
        if isinstance(item, socket.gaierror):
            return {
                socket.EAI_NONAME: "dns_not_found",
                socket.EAI_AGAIN: "dns_temporary",
            }.get(item.errno, "dns")
        if isinstance(item, OSError):
            network = {
                errno.ECONNREFUSED: "connection_refused",
                errno.ECONNRESET: "connection_reset",
                errno.ENETUNREACH: "network_unreachable",
                errno.EHOSTUNREACH: "host_unreachable",
            }.get(item.errno)
            if network:
                return network
    if any(isinstance(item, httpx.RemoteProtocolError) for item in chain):
        return "protocol"
    return "connection"


def _text(value, limit=4096, required=True):
    if not isinstance(value, str) or len(value) > limit:
        raise _error("SOURCE_NOT_CONFIGURED", 503)
    if required and not value:
        raise _error("SOURCE_NOT_CONFIGURED", 503)
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise _error("SOURCE_NOT_CONFIGURED", 503)
    return value


def encrypt_password(password, key):
    """Use the observed AES-CFB128 protocol, not local storage encryption."""
    raw = _text(key, 64).encode("utf-8")
    if len(raw) != 16:
        raise _error("SOURCE_NOT_CONFIGURED", 503)
    encryptor = Cipher(algorithms.AES(raw), modes.CFB(raw)).encryptor()
    data = encryptor.update(password.encode("utf-8")) + encryptor.finalize()
    return base64.b64encode(data).decode("ascii")


class NativeClient:
    """One connection, one principal, no process proxy or Demo dependency."""

    def __init__(
        self, connection, *, transport=None, resolver=None, clock=None
    ):
        if getattr(settings, "AGIONE_OPS_NATIVE_ENABLED", False) is not True:
            raise _error("NATIVE_DISABLED", 503)
        if connection.source_kind not in {"native", "agione_api"}:
            raise _error("SOURCE_KIND_FORBIDDEN", 403)
        self.connection = connection
        self._resolver = resolver
        self._mock = isinstance(transport, httpx.MockTransport)
        self._clock = clock or time.time
        self._lock = RLock()
        self._io_lock = Lock()
        self._active_io = 0
        self._http_closed = False
        self._cleanup_queued = False
        self._cleanup_done = Event()
        self._token = ""
        self._token_until = 0
        self._identity_cache = None
        self.fetched_at = None
        self._closed = False
        self._origin, self._host = self._validate_origin(connection.endpoint)
        credentials = connection.get_credentials()
        if not isinstance(credentials, dict):
            raise _error("SOURCE_NOT_CONFIGURED", 503)
        self._credentials = dict(credentials)
        self.auth_mode = credentials.get("auth_mode", "aksk")
        if self.auth_mode not in {"aksk", "password"}:
            raise _error("SOURCE_NOT_CONFIGURED", 503)
        self.api_prefix = credentials.get("api_prefix", "/hyperone")
        if not isinstance(self.api_prefix, str) or not re.fullmatch(
            r"(?:/[A-Za-z0-9_-]{1,64}){1,4}", self.api_prefix
        ):
            raise _error("SOURCE_NOT_CONFIGURED", 503)
        self._headers = {
            "Accept": "application/json",
            "accept-language": "zh-CN",
        }
        for key in ("shost", "static_route"):
            value = credentials.get(key, "")
            if value:
                if not isinstance(value, str) or not re.fullmatch(
                    r"[A-Za-z0-9.*:_-]{1,120}", value
                ):
                    raise _error("SOURCE_NOT_CONFIGURED", 503)
                self._headers[key] = value
        required = (
            ("access_key", "secret_key")
            if self.auth_mode == "aksk"
            else (
                "username",
                "password",
                "client_id",
                "client_secret",
                "password_aes_key",
            )
        )
        for key in required:
            _text(credentials.get(key))
        self._expected_tenant = _text(connection.expected_tenant_id, 160)
        if connection.principal_kind not in {"provider", "operator"}:
            raise _error("SOURCE_IDENTITY_MISMATCH", 403)
        self._client_slots = _CLIENT_SLOTS
        if not self._client_slots.acquire(blocking=False):
            failure = _error("SOURCE_TIMEOUT", 504)
            failure.diagnostic = {"network": "response_deadline"}
            raise failure
        try:
            self._http = httpx.Client(
                base_url=self._origin,
                timeout=httpx.Timeout(15.0),
                follow_redirects=False,
                trust_env=False,
                transport=transport,
                limits=httpx.Limits(
                    max_connections=3, max_keepalive_connections=3
                ),
            )
        except BaseException:
            self._client_slots.release()
            raise

    def _validate_origin(self, endpoint):
        try:
            parsed = urlsplit(endpoint)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except (TypeError, ValueError):
            raise _error("SOURCE_ENDPOINT_FORBIDDEN", 400) from None
        allowed = {
            str(value).lower().rstrip(".")
            for value in getattr(
                settings, "AGIONE_OPS_ALLOWED_ENDPOINT_HOSTS", ()
            )
        }
        if (
            parsed.scheme != "https"
            or not host
            or host not in allowed
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or port not in {None, 443}
            or not host.isascii()
            or host == "localhost"
            or host.endswith(".localhost")
        ):
            raise _error("SOURCE_ENDPOINT_FORBIDDEN", 400)
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise _error("SOURCE_ENDPOINT_FORBIDDEN", 400)
        return "https://" + parsed.netloc.rstrip("/"), host

    def _check_dns(self):
        """Reject any nonpublic address, including mixed public/private DNS."""
        if self._mock and self._resolver is None:
            return
        try:
            if self._resolver is None:
                addresses = [
                    item[4][0]
                    for item in socket.getaddrinfo(
                        self._host, 443, type=socket.SOCK_STREAM
                    )
                ]
            else:
                addresses = self._resolver(self._host)
            trusted = getattr(
                settings, "AGIONE_OPS_NATIVE_DNS_NETWORKS", {}
            ).get(self._host, ())
            networks = [ipaddress.ip_network(value) for value in trusted]
            if not addresses or any(
                not ipaddress.ip_address(address).is_global and not any(
                    ipaddress.ip_address(address) in network
                    for network in networks
                )
                for address in addresses
            ):
                raise _error("SOURCE_ENDPOINT_FORBIDDEN", 400)
        except OSError as error:
            network = _network_failure(error)
            network = network if network.startswith("dns") else "dns"
            logger.warning(
                "AGIOne DNS lookup failed connection_id=%s error_type=%s "
                "network=%s",
                getattr(self.connection, "pk", None), type(error).__name__,
                network,
            )
            failure = _error("SOURCE_UNREACHABLE")
            failure.diagnostic = {"network": network}
            raise failure from None
        except (ValueError, TypeError):
            raise _error("SOURCE_ENDPOINT_FORBIDDEN", 400) from None

    def _params(self, params):
        if params is None:
            return httpx.QueryParams()
        if not isinstance(params, (dict, httpx.QueryParams)):
            raise _error("SOURCE_QUERY_INVALID", 400)
        try:
            query = httpx.QueryParams(params)
        except (TypeError, ValueError):
            raise _error("SOURCE_QUERY_INVALID", 400) from None
        if len(query.multi_items()) > 100 or len(str(query)) > 32768:
            raise _error("SOURCE_QUERY_INVALID", 400)
        for key, value in query.multi_items():
            if (
                not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", key)
                or len(value) > 4096
                or any(ord(c) < 32 for c in value)
                or re.search(
                    r"password|secret|authorization|access_?key|" r"token",
                    key,
                    re.I,
                )
            ):
                raise _error("SOURCE_QUERY_INVALID", 400)
        return query

    def _signed_headers(self, params):
        add_counter("upstream_authentications", 1)
        access = self._credentials["access_key"]
        secret = self._credentials["secret_key"]
        timestamp = str(int(self._clock() * 1000))
        values = "".join(
            f"{key}={value}"
            for key, value in sorted(
                params.multi_items(), key=lambda item: item[0]
            )
        )
        signature = (
            hashlib.md5(
                ("GET" + values + timestamp + access + secret).encode("utf-8")
            )
            .hexdigest()
            .upper()
        )
        return {
            "x-request-access-key": access,
            "x-request-timestamp": timestamp,
            "x-request-verify-type": "Md5",
            "x-request-sign": signature,
        }

    @contextmanager
    def _locked(self):
        """Do not wait indefinitely behind authentication or identity IO."""
        deadline = getattr(self, "request_deadline", None)
        timeout = MAX_RESPONSE_SECONDS if deadline is None else min(
            MAX_RESPONSE_SECONDS, max(0, deadline - time.monotonic()),
        )
        if not self._lock.acquire(timeout=timeout):
            failure = _error("SOURCE_TIMEOUT", 504)
            failure.diagnostic = {"network": "response_deadline"}
            raise failure
        try:
            yield
        finally:
            self._lock.release()

    def _close_http(self):
        with self._io_lock:
            if self._http_closed:
                return
            self._http_closed = True
        try:
            self._http.close()
        except Exception as error:
            logger.warning(
                "AGIOne transport cleanup failed error_type=%s",
                type(error).__name__,
            )
        finally:
            self._client_slots.release()
            self._cleanup_done.set()

    def _bounded_io(self, operation, deadline):
        """Bound caller waiting without pretending blocked IO was cancelled."""
        slots = _IO_SLOTS
        if not slots.acquire(blocking=False):
            raise ResponseDeadlineExceeded("IO capacity exhausted")
        done = Event()
        outcome = {}
        context = copy_context()
        with self._io_lock:
            self._active_io += 1

        def run():
            try:
                outcome["result"] = context.run(operation)
            except BaseException as error:
                outcome["error"] = error
            finally:
                try:
                    with self._io_lock:
                        self._active_io -= 1
                        close = self._closed and not self._active_io
                    if close:
                        self._close_http()
                finally:
                    slots.release()
                    done.set()

        worker = Thread(target=run, name="agione-native-io", daemon=True)
        try:
            worker.start()
        except BaseException:
            with self._io_lock:
                self._active_io -= 1
            slots.release()
            raise
        if not done.wait(max(0, deadline - time.monotonic())):
            # Never reuse a client while its timed-out request may still run.
            self.close(_deadline=deadline)
            raise ResponseDeadlineExceeded("response deadline exceeded")
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("result")

    def _request(self, method, path, *, params=None, data=None, auth=None):
        if self._closed:
            raise _error("SOURCE_CLIENT_CLOSED", 503)
        identity_deadline = getattr(self, "_identity_deadline", None)
        if identity_deadline is not None and time.monotonic() >= identity_deadline:
            failure = _error("SOURCE_TIMEOUT", 504)
            failure.diagnostic = {"stage": "identity", "network": "response_deadline"}
            raise failure
        request_deadline = getattr(self, "request_deadline", None)
        if request_deadline is not None and time.monotonic() >= request_deadline:
            failure = _error("SOURCE_TIMEOUT", 504)
            failure.diagnostic = {"network": "response_deadline"}
            self._add_diagnostic(failure, path, None)
            raise failure
        login = (
            method == "POST"
            and path == "/auth/oauth2/token"
            and self.auth_mode == "password"
        )
        if not login and not (
            method == "GET"
            and isinstance(path, str)
            and READ_PATHS.fullmatch(path)
        ):
            raise _error("READ_ONLY_ROUTE_BLOCKED", 400)
        query = self._params(params)
        headers = dict(self._headers)
        if method == "GET":
            if self.auth_mode == "aksk":
                headers.update(self._signed_headers(query))
            else:
                self._login()
                headers["Authorization"] = "Bearer " + self._token
        guard = getattr(self, "io_guard", None)
        if guard is not None:
            guard()
        status = None
        trace_id = None
        started = time.monotonic()
        is_models = path == "/xapi/observability/models/options"
        if is_models:
            logger.info(
                "AGIOne model request started connection_id=%s",
                getattr(self.connection, "pk", None),
            )
        deadline = min(started + MAX_RESPONSE_SECONDS, identity_deadline) if (
            identity_deadline is not None
        ) else started + MAX_RESPONSE_SECONDS
        if request_deadline is not None:
            deadline = min(deadline, request_deadline)

        def check_deadline():
            if self._closed or time.monotonic() >= deadline:
                raise ResponseDeadlineExceeded("response deadline exceeded")

        def perform():
            nonlocal status, trace_id
            check_deadline()
            self._check_dns()
            if is_models:
                logger.info(
                    "AGIOne model DNS checked connection_id=%s elapsed_ms=%s",
                    getattr(self.connection, "pk", None),
                    round((time.monotonic() - started) * 1000),
                )
            check_deadline()
            add_counter("internal_http_requests", 1)
            with self._http.stream(
                method,
                self.api_prefix + path,
                params=query,
                headers=headers,
                data=data,
                auth=auth,
                timeout=httpx.Timeout(min(15.0, max(
                    .001, deadline - time.monotonic(),
                ))),
            ) as response:
                check_deadline()
                status = response.status_code
                if path.startswith("/financial/"):
                    trace_id = response.headers.get("x-request-id")
                if is_models:
                    logger.info(
                        "AGIOne model response headers connection_id=%s "
                        "elapsed_ms=%s status=%s",
                        getattr(self.connection, "pk", None),
                        round((time.monotonic() - started) * 1000), status,
                    )
                if 300 <= response.status_code < 400:
                    raise _error("SOURCE_REDIRECT_BLOCKED")
                length = response.headers.get("content-length")
                if length is not None:
                    try:
                        if int(length) > MAX_BYTES:
                            raise _error("SOURCE_RESPONSE_TOO_LARGE")
                    except ValueError:
                        raise _error("SOURCE_SHAPE_CHANGED") from None
                body = bytearray()
                for chunk in response.iter_bytes():
                    check_deadline()
                    add_counter("internal_download_bytes", len(chunk))
                    if len(body) + len(chunk) > MAX_BYTES:
                        raise _error("SOURCE_RESPONSE_TOO_LARGE")
                    body.extend(chunk)
                check_deadline()
                return self._decode(response.status_code, body)

        try:
            result = self._bounded_io(perform, deadline)
            check_deadline()
            self.fetched_at = datetime.now(timezone.utc).isoformat()
            return result
        except httpx.TimeoutException as error:
            if isinstance(error, ResponseDeadlineExceeded):
                self.close(_deadline=deadline)
            logger.warning(
                "AGIOne upstream timeout connection_id=%s error_type=%s",
                getattr(self.connection, "pk", None), type(error).__name__,
            )
            failure = _error("SOURCE_TIMEOUT", 504)
            failure.diagnostic = {
                "network": "response_deadline" if isinstance(
                    error, ResponseDeadlineExceeded
                ) else "connect_timeout" if isinstance(
                    error, httpx.ConnectTimeout
                ) else "read_timeout" if isinstance(
                    error, httpx.ReadTimeout
                ) else "timeout",
            }
            self._add_diagnostic(failure, path, status)
            logger.warning(
                "AGIOne upstream timeout detail connection_id=%s stage=%s "
                "network=%s", getattr(self.connection, "pk", None),
                failure.diagnostic["stage"], failure.diagnostic["network"],
            )
            raise failure from None
        except httpx.RequestError as error:
            network = _network_failure(error)
            logger.warning(
                "AGIOne upstream request failed connection_id=%s error_type=%s "
                "network=%s",
                getattr(self.connection, "pk", None), type(error).__name__,
                network,
            )
            failure = _error("SOURCE_UNREACHABLE")
            failure.diagnostic = {"network": network}
            self._add_diagnostic(failure, path, status)
            raise failure from None
        except AgioneOpsError as error:
            self._add_diagnostic(error, path, status)
            error.diagnostic.update(safe_diagnostic({"trace_id": trace_id}))
            raise
        finally:
            if is_models:
                logger.info(
                    "AGIOne model request finished connection_id=%s "
                    "elapsed_ms=%s status=%s",
                    getattr(self.connection, "pk", None),
                    round((time.monotonic() - started) * 1000), status,
                )
            if guard is not None:
                guard()

    @staticmethod
    def _add_diagnostic(error, path, status):
        diagnostic = dict(getattr(error, "diagnostic", {}))
        if path == "/auth/oauth2/token":
            diagnostic["stage"] = "authentication"
        elif path == "/admin/user/info":
            diagnostic["stage"] = "identity"
        elif path == "/xapi/observability/call-logs":
            diagnostic["stage"] = "calls"
        elif path == "/xapi/observability/models/options":
            diagnostic["stage"] = "models"
        elif path.startswith("/financial/"):
            diagnostic["stage"] = "finance"
        else:
            diagnostic["stage"] = "source"
        if type(status) is int and 100 <= status <= 599:
            diagnostic["http_status"] = status
        error.diagnostic = diagnostic

    def _decode(self, status, content):
        if status == 429:
            raise _error("SOURCE_RATE_LIMITED", 429)
        if status in {401, 403}:
            raise _error(
                "SOURCE_FORBIDDEN" if status == 403 else "SOURCE_AUTH_FAILED",
                403 if status == 403 else 502,
            )
        try:
            body = json.loads(content)
        except (ValueError, UnicodeError):
            raise _error("SOURCE_NON_JSON") from None
        if not isinstance(body, dict):
            raise _error("SOURCE_SHAPE_CHANGED")
        business = body.get("status", body.get("code"))
        if isinstance(business, str) and business.isdecimal():
            business = int(business)
        if business is not None and type(business) is not int:
            raise _error("SOURCE_SHAPE_CHANGED")
        if business == 429:
            raise _error("SOURCE_RATE_LIMITED", 429)
        if business in {401, 403}:
            raise _error(
                (
                    "SOURCE_FORBIDDEN"
                    if business == 403
                    else "SOURCE_AUTH_FAILED"
                ),
                403 if business == 403 else 502,
            )
        if status == 424 and business == 1:
            raise _error("SOURCE_AUTH_FAILED")
        if not 200 <= status < 300 or business not in {None, 200}:
            raise _error("SOURCE_REJECTED")
        return body

    def _login(self):
        """Share one login/token across concurrent read-only requests."""
        with self._locked():
            return self._login_locked()

    def _login_locked(self):
        """Keep OAuth tokens only for this task-owned client instance."""
        if self._token and time.monotonic() < self._token_until:
            return
        credentials = self._credentials
        add_counter("upstream_authentications", 1)
        body = self._request(
            "POST",
            "/auth/oauth2/token",
            auth=httpx.BasicAuth(
                credentials["client_id"], credentials["client_secret"]
            ),
            data={
                "username": credentials["username"],
                "password": encrypt_password(
                    credentials["password"], credentials["password_aes_key"]
                ),
                "grant_type": "password",
            },
        )
        token = body.get("access_token")
        if not isinstance(token, str) or not token or len(token) > 16384:
            raise _error("SOURCE_AUTH_FAILED")
        try:
            expires = float(body.get("expires_in", 300))
        except (TypeError, ValueError):
            expires = 300
        if not math.isfinite(expires) or expires <= 0:
            expires = 300
        self._token = token
        self._token_until = time.monotonic() + max(1, min(expires, 86400) - 30)

    def _result(self, path, params=None):
        for attempt in range(2):
            try:
                body = self._request("GET", path, params=params)
            except AgioneOpsError as exc:
                if (
                    self.auth_mode != "password"
                    or attempt
                    or exc.code != "SOURCE_AUTH_FAILED"
                ):
                    raise
                self._token = ""
                self._token_until = 0
                continue
            if "result" not in body or body["result"] is None:
                raise _error("SOURCE_NO_RESULT")
            return body["result"]
        raise _error("SOURCE_AUTH_FAILED")

    def _identity_facts(self, info):
        if not isinstance(info, dict) or not isinstance(
            info.get("sysUser"), dict
        ):
            raise _error("SOURCE_SHAPE_CHANGED")
        user = info["sysUser"]
        tenant = user.get("tenantId")
        if (
            isinstance(tenant, bool)
            or not isinstance(tenant, (str, int))
            or not str(tenant)
        ):
            raise _error("SOURCE_IDENTITY_MISMATCH", 403)
        roles = info.get("roles", [])
        permissions = info.get("permissions", [])
        if not isinstance(roles, list) or not isinstance(permissions, list):
            raise _error("SOURCE_SHAPE_CHANGED")
        role_values = set()
        for role in roles:
            value = role if isinstance(role, str) else None
            if isinstance(role, dict):
                value = role.get("roleCode", role.get("code"))
            if isinstance(value, str):
                role_values.add(value.lower().removeprefix("role_"))
        observed = role_values.intersection({"provider", "operator"})
        return str(tenant), observed, user

    def _validate_identity(self, info):
        tenant, observed, user = self._identity_facts(info)
        if (
            tenant != self._expected_tenant
            or (
                self._credentials.get("username") is not None
                and user.get("username") != self._credentials["username"]
            )
        ):
            raise _error("SOURCE_IDENTITY_MISMATCH", 403)
        declared = self.connection.principal_kind
        if observed and declared not in observed:
            raise _error("SOURCE_IDENTITY_MISMATCH", 403)
        return {
            "tenant_id": tenant,
            "platform": self.connection.platform,
            "principal_kind": declared,
            "role_verified": declared in observed,
            "role_state": (
                "verified" if declared in observed else "not_verified"
            ),
            "fetchedAt": self.fetched_at,
        }

    def discover_identity(self, declared_role=None):
        """Discover a role or retain an explicit unverified selection."""
        with self._locked():
            tenant, observed, _user = self._identity_facts(
                self._result("/admin/user/info")
            )
            if len(observed) > 1:
                raise _error("SOURCE_ROLE_NOT_VERIFIED", 409)
            if observed and declared_role and declared_role not in observed:
                raise _error("SOURCE_IDENTITY_MISMATCH", 403)
            role = next(iter(observed), declared_role)
            if role not in {"provider", "operator"}:
                raise _error("SOURCE_ROLE_NOT_VERIFIED", 409)
            if not observed:
                provider = role == "provider"
                path = "/coperation/tenant/" + (
                    "provider-customers" if provider else "op-customers"
                )
                params = {"pageIndex": 1, "pageSize": 1}
                if not provider:
                    params["identityCode"] = "EU"
                result = self._result(path, params)
                if (
                    not isinstance(result, dict)
                    or not isinstance(result.get("data"), list)
                    or type(result.get("total")) is not int
                    or result["total"] < 0
                ):
                    raise _error("SOURCE_SHAPE_CHANGED")
            return {
                "tenant_id": tenant,
                "platform": self.connection.platform,
                "principal_kind": role,
                "role_verified": bool(observed),
                "role_state": "verified" if observed else "not_verified",
                "fetchedAt": self.fetched_at,
            }

    def identity(self):
        """Check actual tenant, optional username and explicit role evidence."""
        with self._locked():
            self._identity_deadline = time.monotonic() + IDENTITY_TIMEOUT_SECONDS
            try:
                identity = self._validate_identity(
                    self._result("/admin/user/info")
                )
            except AgioneOpsError:
                self._identity_cache = None
                self._token = ""
                raise
            finally:
                self._identity_deadline = None
            self._identity_cache = identity
            return dict(identity)

    def get(self, path, params=None):
        """Return the named read result; no arbitrary methods or paths exist."""
        if not isinstance(path, str) or not READ_PATHS.fullmatch(path):
            raise _error("READ_ONLY_ROUTE_BLOCKED", 400)
        if path == "/admin/user/info":
            with self._locked():
                info = self._result(path, params)
                self._identity_cache = self._validate_identity(info)
                return info
        if self._identity_cache is None:
            with self._locked():
                if self._identity_cache is None:
                    self.identity()
        return self._result(path, params)

    def page(
        self,
        path,
        params=None,
        *,
        page=1,
        page_size=100,
        all_pages=True,
        page_field="current",
        size_field="size",
        rows_field="records",
        key_field="id",
    ):
        """Reject truncation, moving totals and repeated upstream page IDs."""
        if (
            type(page) is not int
            or not 1 <= page <= MAX_PAGES
            or type(page_size) is not int
            or not 1 <= page_size <= 200
            or type(all_pages) is not bool
            or (all_pages and page != 1)
        ):
            raise _error("SOURCE_QUERY_INVALID", 400)
        for field in (page_field, size_field, rows_field, key_field):
            if not isinstance(field, str) or not re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_]{0,63}", field
            ):
                raise _error("SOURCE_QUERY_INVALID", 400)
        collected, keys, expected = [], set(), None
        for count, current in enumerate(range(page, MAX_PAGES + 1), 1):
            result = self.get(
                path,
                {**(params or {}), page_field: current, size_field: page_size},
            )
            if not isinstance(result, dict):
                raise _error("SOURCE_SHAPE_CHANGED")
            rows, total = result.get(rows_field), result.get("total")
            if (
                not isinstance(rows, list)
                or len(rows) > page_size
                or type(total) is not int
                or total < 0
            ):
                raise _error("SOURCE_SHAPE_CHANGED")
            if expected is None:
                expected = total
                if all_pages and total > MAX_PAGES * page_size:
                    raise _error("SOURCE_PAGE_LIMIT", 409)
            elif expected != total:
                raise _error("SOURCE_CHANGED_DURING_PAGING", 409)
            for row in rows:
                key = row.get(key_field) if isinstance(row, dict) else None
                if (
                    isinstance(key, bool)
                    or not isinstance(key, (str, int))
                    or not str(key).strip()
                ):
                    raise _error("SOURCE_RECORD_ID_MISSING")
                if str(key) in keys:
                    raise _error("SOURCE_DUPLICATE_PAGE", 409)
                keys.add(str(key))
                collected.append(row)
            if len(collected) > expected or (
                not rows and collected != [] and len(collected) != expected
            ):
                raise _error("SOURCE_INCOMPLETE_PAGING", 409)
            if not all_pages or len(collected) == expected:
                return {
                    "items": collected,
                    "total": total,
                    "page": page,
                    "page_size": page_size,
                    "pages_read": count,
                    "complete": page == 1 and len(collected) == total,
                    "fetchedAt": self.fetched_at,
                }
            if not rows:
                raise _error("SOURCE_INCOMPLETE_PAGING", 409)
        raise _error("SOURCE_PAGE_LIMIT", 409)

    def customers(self):
        """Use the principal-specific authorized directory contract."""
        provider = self.connection.principal_kind == "provider"
        path = "/coperation/tenant/" + (
            "provider-customers" if provider else "op-customers"
        )
        return self.page(
            path,
            {} if provider else {"identityCode": "EU"},
            page_field="pageIndex",
            size_field="pageSize",
            rows_field="data",
            key_field="customerTenantId" if provider else "tenantId",
        )

    def call_logs(self, start_time, end_time, **kwargs):
        return self.page(
            "/xapi/observability/call-logs",
            {"startTime": start_time, "endTime": end_time},
            **kwargs,
        )

    def close(self, *, _deadline=None):
        """Invalidate now; defer transport cleanup if IO is still running."""
        cleanup = False
        with self._io_lock:
            self._closed = True
            active = self._active_io
            if not active and not (
                self._http_closed or self._cleanup_queued
            ):
                self._cleanup_queued = True
                cleanup = True
        if cleanup:
            # Client slots bound the number of potentially blocked closers.
            worker = Thread(
                target=self._close_http,
                name="agione-native-close", daemon=True,
            )
            try:
                worker.start()
            except RuntimeError:
                with self._io_lock:
                    self._cleanup_queued = False
                logger.warning("AGIOne transport cleanup could not start")
        self._token = ""
        self._credentials.clear()
        self._identity_cache = None
        if not active:
            deadline = (
                time.monotonic() + MAX_RESPONSE_SECONDS
                if _deadline is None else _deadline
            )
            self._cleanup_done.wait(max(0, deadline - time.monotonic()))

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
