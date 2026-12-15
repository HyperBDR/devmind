"""Read-only verification of recorded Feishu archive receipts."""

import logging
from hashlib import sha256

import httpx
from django.core.cache import cache

from quotation.models import DocumentReplica, StorageConnectionStatus
from quotation.services.feishu_client import FeishuAPIError
from quotation.services.storage_control import FeishuStorageProvider

logger = logging.getLogger(__name__)

# Use explicit missing/deleted codes, not permission errors or an empty result.
MISSING_CODES = {"1061003", "1061007", "90304", "90305", "95007"}


def archive_check_key(kind, receipt_id):
    return f"feishu-archive-check:{kind}:{receipt_id}"


def quote_archive_receipt_id(job_id: str, replica: DocumentReplica) -> str:
    """Keep checks specific to the recorded connection and remote receipt."""
    identity = (
        f"{replica.pk}:{replica.connection_id}:{replica.remote_file_token}"
    )
    return f"{job_id}:{sha256(identity.encode()).hexdigest()}"


def archive_file_missing(exc: FeishuAPIError) -> bool:
    """Require an explicit provider code for a missing archive file."""
    return str(exc.code) in MISSING_CODES


def check_archive(kind, receipt_id, connection, token):
    key = archive_check_key(kind, receipt_id)
    result = "unknown"
    failure = "receipt_or_connection_unavailable"
    if (
        token and connection
        and connection.status == StorageConnectionStatus.ACTIVE
    ):
        try:
            provider = FeishuStorageProvider(connection)
            meta = provider.client.batch_query_file_meta(
                provider.access_token(), token, with_url=False,
            )
            if kind == "quote" and (
                not isinstance(meta, dict) or not meta
                or meta.get("doc_token") not in (None, token)
            ):
                failure = "unexpected_file_metadata"
            else:
                result = "present"
        except FeishuAPIError as exc:
            if archive_file_missing(exc):
                result = "missing"
            else:
                code = str(exc.code)
                failure = (
                    f"feishu_{code}"
                    if len(code) <= 20 and code.isascii() and code.isdecimal()
                    else "feishu_verification_failed"
                )
        except httpx.HTTPError:
            failure = "feishu_transport_failure"
        except ValueError:
            failure = "feishu_connection_unavailable"
    if kind == "quote" and result == "unknown":
        logger.warning(
            "quotation_archive_verification_unavailable",
            extra={"archive_receipt_id": receipt_id, "error_code": failure},
        )
    cache.set(key, result, timeout=86400)
    return result
