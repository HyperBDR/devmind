from json import loads
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase

from quotation.services.feishu_client import (
    FeishuClient,
    FeishuDownloadTooLargeError,
)


class FeishuClientDownloadTests(SimpleTestCase):
    def test_download_stops_when_content_exceeds_limit(self):
        settings = SimpleNamespace(feishu_base_url="https://feishu.test")
        client = FeishuClient(settings=settings)
        transport = httpx.MockTransport(
            lambda _request: httpx.Response(200, content=b"oversized")
        )
        http_client = httpx.Client(transport=transport)

        with patch(
            "quotation.services.feishu_client.httpx.Client",
            return_value=http_client,
        ):
            with self.assertRaises(FeishuDownloadTooLargeError):
                client.download_file(
                    "access-token",
                    "file-token",
                    max_bytes=3,
                )

    def test_move_requests_the_linked_file_and_destination(self):
        requests = []

        def respond(request):
            requests.append(
                (request.method, request.url.path, loads(request.content)),
            )
            return httpx.Response(200, json={"code": 0, "data": {}})

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        client = FeishuClient(
            settings=SimpleNamespace(feishu_base_url="https://feishu.test"),
        )
        with patch(
            "quotation.services.feishu_client.httpx.Client",
            return_value=http_client,
        ):
            client.move_file(
                "access-token",
                file_token="linked-pdf",
                folder_token="confirmed-history",
            )
        self.assertEqual(requests, [(
            "POST",
            "/open-apis/drive/v1/files/linked-pdf/move",
            {"type": "file", "folder_token": "confirmed-history"},
        )])
