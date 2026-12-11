"""Read-only verification of recorded Feishu archive receipts."""

import httpx
from django.core.cache import cache

from quotation.models import StorageConnectionStatus
from quotation.services.feishu_client import FeishuAPIError
from quotation.services.storage_control import FeishuStorageProvider

# Use explicit missing/deleted codes, not permission errors or an empty result.
MISSING_CODES = {"1061003", "1061007", "90304", "90305", "95007"}


def archive_check_key(kind, receipt_id):
    return f"feishu-archive-check:{kind}:{receipt_id}"


def check_archive(kind, receipt_id, connection, token):
    key = archive_check_key(kind, receipt_id)
    result = "unknown"
    if token and connection and connection.status == StorageConnectionStatus.ACTIVE:
        try:
            provider = FeishuStorageProvider(connection)
            provider.client.batch_query_file_meta(
                provider.access_token(), token, with_url=False,
            )
            result = "present"
        except FeishuAPIError as exc:
            if str(exc.code) in MISSING_CODES:
                result = "missing"
        except (httpx.HTTPError, ValueError):
            pass
    cache.set(key, result, timeout=86400)
    return result
