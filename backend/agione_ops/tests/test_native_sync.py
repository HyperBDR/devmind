"""Fake-only native collection, resumability and local-query regressions."""

import json
import hashlib
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from time import monotonic
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.utils import timezone

from agione_ops.client import AgioneOpsError
from agione_ops.models import (
    ConnectionGrant, DatasetVersion, SourceConnection, SyncRun,
)
from agione_ops.native_queries import query_live_operation
from agione_ops.native_snapshot_queries import (
    query_native_snapshot, validate_native_snapshot,
)
from agione_ops.native_sync import execute_native_sync
from agione_ops.native_sync_models import (
    NativePublishedSnapshot, NativeStagedRecord, NativeSyncShard,
)
from agione_ops.sync import LEASE_SECONDS, execute_sync, submit_sync
from agione_ops.tasks import refresh_native_accounts, run_sync

pytestmark = pytest.mark.django_db
ZONE = ZoneInfo("Asia/Shanghai")


@pytest.fixture
def native(settings, monkeypatch):
    settings.AGIONE_OPS_NATIVE_ENABLED = True
    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = True
    settings.AGIONE_OPS_ALLOWED_ENDPOINT_HOSTS = ["fake-native.example"]
    settings.AGIONE_OPS_NATIVE_CONCURRENCY = 3
    settings.AGIONE_OPS_NATIVE_SHARD_CONCURRENCY = 1
    settings.AGIONE_OPS_NATIVE_OVERLAP_SECONDS = 86400
    monkeypatch.setattr(
        run_sync._get_current_object(), "apply_async", Mock(),
    )
    monkeypatch.setattr(
        refresh_native_accounts._get_current_object(), "delay", Mock(),
    )
    user = get_user_model().objects.create_user(username=str(uuid.uuid4()))
    user.user_permissions.add(*Permission.objects.filter(
        content_type__app_label="agione_ops",
        codename__in=["run_sync", "view_business"],
    ))
    connection = SourceConnection.objects.create(
        name="Fake native", platform="pro", principal_kind="provider",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="100", enabled=True, created_by=user,
    )
    grant = ConnectionGrant.objects.create(
        connection=connection, user=user, can_view=True, can_sync=True,
    )
    connection.refresh_from_db()
    start = timezone.now().astimezone(ZONE).replace(
        hour=0, minute=0, second=0, microsecond=0,
    ) - timedelta(days=4)
    state = {
        "user": user, "connection": connection, "grant": grant,
        "start": start, "end": start + timedelta(days=2),
        "calls": [], "clients": [], "fail_day": None,
        "mutation": None, "dense": False,
        "rows": [{
            "id": str(1000 + day), "customerTenantId": "200",
            "modelId": "300", "userId": "400", "status": 1,
            "createTime": int((start + timedelta(
                days=day, hours=1,
            )).timestamp() * 1000),
            "promptTokens": 10, "completionTokens": 5, "totalTokens": 15,
            "prompt": "PRIVATE", "Authorization": "PRIVATE",
        } for day in range(2)],
    }

    class FakeClient:
        def __init__(self, source):
            self.connection = source
            self.closed = False
            state["clients"].append(self)

        def identity(self):
            return {
                "tenant_id": "100", "platform": "pro",
                "principal_kind": "provider", "role_state": "verified",
            }

        def get(self, path, params=None):
            state["calls"].append((path, deepcopy(params)))
            if path.endswith("provider-customers"):
                return {"total": 1, "data": [{
                    "customerTenantId": "200", "customerName": "Business",
                    "contact": "PRIVATE",
                }]}
            if path.endswith("models/options"):
                return [{"modelId": "300", "modelName": "Model"}]
            assert path.endswith("call-logs")
            at = datetime.strptime(
                params["startTime"], "%Y-%m-%d %H:%M:%S",
            ).replace(tzinfo=ZONE)
            stop = datetime.strptime(
                params["endTime"], "%Y-%m-%d %H:%M:%S",
            ).replace(tzinfo=ZONE)
            if state["mutation"]:
                state["mutation"]()
            if state["fail_day"] == at.date():
                raise AgioneOpsError("SOURCE_TIMEOUT", status_code=504)
            if state["dense"] and stop - at > timedelta(hours=1):
                return {"total": 50000, "records": []}
            rows = [deepcopy(x) for x in state["rows"] if (
                at.timestamp() * 1000 <= x["createTime"]
                <= stop.timestamp() * 1000
            )]
            offset = (params["current"] - 1) * params["size"]
            return {
                "total": len(rows),
                "records": rows[offset:offset + params["size"]],
            }

        def close(self):
            self.closed = True

    state["factory"] = FakeClient
    return state


def submit(native, key=None):
    return submit_sync(
        native["connection"], native["user"], native["start"], native["end"],
        "Asia/Shanghai", key or str(uuid.uuid4()),
    )[0]


def test_legacy_worker_can_write_finance_after_diagnostics_migration(native):
    from django.db import connection
    from django.db.migrations.loader import MigrationLoader

    from agione_ops.native_sync_models import NativeFinanceProjection, NativeFinanceRun

    legacy = MigrationLoader(connection).project_state(
        [("agione_ops", "0026_native_snapshot_chunks")]
    ).apps
    source = native["connection"]
    run = submit(native)
    common = {
        "connection_id": source.pk, "user_id": native["user"].pk, "run_id": run.pk,
    }
    old_run = legacy.get_model("agione_ops", "NativeFinanceRun").objects.create(
        **common, generation=uuid.uuid4().hex,
    )
    old_projection = legacy.get_model(
        "agione_ops", "NativeFinanceProjection",
    ).objects.create(
        **common, operator_id=source.pk,
        config_version=source.config_version,
        credential_version=source.credential_version,
        operator_config_version=source.config_version,
        operator_credential_version=source.credential_version,
    )

    assert NativeFinanceRun.objects.get(pk=old_run.pk).diagnostic == {}
    projection = NativeFinanceProjection.objects.get(pk=old_projection.pk)
    assert projection.diagnostic == {}
    assert projection.preview is None


def collect(native, run=None):
    run = run or submit(native)
    return run, execute_native_sync(run.pk, client_factory=native["factory"])


def test_snapshot_digest_matches_canonical_json():
    from agione_ops.native_sync import digest

    data = {"rows": [{"id": "中", "value": 1}], "meta": {"b": 2, "a": 1}}
    encoded = json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    assert digest(data) == hashlib.sha256(encoded).hexdigest()


def test_identity_renews_between_requests_and_restores_guard(native):
    from agione_ops.native_sync import _identity

    calls = []
    client = native["factory"](native["connection"])
    old_guard = lambda: calls.append("original")
    client.io_guard = old_guard
    original_identity = client.identity

    def identity():
        client.io_guard()
        client.io_guard()
        return original_identity()

    client.identity = identity
    _identity(client, native["connection"],
              lambda phase: calls.append(phase))
    assert calls == ["identity", "identity"]
    assert client.io_guard is old_guard


def test_streamed_snapshot_digest_matches_existing_format():
    from agione_ops.native_sync import digest, digest_snapshot_rows

    data = {
        "metadata": {"label": "中文", "version": 1},
        "customers": {"1": {"name": "测试"}},
        "models": {},
        "finance": {"available": False},
        "rows": [{"id": 1}, {"id": 2}],
    }
    metadata = {key: value for key, value in data.items() if key != "rows"}
    assert digest_snapshot_rows(metadata, iter(data["rows"])) == digest(data)
    data["rows"] = []
    assert digest_snapshot_rows(metadata, iter(())) == digest(data)


def test_composite_rows_loads_versions_once_and_preserves_slice_order(
    monkeypatch,
):
    from types import SimpleNamespace

    from agione_ops import native_snapshot_queries as queries

    def row(record_id, day):
        return {"record_id": record_id, "occurred_at": f"2026-01-0{day}T12:00:00+00:00"}

    first = SimpleNamespace(data={
        "customers": {"1": {}}, "rows": [row("a", 1), row("c", 3)],
    })
    second = SimpleNamespace(data={
        "customers": {"1": {}}, "rows": [row("b", 2)],
    })
    fetch = Mock(return_value=second)
    monkeypatch.setattr(
        queries.NativePublishedSnapshot.objects, "select_related",
        Mock(return_value=SimpleNamespace(get=fetch)),
    )
    monkeypatch.setattr(queries, "validate_snapshot_data", Mock())
    parts = [{
        "version": version, "digest": "digest",
        "start": f"2026-01-0{day}T00:00:00+00:00",
        "end": f"2026-01-0{day + 1}T00:00:00+00:00",
    } for version, day in (("first", 1), ("second", 2), ("first", 3))]
    rows = queries._composite_rows(parts, first, "first")
    assert [item["record_id"] for item in rows] == ["a", "b", "c"]
    fetch.assert_called_once_with(version_id="second")


def test_composite_rows_rejects_conflicting_duplicate(monkeypatch):
    from types import SimpleNamespace

    from agione_ops import native_snapshot_queries as queries

    first = SimpleNamespace(data={"customers": {"1": {}}, "rows": [{
        "record_id": "1", "occurred_at": "2026-01-01T12:00:00+00:00",
        "value": 1,
    }]})
    second = SimpleNamespace(data={"customers": {"1": {}}, "rows": [{
        "record_id": "1", "occurred_at": "2026-01-01T12:00:00+00:00",
        "value": 2,
    }]})
    monkeypatch.setattr(
        queries.NativePublishedSnapshot.objects, "select_related",
        Mock(return_value=SimpleNamespace(get=Mock(return_value=second))),
    )
    monkeypatch.setattr(queries, "validate_snapshot_data", Mock())
    parts = [{"version": version, "digest": "digest",
              "start": "2026-01-01T00:00:00+00:00",
              "end": "2026-01-02T00:00:00+00:00"}
             for version in ("first", "second")]
    with pytest.raises(AgioneOpsError, match="SOURCE_DUPLICATE_PAGE"):
        queries._composite_rows(parts, first, "first")


def test_publish_large_snapshot_preserves_all_records(native):
    from agione_ops.native_analytics import normalize_log
    from agione_ops.native_finance import unavailable_finance
    from agione_ops.native_sync import _prepare, _publish, digest
    from agione_ops.snapshot_queries import query_operation
    from agione_ops.sync import _checkpoint, _claim

    native["end"] = native["start"] + timedelta(days=1)
    run = submit(native)
    run, connection, lease_token, epoch = _claim(run.pk)
    run._token, run._epoch = lease_token, epoch

    def checkpoint(phase):
        _checkpoint(run.pk, lease_token, epoch, phase, 0, None)

    source = native["factory"](connection)
    state = _prepare(run, connection, source, checkpoint)
    shard = run.native_shards.get()
    row = normalize_log(native["rows"][0], shard.window_start, shard.window_end)
    count = 65260
    for start in range(0, count, 1000):
        batch = []
        for index in range(start, min(start + 1000, count)):
            item = {**row, "record_id": str(index + 1)}
            batch.append(NativeStagedRecord(
                run=run, shard=shard, record_id=item["record_id"],
                occurred_at=shard.window_start + timedelta(hours=1),
                content_digest=digest(item), data=item,
            ))
        NativeStagedRecord.objects.bulk_create(batch, batch_size=1000)
    NativeSyncShard.objects.filter(pk=shard.pk).update(
        status="succeeded", record_count=count,
    )
    finance = unavailable_finance("NATIVE_FINANCE_DEFERRED")
    finance["mode"] = "snapshot"
    result = _publish(run, connection, state, finance, checkpoint)
    assert result["status"] == "succeeded"
    snapshot = NativePublishedSnapshot.objects.get(version__run=run)
    from agione_ops.snapshot_chunks import snapshot_rows
    assert snapshot.data["rows"] == []
    assert sum(1 for _ in snapshot_rows(snapshot)) == count
    assert snapshot.content_digest == digest(snapshot.data)
    result = query_operation(connection, native["user"], {
        "operation": "dashboard", "payload": {},
        "data_version": result["dataVersion"],
    })
    assert result["state"] == "ready"


def test_native_publish_is_atomic_normalized_and_redelivery_safe(native):
    run, result = collect(native)
    assert result["status"] == "succeeded"
    snapshot = NativePublishedSnapshot.objects.get(version__run=run)
    assert snapshot.version.coverage["pagingComplete"] is True
    assert len(snapshot.data["rows"]) == 2
    assert "PRIVATE" not in json.dumps(snapshot.data)
    assert NativeStagedRecord.objects.count() == 2
    assert all(client.closed for client in native["clients"])
    assert execute_sync(str(run.pk))["status"] == "succeeded"
    assert DatasetVersion.objects.count() == 1
    native["connection"].refresh_from_db()
    assert native["connection"].active_run_id is None


def test_staging_rejects_same_record_from_different_shards(native):
    from agione_ops.native_analytics import normalize_log
    from agione_ops.native_sync import _prepare, _stage
    from agione_ops.sync import _checkpoint, _claim

    run, connection, token, epoch = _claim(submit(native).pk)
    run._token, run._epoch = token, epoch
    checkpoint = lambda phase: _checkpoint(run.pk, token, epoch, phase)
    source = native["factory"](connection)
    _prepare(run, connection, source, checkpoint)
    first, second = list(run.native_shards.all())
    first_row = normalize_log(
        native["rows"][0], first.window_start, first.window_end,
    )
    second_row = normalize_log(
        native["rows"][1], second.window_start, second.window_end,
    )
    second_row["record_id"] = first_row["record_id"]
    _stage(run, first, [first_row], 1, 0, checkpoint)
    with pytest.raises(AgioneOpsError, match="SOURCE_DUPLICATE_PAGE"):
        _stage(run, second, [second_row], 1, 0, checkpoint)
    stored = NativeStagedRecord.objects.get(run=run)
    assert stored.shard_id == first.pk
    assert stored.data == first_row


def test_restaging_same_shard_removes_obsolete_records(native):
    from agione_ops.native_analytics import normalize_log
    from agione_ops.native_sync import _prepare, _stage
    from agione_ops.sync import _checkpoint, _claim

    run, connection, token, epoch = _claim(submit(native).pk)
    run._token, run._epoch = token, epoch
    checkpoint = lambda phase: _checkpoint(run.pk, token, epoch, phase)
    _prepare(run, connection, native["factory"](connection), checkpoint)
    shard = run.native_shards.first()
    row = normalize_log(native["rows"][0], shard.window_start, shard.window_end)
    _stage(run, shard, [row, {**row, "record_id": "9999"}], 1, 0, checkpoint)
    _stage(run, shard, [row], 1, 0, checkpoint)
    assert list(run.native_staging.values_list("record_id", flat=True)) == [
        row["record_id"],
    ]


def test_page_fetch_refills_available_slot_and_preserves_order():
    from threading import Event
    from types import SimpleNamespace

    from agione_ops.native_sync import _read_shard

    fourth_started = Event()
    start = datetime(2026, 10, 1, tzinfo=ZONE)
    shard = SimpleNamespace(
        window_start=start, window_end=start + timedelta(days=1),
    )

    class Client:
        def get(self, path, params):
            page = params["current"]
            if page == 2:
                assert fourth_started.wait(2)
            if page == 4:
                fourth_started.set()
            return {
                "total": 800,
                "records": [{"id": str((page - 1) * 200 + index)}
                            for index in range(1, 201)],
            }

    rows, pages = _read_shard(Client(), shard, 2, lambda phase: None)
    assert pages == 4
    assert [int(row["id"]) for row in rows] == list(range(1, 801))


def test_dashboard_selects_snapshot_covering_requested_dates(native):
    from agione_ops.queries import query_dashboard

    start, end = native["start"], native["end"]
    _, first = collect(native)
    native["start"] = start - timedelta(days=3)
    native["end"] = start - timedelta(days=1)
    _, second = collect(native)
    assert second["status"] == "succeeded"
    result = query_dashboard(
        native["connection"], native["user"], window_start=start,
        window_end=end,
    )
    assert str(result["dataVersion"]) == str(first["dataVersion"])
    missing = query_dashboard(
        native["connection"], native["user"],
        window_start=start - timedelta(days=10), window_end=end,
    )
    assert missing["state"] == "ready"
    assert missing["coverage"]["partial"] is True
    assert missing["coverage"]["missingDays"]
    assert missing["summary"]["requestCount"] == 2



def test_dashboard_combines_complete_snapshots_without_upstream(native):
    from agione_ops.queries import query_dashboard
    from agione_ops.snapshot_queries import query_operation

    start = native["start"]
    for day in (2, 3):
        row = deepcopy(native["rows"][0])
        row["id"] = str(1000 + day)
        at = start + timedelta(days=day, hours=1)
        row["createTime"] = int(at.timestamp() * 1000)
        native["rows"].append(row)
    collect(native)
    native["start"] = start + timedelta(days=2)
    native["end"] = start + timedelta(days=4)
    collect(native)
    before = len(native["calls"])
    frame = query_dashboard(native["connection"], native["user"],
                            window_start=start, window_end=native["end"])
    assert frame["state"] == "ready"
    assert frame["snapshotResponse"]["data"]["summary"]["requestCount"] == 4
    query = {"operation": "analysis", "data_version": frame["dataVersion"],
             "window": {"start": start, "end_exclusive": native["end"],
                        "timezone": "Asia/Shanghai"},
             "payload": {"group_by": ["customerTenantId"],
                         "metrics": ["requestCount"]}}
    result = query_operation(native["connection"], native["user"], query)
    assert result["data"]["rows"][0]["metrics"]["requestCount"] == 4
    assert len(native["calls"]) == before
    native["rows"].pop()
    collect(native)
    pinned = query_operation(native["connection"], native["user"], query)
    assert pinned["data"]["rows"][0]["metrics"]["requestCount"] == 4


@pytest.mark.parametrize(
    "part", ["current", "current_partial", "previous", "previous_single"],
)
def test_dashboard_directory_conflict(native, part, monkeypatch, settings):
    from rest_framework.test import APIClient

    from agione_ops import native_snapshot_queries

    settings.AGIONE_OPS_QUERY_CACHE_ENABLED = True
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        },
    }
    composite_rows = Mock(wraps=native_snapshot_queries._composite_rows)
    monkeypatch.setattr(
        native_snapshot_queries, "_composite_rows", composite_rows,
    )

    start = native["start"] - timedelta(days=7)
    row = native["rows"][0]
    native["rows"] = [
        {**row, "id": str(1000 + day), "createTime": int(
            (start + timedelta(days=day, hours=1)).timestamp() * 1000
        )}
        for day in range(7)
    ]

    class DirectoryClient(native["factory"]):
        def get(self, path, params=None):
            result = super().get(path, params)
            if path.endswith("provider-customers") and native["extra_customer"]:
                result["data"].append({
                    "customerTenantId": "201", "customerName": "Additional",
                })
                result["total"] = 2
            return result

    native["factory"] = DirectoryClient
    if part == "current_partial":
        save = DatasetVersion.save

        def save_partial_baseline(version, *args, **kwargs):
            if not native["extra_customer"]:
                version.coverage = {**version.coverage, "partial": True}
            return save(version, *args, **kwargs)

        monkeypatch.setattr(DatasetVersion, "save", save_partial_baseline)
    windows = {
        "current": [(0, 3, True), (3, 7, False)],
        "current_partial": [(0, 3, True), (3, 7, False)],
        "previous": [(-7, -3, True), (-3, 0, False), (0, 7, False)],
        "previous_single": [(-7, 0, True), (0, 7, False)],
    }[part]
    for left, right, extra_customer in windows:
        native["start"] = start + timedelta(days=left)
        native["end"] = start + timedelta(days=right)
        native["extra_customer"] = extra_customer
        _, result = collect(native)
        assert result["status"] == "succeeded"

    before = len(native["calls"])
    client = APIClient()
    client.force_authenticate(native["user"])
    connection_id = native["connection"].pk
    url = f"/api/v1/agione-ops/connections/{connection_id}/dashboard/query/"
    window = {
        "start": start.isoformat(),
        "end_exclusive": (start + timedelta(days=7)).isoformat(),
        "timezone": "Asia/Shanghai",
    }
    response = client.post(url, {"window": window}, format="json")
    assert len(native["calls"]) == before
    if part in {"current", "current_partial"}:
        core = client.post(url + "?core=1", {"window": window}, format="json")
        assert core.status_code == 200
        core_frame = core.json()["data"]
        assert core_frame["fallbackReason"] == "SNAPSHOT_DIRECTORY_CHANGED"
        assert core_frame["summary"]["requestCount"] == 4
        assert core_frame["coverage"]["partial"] is True
        assert len(core_frame["coverage"]["missingDays"]) == 3
        assert len(native["calls"]) == before
    if part == "current_partial":
        assert response.status_code == 409
        assert response.json()["data"]["detail"] == "SNAPSHOT_DIRECTORY_CHANGED"
        return

    assert response.status_code == 200
    frame = response.json()["data"]
    assert frame["state"] == "ready"
    assert frame["dataVersion"] == result["dataVersion"]
    assert len(native["calls"]) == before
    if part == "current":
        assert frame["fallbackReason"] == "SNAPSHOT_DIRECTORY_CHANGED"
        assert datetime.fromisoformat(frame["window"]["start"]) == (
            start + timedelta(days=3)
        )
        assert frame["summary"]["requestCount"] == 4
        assert frame["provenance"]["fetchedAt"]
        assert composite_rows.call_count
        composite_rows.reset_mock()

        repeated = client.post(url, {"window": window}, format="json")
        assert repeated.status_code == 200
        assert repeated.json()["data"] == frame
        composite_rows.assert_not_called()

        native["start"] = start
        native["end"] = start + timedelta(days=7)
        _, replacement = collect(native)
        assert replacement["status"] == "succeeded"
        restored = client.post(url, {"window": window}, format="json")
        assert restored.status_code == 200
        restored_frame = restored.json()["data"]
        assert restored_frame["dataVersion"] == replacement["dataVersion"]
        assert "fallbackReason" not in restored_frame
        assert restored_frame["summary"]["requestCount"] == 7
    else:
        assert "fallbackReason" not in frame
        assert frame["summary"]["requestCount"] == 7
        comparison = frame["snapshotResponse"]["data"]["comparison"]
        assert comparison["state"] == "UNAVAILABLE"
        assert comparison["reasonCode"] == "SNAPSHOT_DIRECTORY_CHANGED"
        assert comparison["summary"] is None

    native["grant"].can_view = False
    native["grant"].save(update_fields=["can_view"])
    denied = client.post(url, {"window": window}, format="json")
    assert denied.status_code == 404


def test_dashboard_core_comparison_and_finance_share_a_pinned_scope(
    native, monkeypatch, settings,
):
    from agione_ops import native_snapshot_queries as queries
    from agione_ops.snapshot_queries import dashboard_frame, query_operation

    settings.AGIONE_OPS_QUERY_CACHE_ENABLED = False
    start, end = native["start"], native["end"]
    native["start"], native["end"] = start - (end - start), start
    native["rows"].append({
        **native["rows"][0],
        "id": "4999",
        "createTime": int((start - timedelta(hours=1)).timestamp() * 1000),
    })
    _, prior = collect(native)
    native["start"], native["end"] = start, end
    _, current = collect(native)
    source, user = native["connection"], native["user"]
    original = queries._rows_in_window
    rows = Mock(wraps=original)
    monkeypatch.setattr(queries, "_rows_in_window", rows)

    frame = dashboard_frame(source, user, None, start, end, core_only=True)
    core = frame["snapshotResponse"]
    assert core["operation"] == "dashboard_core"
    assert core["data"]["comparison"]["state"] == "PENDING"
    assert "finance" not in core["data"]
    assert frame["summary"]["requestCount"] == 2
    assert [str(call.args[0].pk) for call in rows.call_args_list] == [
        current["dataVersion"],
    ]
    rows.reset_mock()

    query = {"data_version": frame["dataVersion"], "window": frame["window"]}
    comparison = query_operation(source, user, {
        **query, "operation": "dashboard_comparison",
    })
    assert comparison["data"]["comparison"]["summary"]["requestCount"] == 1
    assert [str(call.args[0].pk) for call in rows.call_args_list] == [
        prior["dataVersion"],
    ]
    rows.reset_mock()
    finance = query_operation(source, user, {**query, "operation": "finance"})
    rows.assert_not_called()
    assert finance["snapshotScope"] == comparison["snapshotScope"]
    assert comparison["snapshotScope"] == core["snapshotScope"]
    assert finance["authorizationScope"] == frame["authorizationScope"]

    empty_frame = dashboard_frame(
        source, user, None, start - timedelta(days=30), start - timedelta(days=28),
        core_only=True,
    )
    assert empty_frame["state"] == "not_collected"
    assert empty_frame["authorizationScope"] == frame["authorizationScope"]
    native["grant"].can_sync = False
    native["grant"].save()
    with pytest.raises(AgioneOpsError, match="SNAPSHOT_EPOCH_CHANGED"):
        query_operation(source, user, {
            **query, "operation": "dashboard_comparison",
        })


def test_finance_poll_reads_only_authorized_state(native, settings):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from rest_framework.test import APIClient

    from agione_ops.native_sync_models import NativeFinanceProjection

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    grant = ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    collect(native)
    source = native["connection"]
    client = APIClient()
    client.force_authenticate(native["user"])
    url = f"/api/v1/agione-ops/connections/{source.pk}/finance/status/"
    with CaptureQueriesContext(connection) as sql:
        status = client.get(url)
    assert status.status_code == 200
    assert status.json()["data"]["refreshState"] == "queued"
    for query in sql.captured_queries:
        assert "native_published_snapshot" not in query["sql"]
        assert '"devmind_agione_native_finance_projection"."data"' not in (
            query["sql"]
        )
    NativeFinanceProjection.objects.update(
        updated_at=timezone.now() - timedelta(minutes=21),
    )
    expired = client.get(url).json()["data"]
    assert expired["refreshState"] == "failed"
    assert expired["refreshError"] == "FINANCE_REFRESH_TIMEOUT"
    grant.can_view = False
    grant.save()
    assert client.get(url).json()["data"]["refreshState"] == "not_collected"


def test_native_refresh_reuses_only_same_window_and_access(native):
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(native["user"])
    source = native["connection"]
    url = f"/api/v1/agione-ops/connections/{source.pk}/sync-runs/"
    window = {"start": native["start"].isoformat(),
              "endExclusive": native["end"].isoformat()}

    def submit_window(body):
        return client.post(url, {"window": body}, format="json",
                           HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))

    first = submit_window(window)
    same = submit_window(window)
    assert first.status_code == 202
    assert same.status_code == 200
    assert same.json()["data"]["runId"] == first.json()["data"]["runId"]
    assert same.json()["data"]["queuedAt"]
    assert SyncRun.objects.count() == 1
    another = submit_window({
        **window, "start": (native["start"] + timedelta(hours=1)).isoformat(),
    })
    assert another.status_code == 409
    assert "runId" not in another.json()["data"]

    other_user = get_user_model().objects.create_user(username="other-refresh")
    other_user.user_permissions.set(native["user"].user_permissions.all())
    ConnectionGrant.objects.create(
        connection=source, user=other_user, can_view=True, can_sync=True,
    )
    client.force_authenticate(other_user)
    forbidden = submit_window(window)
    assert forbidden.status_code == 409
    assert forbidden.json()["data"]["errorCode"] == "CONNECTION_BUSY"
    assert "runId" not in forbidden.json()["data"]


def test_manual_refresh_reuses_same_dates_across_seconds(native, monkeypatch):
    """The same requested dates must keep the first extended cutoff."""
    from rest_framework.test import APIClient

    from agione_ops.models import NotificationRules

    source = native["connection"]
    NotificationRules.objects.create(
        connection=source, user=native["user"], config={"enabled": True},
    )
    client = APIClient()
    client.force_authenticate(native["user"])
    today = native["end"]
    window = {
        "start": native["start"].isoformat(),
        "endExclusive": today.isoformat(),
    }
    results = []
    for second in (1, 2):
        now = today + timedelta(hours=1, seconds=second)
        monkeypatch.setattr(timezone, "now", Mock(return_value=now))
        results.append(client.post(
            f"/api/v1/agione-ops/connections/{source.pk}/sync-runs/",
            {"window": window}, format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        ))
    assert [r.status_code for r in results] == [202, 200]
    assert SyncRun.objects.get().window_end == today + timedelta(hours=1, seconds=1)


def test_queued_refresh_survives_heartbeat_deadline(native):
    """Reserve the original message until the queue grace period ends."""
    from agione_ops.sync import recover_expired_run

    run = submit(native)
    now = timezone.now()
    SyncRun.objects.filter(pk=run.pk).update(
        created_at=now - timedelta(seconds=125),
    )
    SourceConnection.objects.filter(pk=run.connection_id).update(
        lease_expires_at=now - timedelta(seconds=5),
    )
    assert not recover_expired_run(run.connection_id)
    same, created = submit_sync(
        native["connection"], native["user"], native["start"],
        native["end"], "Asia/Shanghai", str(uuid.uuid4()),
        reuse_active=True,
    )
    assert not created and same.pk == run.pk
    assert (same.status, same.attempt, same.heartbeat_at) == ("queued", 0, None)
    assert SyncRun.objects.count() == 1
    assert collect(native, run)[1]["status"] == "succeeded"


def test_abandoned_queue_can_be_replaced_after_grace(native):
    """Fence a late delivery once a replacement owns the connection."""
    run = submit(native)
    now = timezone.now()
    SyncRun.objects.filter(pk=run.pk).update(
        created_at=now - timedelta(minutes=6),
    )
    SourceConnection.objects.filter(pk=run.connection_id).update(
        lease_expires_at=now - timedelta(minutes=4),
    )
    replacement = submit(native)
    run.refresh_from_db()
    assert (run.status, run.error_code) == ("interrupted", "LEASE_EXPIRED")
    assert replacement.pk != run.pk
    execute_native_sync(run.pk, client_factory=native["factory"])
    assert not native["calls"]
    assert collect(native, replacement)[1]["status"] == "succeeded"


@pytest.mark.django_db(transaction=True)
def test_native_refresh_concurrency_accepts_a_single_run(native, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection

    if connection.vendor != "postgresql":
        pytest.skip("Concurrent connection leases require PostgreSQL")
    # A shared_task proxy can resolve to different apps across threads.
    # Intercept the task at the dispatch import, before proxy resolution.
    task = Mock(spec=["apply_async"])
    monkeypatch.setattr("agione_ops.tasks.run_sync", task)
    start = Barrier(2, timeout=5)

    def submit_refresh():
        try:
            start.wait()
            return submit_sync(
                native["connection"], native["user"], native["start"],
                native["end"], "Asia/Shanghai", str(uuid.uuid4()),
                reuse_active=True,
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit_refresh) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert len({run.pk for run, _ in results}) == SyncRun.objects.count() == 1
    assert sum(created for _, created in results) == 1
    queued = SyncRun.objects.get()
    task.apply_async.assert_called_once_with(
        args=[str(queued.pk)], task_id=queued.celery_id, retry=False,
    )


def test_incremental_projects_a_matching_history_directory_once(
    native, settings, caplog,
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    settings.AGIONE_OPS_NATIVE_OVERLAP_SECONDS = 3600
    native["end"] += timedelta(days=1)
    _, full = collect(native)
    assert full["status"] == "succeeded"
    caplog.clear()
    with caplog.at_level("INFO"), CaptureQueriesContext(connection) as sql:
        _, incremental = collect(native)
    assert incremental["status"] == "succeeded"
    projected = [item for item in sql.captured_queries
                 if '"reuse_directory"' in item["sql"]]
    assert len(projected) == 1
    previous, updated = [
        NativePublishedSnapshot.objects.get(pk=result["dataVersion"])
        for result in (full, incremental)
    ]
    assert previous.data["rows"] == updated.data["rows"]
    record = next(item for item in caplog.records
                  if item.msg.startswith("AGIOne sync timing"))
    _, _, queue_ms, stages, counts, failure, worker_rss, _ = record.args
    assert queue_ms >= 0 and worker_rss > 0 and failure is None
    assert counts["reused_rows"] == 2
    assert {"history_reuse_ms", "upstream_io_sum_ms", "staging_ms",
            "publish_build_ms", "publish_validate_ms", "publish_slot_wait_ms"
            } <= stages.keys()


def test_composite_snapshot_reads_disjoint_chunk_ranges_once(native):
    from types import SimpleNamespace

    from django.db import connection, models
    from django.test.utils import CaptureQueriesContext

    from agione_ops.native_snapshot_queries import _composite_rows
    from agione_ops.native_sync import digest
    from agione_ops.native_sync_models import NativeSnapshotChunk

    _, result = collect(native)
    version = NativePublishedSnapshot.objects.get(pk=result["dataVersion"])
    sample = version.data["rows"][0]
    start = native["start"]
    manifest = {**version.data, "rows": [], "chunkDigests": []}
    for pos, minute in enumerate((1, 11, 21)):
        at = (start + timedelta(minutes=minute)).isoformat()
        batch = [{**sample, "record_id": str(pos + 100), "occurred_at": at}]
        manifest["chunkDigests"].append([digest(batch), at, at])
        models.QuerySet(model=NativeSnapshotChunk).bulk_create([
            NativeSnapshotChunk(
                version_id=version.pk, position=pos, rows=batch,
            ),
        ])
    snapshot = SimpleNamespace(
        pk=version.pk, data=manifest, content_digest=digest(manifest),
    )
    parts = [
        {
            "version": str(snapshot.pk), "digest": snapshot.content_digest,
            "start": (start + timedelta(minutes=left)).isoformat(),
            "end": (start + timedelta(minutes=right)).isoformat(),
        }
        for left, right in ((0, 2), (2, 4), (20, 22))
    ]
    with CaptureQueriesContext(connection) as sql:
        rows = _composite_rows(parts, snapshot, snapshot.pk)
    assert [row["record_id"] for row in rows] == ["100", "102"]
    selects = [item["sql"] for item in sql.captured_queries
               if "native_snapshot_chunk" in item["sql"]]
    assert len(selects) == 1 and "IN (0, 2)" in selects[0]


def test_daily_finance_projection_passes_snapshot_validation(native):
    from agione_ops.native_finance import aggregate_finance
    from agione_ops.native_sync import digest, validate_snapshot_data

    _, result = collect(native)
    snapshot = NativePublishedSnapshot.objects.get(
        version_id=result["dataVersion"],
    )
    day = native["start"].date().isoformat()
    finance = aggregate_finance([("200", [], {
        "currentCycle": day[:7],
        "trend": [{"date": day, "consumedCredit": "2.50",
                   "topUpCredit": "10"}],
    })], 1, day[:7], timezone.now().isoformat())
    finance["mode"] = "snapshot"
    data = {**snapshot.data, "finance": finance}
    validate_snapshot_data(data, digest(data))


def test_snapshot_validation_allows_customer_email_labels(native):
    from agione_ops.native_sync import digest, validate_snapshot_data

    _, result = collect(native)
    snapshot = NativePublishedSnapshot.objects.get(
        version_id=result["dataVersion"],
    )
    data = deepcopy(snapshot.data)
    data["customers"]["200"]["name"] = "owner@example.com"

    validate_snapshot_data(data, digest(data))


def test_native_submit_is_uuid_only_no_source_and_single_inflight(native):
    run = submit(native, "same")
    again = submit(native, "same")
    assert again.pk == run.pk
    assert not native["calls"] and not native["clients"]
    with pytest.raises(AgioneOpsError, match="CONNECTION_BUSY"):
        submit(native, "different")


def test_failed_shard_alone_retries_and_does_not_expose_partial_version(native):
    native["fail_day"] = (native["start"] + timedelta(days=1)).date()
    run, result = collect(native)
    assert result["status"] == "retrying"
    assert not DatasetVersion.objects.exists()
    assert NativeSyncShard.objects.filter(status="succeeded").count() == 1
    assert NativeSyncShard.objects.filter(status="failed").count() == 1
    before = len(native["calls"])
    native["fail_day"] = None
    SourceConnection.objects.filter(pk=native["connection"].pk).update(
        lease_expires_at=timezone.now() + timedelta(seconds=LEASE_SECONDS),
    )
    _, result = collect(native, run)
    assert result["status"] == "succeeded"
    log_calls = [p for path, p in native["calls"][before:]
                 if path.endswith("call-logs")]
    assert len(log_calls) == 1
    assert log_calls[0]["startTime"].startswith(str(
        (native["start"] + timedelta(days=1)).date(),
    ))
    assert NativeStagedRecord.objects.count() == 2


def test_oversized_days_split_to_hours_and_publish_once(native, settings):
    native["dense"] = True
    settings.AGIONE_OPS_NATIVE_SHARD_MAX_PAGES = 1
    _, result = collect(native)
    assert result["status"] == "succeeded"
    assert NativeSyncShard.objects.filter(status="split").count() == 2
    assert NativeSyncShard.objects.filter(status="succeeded").count() == 48
    assert NativeStagedRecord.objects.count() == 2


@pytest.mark.parametrize("mutation", ["inactive", "credential", "grant"])
def test_fresh_authority_or_epoch_change_cannot_publish(native, mutation):
    def change():
        native["mutation"] = None
        if mutation == "inactive":
            get_user_model().objects.filter(pk=native["user"].pk).update(
                is_active=False,
            )
        elif mutation == "credential":
            SourceConnection.objects.filter(pk=native["connection"].pk).update(
                credential_version=2,
            )
        else:
            native["grant"].can_sync = False
            native["grant"].save()

    native["mutation"] = change
    _, result = collect(native)
    assert result["status"] == "revoked"
    assert not DatasetVersion.objects.exists()
    assert not NativePublishedSnapshot.objects.exists()


def test_publication_insert_failure_rolls_back_dataset_version(native, monkeypatch):
    def broken(**kwargs):
        raise RuntimeError("fake publication failure")

    monkeypatch.setattr(NativePublishedSnapshot.objects, "create", broken)
    _, result = collect(native)
    assert result["status"] == "failed"
    assert not DatasetVersion.objects.exists()
    assert not NativePublishedSnapshot.objects.exists()




def test_two_daily_shards_are_fetched_concurrently(native, settings):
    from threading import Barrier

    settings.AGIONE_OPS_NATIVE_SHARD_CONCURRENCY = 2
    barrier = Barrier(2, timeout=3)
    native["mutation"] = barrier.wait
    _, result = collect(native)
    assert result["status"] == "succeeded"
    snapshot = NativePublishedSnapshot.objects.get(
        version_id=result["dataVersion"],
    )
    assert len(snapshot.data["rows"]) == 2


def test_three_daily_shards_are_fetched_concurrently(
    native, settings, monkeypatch,
):
    from threading import Barrier

    settings.AGIONE_OPS_NATIVE_SHARD_CONCURRENCY = 3
    native["end"] += timedelta(days=1)
    monkeypatch.setattr(
        "agione_ops.native_sync._seed_incremental", Mock(return_value=0),
    )
    barrier = Barrier(3, timeout=10)
    native["mutation"] = barrier.wait
    _, result = collect(native)
    assert result["status"] == "succeeded"
    snapshot = NativePublishedSnapshot.objects.get(
        version_id=result["dataVersion"],
    )
    assert len(snapshot.data["rows"]) == 2


def test_manual_worker_recovery_gets_a_fresh_bounded_attempt(native, settings):
    from agione_ops.sync import recover_expired_run

    settings.AGIONE_OPS_NATIVE_MAX_SECONDS = 120
    run = submit(native)
    now = timezone.now()
    SyncRun.objects.filter(pk=run.pk).update(
        created_at=now - timedelta(minutes=10), status="running",
        attempt=1, heartbeat_at=now - timedelta(minutes=6),
    )
    SourceConnection.objects.filter(pk=run.connection_id).update(
        lease_expires_at=now - timedelta(minutes=4),
    )
    assert recover_expired_run(run.connection_id, run.pk)
    result = execute_native_sync(run.pk, client_factory=native["factory"])
    assert result["status"] == "succeeded"
    run.refresh_from_db()
    assert run.attempt == 2
    assert NativePublishedSnapshot.objects.filter(version__run=run).exists()


@pytest.mark.django_db(transaction=True)
def test_old_worker_cannot_fail_shard_completed_by_replacement(native):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import close_old_connections

    from agione_ops.sync import recover_expired_run

    native["end"] = native["start"] + timedelta(days=1)
    run = submit(native)
    entered, release = Event(), Event()
    parent = native["factory"]

    class OldClient(parent):
        def get(self, path, params=None):
            if path.endswith("call-logs"):
                entered.set()
                assert release.wait(15)
                raise AgioneOpsError("SOURCE_TIMEOUT", status_code=504)
            return super().get(path, params)

    def old_worker():
        try:
            return execute_native_sync(run.pk, client_factory=OldClient)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(old_worker)
        try:
            assert entered.wait(15)
            SourceConnection.objects.filter(pk=run.connection_id).update(
                lease_expires_at=timezone.now() - timedelta(minutes=4),
            )
            assert recover_expired_run(run.connection_id, run.pk)
            result = execute_native_sync(
                run.pk, client_factory=native["factory"],
            )
            assert result["status"] == "succeeded"
        finally:
            release.set()
        assert future.result(timeout=15)["errorCode"] == "LEASE_LOST"

    shard = NativeSyncShard.objects.get(run=run)
    assert shard.status == "succeeded"
    assert shard.error_code == ""
    assert NativePublishedSnapshot.objects.filter(version__run=run).exists()


@pytest.mark.parametrize("interrupted", [False, True])
def test_deadline_allows_new_run_to_reuse_completed_shard(
    native,
    monkeypatch,
    settings,
    interrupted,
):
    from types import SimpleNamespace
    from agione_ops import native_sync

    settings.AGIONE_OPS_NATIVE_MAX_SECONDS = 120
    clock = [0]
    monkeypatch.setattr(native_sync, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    calls = [0]
    def expire_on_second_day():
        calls[0] += 1
        if calls[0] == 2:
            clock[0] = 121
    native["mutation"] = expire_on_second_day
    run = submit(native)
    SyncRun.objects.filter(pk=run.pk).update(attempt=2)
    run, result = collect(native, run)
    assert result["status"] == "failed"
    run.refresh_from_db()
    assert run.error_code == "NATIVE_SYNC_DEADLINE"
    assert run.native_shards.filter(status="succeeded").count() == 1
    if interrupted:
        SyncRun.objects.filter(pk=run.pk).update(
            status="interrupted", error_code="LEASE_EXPIRED",
        )
    clock[0] = 0
    native["mutation"] = None
    before = len(native["calls"])
    retry_run = submit(native)
    if interrupted:
        SyncRun.objects.filter(pk=retry_run.pk).update(attempt=1)
    _, result = collect(native, retry_run)
    assert result["status"] == "succeeded"
    logs = [p for path, p in native["calls"][before:]
            if path.endswith("call-logs")]
    assert len(logs) == 1
    assert len(NativePublishedSnapshot.objects.get(
        version_id=result["dataVersion"],
    ).data["rows"]) == 2

def test_incremental_rejects_directory_without_loading_snapshot_rows(
    native, monkeypatch,
):
    from types import SimpleNamespace

    from agione_ops.native_sync import _seed_incremental

    for _ in range(3):
        assert collect(native)[1]["status"] == "succeeded"
    run = submit(native)
    NativeSyncShard.objects.create(
        run=run, window_start=native["start"],
        window_end=native["start"] + timedelta(days=1),
    )
    original = NativePublishedSnapshot.refresh_from_db

    def reject_payload(instance, *args, **kwargs):
        if "data" in (kwargs.get("fields") or []):
            pytest.fail("Directory rejection must not load snapshot rows")
        return original(instance, *args, **kwargs)

    monkeypatch.setattr(
        NativePublishedSnapshot, "refresh_from_db", reject_payload,
    )
    checkpoint = Mock()
    _seed_incremental(
        run, SimpleNamespace(directory={"100": {}, "200": {}, "999": {}}),
        checkpoint,
    )
    assert checkpoint.called
    assert run.native_staging.count() == 0


def test_queue_wait_does_not_consume_native_execution_budget(native, settings):
    settings.AGIONE_OPS_NATIVE_MAX_SECONDS = 120
    run = submit(native)
    SyncRun.objects.filter(pk=run.pk).update(
        created_at=timezone.now() - timedelta(minutes=10),
    )
    result = execute_native_sync(run.pk, client_factory=native["factory"])
    assert result["status"] == "succeeded"


def test_progressing_deadline_resumes_same_run_without_refetching(native,
                                                                monkeypatch,
                                                                settings):
    from types import SimpleNamespace

    from agione_ops import native_sync

    settings.AGIONE_OPS_NATIVE_MAX_SECONDS = 120
    clock = [0]
    monkeypatch.setattr(
        native_sync, "time", SimpleNamespace(monotonic=lambda: clock[0]),
    )
    calls = [0]

    def expire_second_shard():
        calls[0] += 1
        if calls[0] == 2:
            clock[0] = 121

    native["mutation"] = expire_second_shard
    run, result = collect(native)
    assert result["status"] == "retrying"
    assert not NativePublishedSnapshot.objects.filter(version__run=run).exists()
    run.refresh_from_db()
    assert run.attempt == 1
    assert run.native_shards.filter(status="succeeded").count() == 1
    SourceConnection.objects.filter(pk=run.connection_id).update(
        lease_expires_at=timezone.now(),
    )
    clock[0] = 0
    native["mutation"] = None
    before = len(native["calls"])
    result = execute_native_sync(run.pk, client_factory=native["factory"])
    assert result["status"] == "succeeded"
    logs = [params for path, params in native["calls"][before:]
            if path.endswith("call-logs")]
    assert len(logs) == 1
    run.refresh_from_db()
    assert run.attempt == 2


def test_deadline_without_progress_is_terminal(native, monkeypatch, settings):
    from types import SimpleNamespace

    from agione_ops import native_sync

    settings.AGIONE_OPS_NATIVE_MAX_SECONDS = 120
    clock = [0]
    monkeypatch.setattr(
        native_sync, "time", SimpleNamespace(monotonic=lambda: clock[0]),
    )
    native["mutation"] = lambda: clock.__setitem__(0, 121)
    run, result = collect(native)
    assert result == {"status": "failed", "errorCode": "NATIVE_SYNC_DEADLINE"}
    assert run.native_shards.filter(status="succeeded").count() == 0


def test_overlap_incremental_keeps_old_revision_and_deduplicates(native):
    _, first = collect(native)
    old = NativePublishedSnapshot.objects.get(version_id=first["dataVersion"])
    native["rows"][1]["promptTokens"] = 22
    before = len(native["calls"])
    _, second = collect(native)
    assert second["status"] == "succeeded"
    newest = NativePublishedSnapshot.objects.get(
        version_id=second["dataVersion"],
    )
    assert [row["input_tokens"] for row in old.data["rows"]] == [10, 10]
    assert [row["input_tokens"] for row in newest.data["rows"]] == [10, 22]
    logs = [p for path, p in native["calls"][before:]
            if path.endswith("call-logs")]
    assert len(logs) == 1
    assert len({row["record_id"] for row in newest.data["rows"]}) == 2


def test_incremental_refetch_starts_at_exact_overlap_cutoff(native, settings):
    settings.AGIONE_OPS_NATIVE_OVERLAP_SECONDS = 3600
    native["end"] += timedelta(hours=6)
    _, first = collect(native)
    assert first["status"] == "succeeded"

    before = len(native["calls"])
    _, second = collect(native)

    assert second["status"] == "succeeded"
    logs = [
        params for path, params in native["calls"][before:]
        if path.endswith("call-logs")
    ]
    assert len(logs) == 1
    assert logs[0]["startTime"] == (
        native["end"] - timedelta(hours=1)
    ).strftime("%Y-%m-%d %H:%M:%S")


def test_scheduled_incremental_keeps_daily_reconciliation(native, settings):
    settings.AGIONE_OPS_NATIVE_OVERLAP_SECONDS = 3600
    native["end"] += timedelta(hours=6)
    _, first = collect(native)
    assert first["status"] == "succeeded"

    before = len(native["calls"])
    run = submit(native, "agione-scheduled-2026-10-30-7")
    _, second = collect(native, run)

    assert second["status"] == "succeeded"
    logs = [
        params for path, params in native["calls"][before:]
        if path.endswith("call-logs")
    ]
    assert min(params["startTime"] for params in logs) == (
        native["end"] - timedelta(days=1)
    ).strftime("%Y-%m-%d %H:%M:%S")



def test_incremental_reuses_multiple_complete_snapshots(native):
    start = native["start"]
    for day in (2, 3):
        row = deepcopy(native["rows"][0])
        row["id"] = str(1000 + day)
        at = start + timedelta(days=day, hours=1)
        row["createTime"] = int(at.timestamp() * 1000)
        native["rows"].append(row)
    _, first = collect(native)
    assert first["status"] == "succeeded"
    native["start"] = start + timedelta(days=2)
    native["end"] = start + timedelta(days=4)
    _, second = collect(native)
    assert second["status"] == "succeeded"
    native["start"] = start
    before = len(native["calls"])
    _, combined = collect(native)
    assert combined["status"] == "succeeded"
    snapshot = NativePublishedSnapshot.objects.get(
        version_id=combined["dataVersion"],
    )
    assert len(snapshot.data["rows"]) == 4
    logs = [p for path, p in native["calls"][before:]
            if path.endswith("call-logs")]
    assert len(logs) == 1

def test_http_compatibility_query_never_constructs_a_native_client(native):
    factory = Mock(side_effect=AssertionError("source IO forbidden"))
    result = query_live_operation(
        native["connection"], native["user"], {"operation": "dashboard"},
        client_factory=factory,
    )
    assert result["state"] == "not_collected"
    assert result["dataVersion"] is None
    assert result["provenance"]["mode"] == "snapshot"
    assert result["provenance"]["kind"] == "native_snapshot"
    assert result["capabilities"]["directUpstream"] is False
    factory.assert_not_called()


@pytest.mark.parametrize("operation", [
    "dashboard", "trend", "analysis", "customers", "profile", "schema",
    "requests", "evidence", "finance",
])
def test_local_published_operation_dtos(native, operation):
    _, publication = collect(native)
    before = len(native["calls"])
    payload = {
        "profile": {"customerId": "200"},
        "evidence": {"evidenceId": "1000"},
    }.get(operation, {})
    result = query_native_snapshot(native["connection"], native["user"], {
        "operation": operation, "payload": payload,
        "data_version": publication["dataVersion"],
    })
    assert result["state"] == "ready"
    assert result["dataVersion"] == publication["dataVersion"]
    assert result["data"] is not None
    assert len(native["calls"]) == before
    if operation == "finance":
        assert result["data"]["reason"] == "OPERATOR_VIEW_REQUIRED"
    if operation == "profile":
        assert result["data"]["value"]["finance"]["reason"] == (
            "NATIVE_FINANCE_NOT_COLLECTED"
        )


def test_cache_hit_validator_reloads_user_grant_and_small_fields(native):
    _, publication = collect(native)
    query = {"operation": "dashboard", "data_version": publication["dataVersion"]}
    signature = validate_native_snapshot(
        native["connection"], native["user"], query,
    )
    assert signature["state"] == "ready"
    assert signature["contentDigest"]
    native["grant"].can_view = False
    native["grant"].save()
    with pytest.raises(Exception):
        validate_native_snapshot(
            native["connection"], native["user"], query, signature,
        )


def test_historical_epoch_is_not_readable_and_missing_version_is_404(native):
    _, publication = collect(native)
    SourceConnection.objects.filter(pk=native["connection"].pk).update(
        credential_version=2,
    )
    with pytest.raises(AgioneOpsError, match="SNAPSHOT_EPOCH_CHANGED"):
        query_native_snapshot(native["connection"], native["user"], {
            "operation": "dashboard", "data_version": publication["dataVersion"],
        })
    result = query_native_snapshot(
        native["connection"], native["user"], {"operation": "dashboard"},
    )
    assert result["state"] == "not_collected"
    with pytest.raises(AgioneOpsError) as error:
        query_native_snapshot(native["connection"], native["user"], {
            "operation": "dashboard", "data_version": str(uuid.uuid4()),
        })
    assert error.value.status_code == 404


def test_integrity_failure_is_stable_and_never_returns_snapshot(native, monkeypatch):
    collect(native)
    from agione_ops import native_snapshot_queries

    def corrupted(*args):
        raise ValidationError("fake corrupt normalized content")

    monkeypatch.setattr(native_snapshot_queries, "validate_snapshot_data", corrupted)
    with pytest.raises(AgioneOpsError, match="SNAPSHOT_CONTENT_INVALID"):
        query_native_snapshot(
            native["connection"], native["user"], {"operation": "dashboard"},
        )


def test_independent_finance_publishes_without_blocking_and_fences_access(
    native, settings, monkeypatch,
):
    from agione_ops.native_finance import unavailable_finance
    from agione_ops.native_finance_refresh import execute_finance, finance_for
    from agione_ops.native_sync_models import NativeFinanceProjection
    from agione_ops.snapshot_queries import query_operation

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    grant = ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    operator.refresh_from_db()
    finance = unavailable_finance("TEST_FINANCE")
    finance["mode"] = "snapshot"
    finance["fetchedAt"] = timezone.now().isoformat()
    source_read = Mock(return_value=finance)
    monkeypatch.setattr(
        "agione_ops.native_queries.collect_native_finance", source_read,
    )
    run, result = collect(native)
    assert result["status"] == "succeeded"
    source_read.assert_not_called()
    row = NativeFinanceProjection.objects.get(run=run)
    assert row.status == "queued"
    connection = SourceConnection.objects.get(pk=native["connection"].pk)
    query = {"operation": "finance", "data_version": result["dataVersion"],
             "payload": {}}
    before = query_operation(connection, native["user"], query)
    assert before["data"]["refreshState"] == "queued"
    execute_finance(row.pk, str(run.pk))
    row.refresh_from_db()
    assert row.status == "ready"
    after = query_operation(connection, native["user"], query)
    assert after["data"]["refreshState"] == "ready"
    assert after["data"]["reason"] == "TEST_FINANCE"
    source_read.assert_called_once()
    from agione_ops.native_account_scope import FINANCE_SCOPE_VERSION
    from agione_ops.native_sync import digest

    row.data = {**finance, "available": True, "coverageBasis": "old"}
    row.content_digest = digest(row.data)
    row.save()
    stale, _ = finance_for(connection, native["user"])
    assert not stale["available"]
    row.data["coverageBasis"] = FINANCE_SCOPE_VERSION
    row.content_digest = digest(row.data)
    row.save()
    current, _ = finance_for(connection, native["user"])
    assert current["available"]
    from agione_ops.models import TenantClassificationChange

    TenantClassificationChange.objects.create(
        operator=operator, tenant_id="200", classification="automatic",
        actor=native["user"],
    )
    stale, _ = finance_for(connection, native["user"])
    assert not stale["available"]
    assert stale["reason"] == "CLASSIFICATION_CHANGED"
    other = get_user_model().objects.create_user(username=str(uuid.uuid4()))
    other.user_permissions.add(*Permission.objects.filter(
        content_type__app_label="agione_ops", codename="view_business",
    ))
    ConnectionGrant.objects.create(
        connection=operator, user=other, can_view=True,
    )
    separate, version = finance_for(connection, other)
    assert version is None
    assert separate["reason"] == "NATIVE_FINANCE_NOT_COLLECTED"
    grant.can_view = False
    grant.save()
    denied, version = finance_for(connection, native["user"])
    assert version is None
    assert denied["reason"] == "NATIVE_FINANCE_NOT_COLLECTED"


def test_independent_finance_failure_keeps_last_result(native, settings, monkeypatch):
    from agione_ops.native_finance import unavailable_finance
    from agione_ops.native_finance_refresh import execute_finance
    from agione_ops.native_sync_models import NativeFinanceProjection

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, result = collect(native)
    assert result["status"] == "succeeded"
    row = NativeFinanceProjection.objects.get(run=run)
    old = unavailable_finance("LAST_GOOD")
    row.data = old
    row.save(update_fields=["data", "updated_at"])
    monkeypatch.setattr(
        "agione_ops.native_queries.collect_native_finance",
        Mock(side_effect=AgioneOpsError("SOURCE_TIMEOUT", status_code=504)),
    )
    execute_finance(row.pk, str(run.pk))
    row.refresh_from_db()
    assert row.status == "failed"
    assert row.data == old
    assert row.error_code == "SOURCE_TIMEOUT"


@pytest.fixture
def monthly_finance(native, settings, monkeypatch):
    import httpx

    from agione_ops.native_client import NativeClient
    from agione_ops.native_finance_refresh import execute_finance, schedule_finance
    from agione_ops.native_sync_models import NativeFinanceProjection, NativeFinanceRun

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    settings.AGIONE_OPS_FINANCE_CONCURRENCY = 1
    settings.AGIONE_OPS_QUERY_CACHE_ENABLED = False
    operator = SourceConnection(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    operator.set_credentials({"access_key": "PRIVATE-AK", "secret_key": "PRIVATE-SK"})
    operator.save()
    operator_grant = ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, result = collect(native)
    assert result["status"] == "succeeded"
    row = NativeFinanceProjection.objects.get(run=run)
    months = timezone.now().astimezone(ZONE).date().replace(day=1)
    selected_days = [(native["start"] + timedelta(days=i)).date()
                     for i in range(2)]
    state = {
        "customers": ["200", "201"], "failure": {}, "reads": [],
        "run": run, "version": result["dataVersion"], "grant": operator_grant,
    }

    def handler(request):
        path = request.url.path
        if path.endswith("/admin/user/info"):
            data = {"sysUser": {"tenantId": "101"}, "roles": ["ROLE_OPERATOR"]}
        elif path.endswith("op-customers"):
            data = {"total": len(state["customers"]), "data": [
                {"tenantId": tenant, "customerName": "Customer"}
                for tenant in state["customers"]
            ]}
        elif path.endswith("op-customer-overviews"):
            data = {"total": 0, "data": []}
        elif path.endswith("/accounts"):
            tenant = path.split("/")[-2]
            data = [{"id": "7" + tenant, "tenantId": tenant,
                     "accountPurpose": "USER_AVAILABLE", "currency": "Credit",
                     "balance": "12.50"}]
        elif path.endswith("/overview"):
            tenant = path.split("/")[-2]
            current = request.url.params.get("range") == "thisMonth"
            period = (months if current else months - timedelta(days=1)
                      ).strftime("%Y-%m")
            if current:
                state["reads"].append(tenant)
                if status := state["failure"].get(tenant):
                    return httpx.Response(status, text="PRIVATE-BODY", headers={
                        "x-request-id": "fe11d121-21fe-41c1-879a-870e0ec24ed1",
                    })
            data = {"tenantId": tenant, "currentCycle": period,
                    "cycleConsumedCredit": "2.50", "cycleTopUpCredit": "1",
                    "trend": [{"date": day.isoformat(), "consumedCredit": "2.50",
                               "topUpCredit": "1"} for day in selected_days
                              if day.isoformat().startswith(period)]}
        else:
            assert path.endswith("/recharge/pageQuery")
            data = {"total": 0, "data": []}
        return httpx.Response(200, json={"status": 200, "result": data})

    monkeypatch.setattr("agione_ops.native_queries.NativeClient", lambda source:
                        NativeClient(source, transport=httpx.MockTransport(handler)))
    monkeypatch.setattr("agione_ops.native_queries.time.sleep", lambda _: None)

    def refresh():
        schedule_finance(run.pk)
        history = NativeFinanceRun.objects.filter(run=run).latest("id")
        execute_finance(row.pk, str(run.pk), checkpoint_scope=history.generation)
        history.refresh_from_db()
        return history

    def query(operation="finance", **extra):
        return query_native_snapshot(native["connection"], native["user"], {
            "operation": operation, "data_version": result["dataVersion"],
            **extra,
        })["data"]

    return {**state, "refresh": refresh, "query": query}


def test_all_finance_500_without_history_keeps_calls_live(monthly_finance):
    from rest_framework.test import APIClient

    case = monthly_finance
    case["failure"].update({"200": 500, "201": 500})

    run = case["refresh"]()
    dashboard = case["query"]("dashboard")

    assert dashboard["summary"]["requestCount"] == 2
    assert dashboard["finance"]["available"] is False
    assert dashboard["finance"]["refreshState"] == "failed"
    assert dashboard["finance"]["lastSuccessAt"] is None
    assert run.error_code == "SOURCE_HTTP_5XX"
    assert run.diagnostic["stage"] == "finance_current"
    assert run.diagnostic["http_status"] == 500
    assert run.diagnostic["succeeded_customers"] == 0
    assert run.diagnostic["failed_customers"] == 2
    assert run.diagnostic["trace_id"] == "fe11d121-21fe-41c1-879a-870e0ec24ed1"
    assert "PRIVATE" not in json.dumps(run.diagnostic)
    client = APIClient()
    client.force_authenticate(case["run"].initiated_by)
    response = client.get(
        f'/api/v1/agione-ops/connections/{run.connection_id}/notification-rules/'
    )
    assert response.status_code == 200
    data = response.data["data"]
    history = next(x for x in data["recentRuns"] if x["trigger"] == "finance")
    assert history["diagnostic"]["httpStatus"] == 500
    assert data["refreshStatus"]["finance"]["lastSuccessAt"] is None


def test_partial_finance_does_not_overwrite_complete_history(monthly_finance):
    case = monthly_finance
    assert case["refresh"]().status == "succeeded"
    timestamp = case["query"]()["lastSuccessAt"]
    assert timestamp
    case["failure"]["201"] = 500

    run = case["refresh"]()
    partial = case["query"]()
    assert run.status == "partial"
    assert partial["refreshState"] == "partial"
    assert partial["lastSuccessAt"] == timestamp
    assert partial["processedCustomers"] == 1
    assert set(partial["customerFinance"]) == {"200"}
    assert partial["periodSummaries"][0]["consumed"] is None
    assert partial["balances"] == []

    case["failure"]["200"] = 500
    assert case["refresh"]().status == "failed"
    stale = case["query"]()
    assert stale["dataStale"] is True
    assert stale["lastSuccessAt"] == timestamp
    assert stale["fetchedAt"] == timestamp
    assert stale["periodSummaries"][0]["consumed"] == "10.00"


@pytest.mark.parametrize("invalidated_by", ["source_401", "source_403", "grant", "directory"])
def test_finance_failure_does_not_serve_unverified_history(
    monthly_finance, invalidated_by,
):
    case = monthly_finance
    assert case["refresh"]().status == "succeeded"
    assert case["query"]()["available"]
    case["failure"].update({"200": 500, "201": 500})
    if invalidated_by == "grant":
        case["grant"].can_view = False
        case["grant"].save()
    elif invalidated_by == "directory":
        case["customers"].remove("201")
        case["refresh"]()
    else:
        case["failure"]["200"] = int(invalidated_by[-3:])
        case["refresh"]()
    data = case["query"]()
    assert not data["available"]
    assert not data.get("customerFinance")
    assert not data.get("lastSuccessAt")


def test_transient_finance_failure_is_terminal_without_a_batch_retry(native, settings, monkeypatch):
    from agione_ops.native_finance import unavailable_finance
    from agione_ops.native_finance_refresh import execute_finance
    from agione_ops.native_sync import digest
    from agione_ops.native_sync_models import NativeFinanceProjection

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, _ = collect(native)
    row = NativeFinanceProjection.objects.get(run=run)
    old = {**unavailable_finance("LAST_GOOD"), "mode": "snapshot"}
    row.data, row.content_digest = old, digest(old)
    row.save(update_fields=["data", "content_digest", "updated_at"])
    monkeypatch.setattr(
        "agione_ops.native_queries.collect_native_finance",
        Mock(side_effect=AgioneOpsError("SOURCE_TIMEOUT", status_code=504)),
    )
    result = execute_finance(row.pk, str(run.pk))
    row.refresh_from_db()
    assert result is None
    assert row.status == "failed"
    assert row.error_code == "SOURCE_TIMEOUT"
    assert row.data == old


def test_finance_task_never_replays_the_batch_after_a_source_failure(
    native, settings, monkeypatch,
):
    from agione_ops.native_sync_models import NativeFinanceProjection, NativeFinanceRun
    from agione_ops.tasks import refresh_native_finance

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, _ = collect(native)
    row = NativeFinanceProjection.objects.get(run=run)
    generation = NativeFinanceRun.objects.get(run=run).generation
    reader = Mock(side_effect=AgioneOpsError("SOURCE_TIMEOUT", status_code=504))
    monkeypatch.setattr("agione_ops.native_queries.collect_native_finance", reader)
    refresh_native_finance.run(row.pk, str(run.pk), generation)
    row.refresh_from_db()
    assert reader.call_count == 1
    assert row.status == "failed"
    assert row.error_code == "SOURCE_TIMEOUT"
    history = NativeFinanceRun.objects.get(generation=generation)
    assert history.status == "failed"
    assert history.attempt == 1
    assert history.started_at is not None
    assert history.finished_at is not None


def test_expired_finance_is_marked_failed(native, settings):
    from django.utils import timezone

    from agione_ops.native_finance_refresh import recover_expired_finance
    from agione_ops.native_sync_models import NativeFinanceProjection, NativeFinanceRun

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(connection=operator, user=native["user"], can_view=True)
    run, _ = collect(native)
    row = NativeFinanceProjection.objects.get(run=run)
    NativeFinanceProjection.objects.filter(pk=row.pk).update(
        status="running", updated_at=timezone.now() - timedelta(minutes=25),
    )
    recover_expired_finance()
    row.refresh_from_db()
    history = NativeFinanceRun.objects.get(run=run)
    assert row.status == "failed"
    assert history.status == "failed"
    assert history.error_code == "FINANCE_REFRESH_TIMEOUT"
    assert history.finished_at is not None


def test_old_finance_failure_cannot_overwrite_new_generation(
    native, settings, monkeypatch,
):
    from agione_ops.native_finance_refresh import execute_finance
    from agione_ops.native_sync_models import NativeFinanceProjection, NativeFinanceRun

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(connection=operator, user=native["user"], can_view=True)
    run, _ = collect(native)
    row = NativeFinanceProjection.objects.get(run=run)
    old = NativeFinanceRun.objects.get(run=run)

    def replace_and_fail(*args, **kwargs):
        NativeFinanceRun.objects.filter(pk=old.pk).update(status="interrupted")
        NativeFinanceRun.objects.create(
            connection=row.connection, user=row.user, run=run,
            generation=uuid.uuid4().hex, status="running",
        )
        NativeFinanceProjection.objects.filter(pk=row.pk).update(
            status="running", error_code="NEW_RUN",
        )
        raise AgioneOpsError("SOURCE_TIMEOUT", status_code=504)

    monkeypatch.setattr("agione_ops.native_queries.collect_native_finance", replace_and_fail)
    execute_finance(row.pk, str(run.pk), checkpoint_scope=old.generation)
    row.refresh_from_db()
    assert row.status == "running"
    assert row.error_code == "NEW_RUN"


def test_fast_balance_is_visible_then_previous_finance_is_restored_on_failure(
    native, settings, monkeypatch,
):
    from agione_ops.native_account_scope import FINANCE_SCOPE_VERSION
    from agione_ops.native_finance import unavailable_finance
    from agione_ops.native_finance_refresh import execute_finance, finance_for
    from agione_ops.native_queries import batch_balance
    from agione_ops.native_sync import digest
    from agione_ops.native_sync_models import NativeFinanceProjection
    from agione_ops.tenant_directory import classification_version

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, _ = collect(native)
    row = NativeFinanceProjection.objects.get(run=run)
    old = {**unavailable_finance("LAST_GOOD"), "mode": "snapshot"}
    row.data, row.content_digest = old, digest(old)
    row.save(update_fields=["data", "content_digest", "updated_at"])
    now = timezone.now()
    fast = batch_balance([{
        "tenantId": "200", "snapshotSyncTime": int(now.timestamp() * 1000),
        "balances": [{"currency": "Credit", "balance": "12"}],
    }], {"200"}, now)
    fast.update({"classificationVersion": classification_version(
        native["connection"], native["user"]), "mode": "snapshot",
        "coverageBasis": FINANCE_SCOPE_VERSION,
        "scopeLabel": "余额为上游快照，账期明细仍在采集"})

    def fail_after_balance(*args, **kwargs):
        kwargs["on_balance"](fast)
        visible, _ = finance_for(native["connection"], native["user"])
        assert visible["balanceCustomers"] == 1
        assert visible["refreshState"] == "running"
        raise AgioneOpsError("SOURCE_TIMEOUT", status_code=504)

    monkeypatch.setattr(
        "agione_ops.native_queries.collect_native_finance", fail_after_balance,
    )
    execute_finance(row.pk, str(run.pk))
    row.refresh_from_db()
    assert row.status == "failed"
    assert row.data == old
    assert row.content_digest == digest(old)


def test_finance_rejects_a_classification_change_during_collection(
    native, settings, monkeypatch,
):
    from agione_ops.models import TenantClassificationChange
    from agione_ops.native_finance import unavailable_finance
    from agione_ops.native_finance_refresh import execute_finance
    from agione_ops.native_sync_models import NativeFinanceProjection
    from agione_ops.tenant_directory import classification_version

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, _ = collect(native)
    row = NativeFinanceProjection.objects.get(run=run)
    old_version = classification_version(native["connection"], native["user"])

    def collect_during_change(*args):
        TenantClassificationChange.objects.create(
            operator=operator, tenant_id="200", classification="automatic",
            actor=native["user"],
        )
        return {**unavailable_finance("OLD"), "mode": "snapshot",
                "classificationVersion": old_version}

    monkeypatch.setattr(
        "agione_ops.native_queries.collect_native_finance", collect_during_change,
    )
    execute_finance(row.pk, str(run.pk))
    row.refresh_from_db()
    assert row.status == "failed"
    assert row.data is None


def test_matching_new_snapshot_finance_does_not_require_projection(
    native, settings, monkeypatch,
):
    from agione_ops.models import TenantClassificationChange
    from agione_ops.native_finance import unavailable_finance
    from agione_ops.tenant_directory import classification_version

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = True
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    TenantClassificationChange.objects.create(
        operator=operator, tenant_id="200", classification="automatic",
        actor=native["user"],
    )
    finance = {**unavailable_finance("CURRENT"), "mode": "snapshot",
               "classificationVersion": classification_version(
                   native["connection"], native["user"],
               )}
    monkeypatch.setattr(
        "agione_ops.native_queries.collect_native_finance",
        Mock(return_value=finance),
    )
    _, result = collect(native)
    data = query_native_snapshot(native["connection"], native["user"], {
        "data_version": result["dataVersion"], "operation": "finance",
        "payload": {},
    })["data"]
    assert data["reason"] == "CURRENT"


def test_independent_finance_deduplicates_and_rejects_stale_task(
    native, settings, monkeypatch,
):
    from agione_ops.native_finance_refresh import execute_finance, schedule_finance
    from agione_ops.native_sync_models import NativeFinanceProjection

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, result = collect(native)
    assert result["status"] == "succeeded"
    row = NativeFinanceProjection.objects.get(run=run)
    schedule_finance(run.pk)
    assert NativeFinanceProjection.objects.count() == 1
    source_read = Mock()
    monkeypatch.setattr(
        "agione_ops.native_queries.collect_native_finance", source_read,
    )
    execute_finance(row.pk, str(uuid.uuid4()))
    row.refresh_from_db()
    assert row.status == "queued"
    source_read.assert_not_called()


def test_finance_refresh_endpoint_uses_authorized_projection(native, settings):
    from rest_framework.test import APIClient

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    collect(native)
    client = APIClient()
    client.force_authenticate(native["user"])
    response = client.post(
        f'/api/v1/agione-ops/connections/{native["connection"].pk}/finance/refresh/',
        {}, format="json",
    )
    assert response.status_code == 202
    assert response.data["data"]["state"] == "queued"


def test_finance_dispatch_waits_for_publication_commit(
    native, settings, monkeypatch, django_capture_on_commit_callbacks,
):
    from agione_ops.tasks import refresh_native_finance

    settings.AGIONE_OPS_FINANCE_REFRESH_ON_SYNC = False
    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run = submit(native)
    dispatch = Mock()
    monkeypatch.setattr(refresh_native_finance, "delay", dispatch)
    with django_capture_on_commit_callbacks(execute=True):
        _, result = collect(native, run)
        assert result["status"] == "succeeded"
        dispatch.assert_not_called()
    dispatch.assert_called_once()
    assert dispatch.call_args.args[1] == str(run.pk)


def test_month_end_shard_clips_query_and_checks_precision():
    from types import SimpleNamespace
    from agione_ops.native_sync import _read_shard

    shard = SimpleNamespace(
        window_start=datetime(2026, 7, 31, tzinfo=ZONE),
        window_end=datetime(2026, 8, 1, tzinfo=ZONE),
    )
    client = Mock()
    client.get.return_value = {"records": [], "total": 0}
    assert _read_shard(client, shard, 1, lambda _: None) == ([], 1)
    assert client.get.call_args.args[1]["endTime"] == "2026-07-31 23:59:59"
    client.get.return_value = {
        "records": [{"id": "1", "createTime": 1234567890123}], "total": 1,
    }
    with pytest.raises(AgioneOpsError) as exc:
        _read_shard(client, shard, 1, lambda _: None)
    assert exc.value.code == "SOURCE_TIME_PRECISION_CHANGED"


def test_initial_sync_after_credentials_change_ignores_old_snapshot(native):
    from agione_ops.tasks import start_initial_native_sync

    run, result = collect(native)
    assert result["status"] == "succeeded"
    connection = native["connection"]
    connection.refresh_from_db()
    start_initial_native_sync(connection, native["user"])
    assert SyncRun.objects.filter(connection=connection).count() == 1
    connection.set_credentials({"access_key": "new", "secret_key": "new"})
    connection.save()
    connection.refresh_from_db()
    start_initial_native_sync(connection, native["user"])
    current = SyncRun.objects.exclude(pk=run.pk).get(connection=connection)
    assert current.status == "queued"
    assert current.credential_version == connection.credential_version
    start_initial_native_sync(connection, native["user"])
    assert SyncRun.objects.filter(connection=connection).count() == 2


def test_recent_prefetch_uses_authorized_grant(native, monkeypatch):
    from agione_ops import tasks

    SourceConnection.objects.filter(pk=native['connection'].pk).update(
        verified_at=timezone.now(), verified_tenant_id='100',
    )
    dispatch = Mock()
    monkeypatch.setattr(tasks, 'submit_recent_sync', dispatch)
    tasks.prefetch_recent_native_data()
    assert dispatch.call_count == 1
    assert dispatch.call_args.args[0].pk == native['connection'].pk
    assert dispatch.call_args.args[1].pk == native['user'].pk
    native['grant'].can_sync = False
    native['grant'].save()
    tasks.prefetch_recent_native_data()
    assert dispatch.call_count == 1


def test_partial_window_reports_missing_shanghai_dates(native):
    from agione_ops.queries import query_dashboard

    start = native['start']
    collect(native)
    frame = query_dashboard(
        native['connection'], native['user'],
        window_start=start - timedelta(days=1), window_end=native['end'],
    )
    assert frame['coverage']['partial'] is True
    assert frame['coverage']['missingDays'] == [
        (start - timedelta(days=1)).date().isoformat(),
    ]
    assert frame['snapshotResponse']['data']['comparison']['state'] != 'READY'


def test_cleanup_removes_only_old_successful_staging(native):
    from agione_ops.tasks import cleanup_native_staging

    run, result = collect(native)
    assert result['status'] == 'succeeded'
    snapshot = NativePublishedSnapshot.objects.get(version_id=result['dataVersion'])
    SyncRun.objects.filter(pk=run.pk).update(
        finished_at=timezone.now() - timedelta(days=31),
    )
    assert cleanup_native_staging() == 2
    assert not NativeStagedRecord.objects.filter(run=run).exists()
    snapshot.refresh_from_db()
    assert len(snapshot.data['rows']) == 2


def test_dashboard_compares_previous_split_snapshots(native):
    from agione_ops.snapshot_queries import query_operation

    start = native['start']
    _, current = collect(native)
    for offset in (-2, -1):
        row = deepcopy(native['rows'][0])
        row['id'] = str(2000 - offset)
        row['createTime'] = int((start + timedelta(days=offset, hours=1)).timestamp() * 1000)
        native['rows'].append(row)
        native['start'] = start + timedelta(days=offset)
        native['end'] = native['start'] + timedelta(days=1)
        _, prior = collect(native)
        assert prior['status'] == 'succeeded'
    result = query_operation(native['connection'], native['user'], {
        'operation': 'dashboard', 'data_version': current['dataVersion'],
        'payload': {},
    })
    assert result['data']['comparison']['state'] == 'READY'
    assert result['data']['comparison']['summary']['requestCount'] == 2


def test_retention_preserves_active_and_latest_snapshots(native):
    from django.db import models
    from agione_ops.models import DatasetVersion
    from agione_ops.native_sync_models import NativeSnapshotLease
    from agione_ops.snapshot_cleanup import _sweep
    from agione_ops.snapshot_queries import query_operation

    _, first = collect(native)
    _, second = collect(native)
    old = first['dataVersion']
    models.QuerySet(model=DatasetVersion).filter(pk=old).update(
        published_at=timezone.now() - timedelta(days=91),
    )
    query = {'operation': 'dashboard', 'data_version': old, 'payload': {}}
    query_operation(native['connection'], native['user'], query)
    assert NativeSnapshotLease.objects.filter(version_id=old).exists()
    assert _sweep(monotonic() + 45)[0] == 0
    NativeSnapshotLease.objects.filter(version_id=old).update(
        expires_at=timezone.now() - timedelta(seconds=1),
    )
    assert _sweep(monotonic() + 45)[0] == 1
    assert DatasetVersion.objects.filter(pk=old).exists()
    assert NativePublishedSnapshot.objects.filter(version_id=second['dataVersion']).exists()
    with pytest.raises(AgioneOpsError, match='DATA_VERSION_EXPIRED'):
        query_operation(native['connection'], native['user'], query)


def test_comparison_cache_refreshes_after_prior_snapshot_expires(native):
    from django.db import models
    from agione_ops.models import DatasetVersion
    from agione_ops.native_sync_models import NativeSnapshotLease
    from agione_ops.snapshot_cleanup import _sweep
    from agione_ops.snapshot_queries import query_operation

    start = native['start']
    _, current = collect(native)
    native['start'] = start - timedelta(days=2)
    native['end'] = start
    _, prior = collect(native)
    models.QuerySet(model=DatasetVersion).filter(pk=prior['dataVersion']).update(
        published_at=timezone.now() - timedelta(days=91),
    )
    query = {'operation': 'dashboard', 'data_version': current['dataVersion'],
             'payload': {}}
    before = query_operation(native['connection'], native['user'], query)
    assert before['data']['comparison']['state'] == 'READY'
    NativeSnapshotLease.objects.filter(version_id=prior['dataVersion']).update(
        expires_at=timezone.now() - timedelta(seconds=1),
    )
    assert _sweep(monotonic() + 45)[0] == 1
    after = query_operation(native['connection'], native['user'], query)
    assert after['data']['comparison']['state'] == 'UNAVAILABLE'


def test_account_scope_filters_all_call_analytics(native, monkeypatch):
    """Dashboard, analysis, requests and portrait use the same scope."""
    native["rows"][1]["userId"] = "401"
    _, publication = collect(native)
    monkeypatch.setattr(
        "agione_ops.native_account_refresh.scope_for",
        lambda connection, user: ({"200:400": "internal", "200:401": "unknown"}, "v1"),
    )
    base = {"data_version": publication["dataVersion"]}
    def query(operation, payload=None):
        return query_native_snapshot(native["connection"], native["user"], {
            **base, "operation": operation, "payload": payload or {},
        })["data"]

    assert query("dashboard")["summary"]["requestCount"] == 1
    assert query("analysis", {"groupBy": ["customerTenantId"]})["summary"]["requestCount"] == 1
    assert query("requests")["summary"]["requestCount"] == 1
    assert query("profile", {"customerId": "200"})["summary"]["requestCount"] == 1


def test_internal_tenant_excluded_from_analytics_and_directory(native, monkeypatch):
    _, publication = collect(native)
    excluded = frozenset({"200"})
    monkeypatch.setattr(
        "agione_ops.native_account_scope.INTERNAL_TENANT_IDS", excluded,
    )
    base = {"data_version": publication["dataVersion"], "payload": {}}

    def query(operation):
        return query_native_snapshot(native["connection"], native["user"], {
            **base, "operation": operation,
        })["data"]

    assert query("dashboard")["summary"]["requestCount"] == 0
    assert "200" not in {
        row["customerTenantId"] for row in query("customers")["items"]
    }
    assert query("requests")["summary"]["requestCount"] == 0

    monkeypatch.setattr(
        "agione_ops.tenant_directory.overrides_for",
        lambda connection, user: {"200": "external"},
    )
    assert query("dashboard")["summary"]["requestCount"] == 2
    assert "200" in {
        row["customerTenantId"] for row in query("customers")["items"]
    }


def test_admin_internal_tenant_excluded_from_snapshot(native, monkeypatch):
    _, publication = collect(native)
    monkeypatch.setattr(
        "agione_ops.native_account_refresh.scope_for",
        lambda connection, user: ({"tenant:200": "internal"}, "v2"),
    )
    base = {"data_version": publication["dataVersion"], "payload": {}}

    def query(operation):
        return query_native_snapshot(native["connection"], native["user"], {
            **base, "operation": operation,
        })["data"]

    assert query("dashboard")["summary"]["requestCount"] == 0
    assert "200" not in {
        row["customerTenantId"] for row in query("customers")["items"]
    }
    assert query("requests")["summary"]["requestCount"] == 0


def test_scope_refresh_collects_tenant_admin_classification(native, monkeypatch):
    from agione_ops.native_account_refresh import execute_account_scope, scope_for
    from agione_ops.native_sync_models import NativeAccountScope

    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    run, _ = collect(native)
    scope = NativeAccountScope.objects.get(run=run)
    source = Mock()
    source.pages.return_value = [
        {"tenantId": "200", "adminEmail": "admin@oneprocloud.com"},
        {"tenantId": "300", "adminEmail": "client@example.com"},
    ]
    source.get.return_value = {
        "tenantId": "200", "userId": "400", "email": "client@example.com",
    }
    monkeypatch.setattr("agione_ops.native_queries.LiveSource", Mock(return_value=source))
    execute_account_scope(scope.pk, str(run.pk))
    scope.refresh_from_db()
    assert scope.status == "ready"
    types, version = scope_for(native["connection"], native["user"])
    assert version
    assert types["tenant:200"] == "internal"
    assert types["200:400"] == "external"
    assert "tenant:300" not in types
    assert "@" not in str(types)


def test_account_scope_invalidates_cached_queries_and_honors_grants(native):
    """A classification refresh changes results without exposing stale grants."""
    from agione_ops.native_sync import digest
    from agione_ops.native_sync_models import NativeAccountScope
    from agione_ops.snapshot_queries import query_operation

    operator = SourceConnection.objects.create(
        name="Operator", platform="pro", principal_kind="operator",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="101", enabled=True, created_by=native["user"],
    )
    grant = ConnectionGrant.objects.create(
        connection=operator, user=native["user"], can_view=True,
    )
    native["rows"][1]["userId"] = "401"
    run, publication = collect(native)
    query = {"operation": "dashboard", "data_version": publication["dataVersion"]}
    assert query_operation(native["connection"], native["user"], query)["data"]["summary"]["requestCount"] == 2
    scope = NativeAccountScope.objects.get(run=run)
    scope.data = {"200:400": "internal", "200:401": "unknown"}
    scope.content_digest = digest(scope.data)
    scope.status = "ready"
    scope.save()
    assert query_operation(native["connection"], native["user"], query)["data"]["summary"]["requestCount"] == 1
    grant.can_view = False
    grant.save()
    assert query_operation(native["connection"], native["user"], query)["data"]["summary"]["requestCount"] == 2


def test_interrupted_chunk_write_keeps_last_published_version(native, monkeypatch):
    from agione_ops import snapshot_chunks
    from agione_ops.native_sync_models import NativeSnapshotChunk

    old_run, first = collect(native)
    assert first["status"] == "succeeded"
    monkeypatch.setattr(snapshot_chunks, "BATCH_SIZE", 1)
    original = NativeSnapshotChunk.objects.create

    def interrupt(**kwargs):
        if kwargs["position"] == 1:
            raise RuntimeError("test interruption")
        return original(**kwargs)

    monkeypatch.setattr(NativeSnapshotChunk.objects, "create", interrupt)
    run, _ = collect(native)
    assert not DatasetVersion.objects.filter(run=run).exists()
    assert not NativeSnapshotChunk.objects.exists()
    old = NativePublishedSnapshot.objects.get(version__run=old_run)
    assert len(old.data["rows"]) == 2


def test_chunk_window_and_corruption_detection(native, monkeypatch):
    from agione_ops import snapshot_chunks
    from agione_ops.native_sync_models import NativeSnapshotChunk

    monkeypatch.setattr(snapshot_chunks, "BATCH_SIZE", 1)
    run, result = collect(native)
    assert result["status"] == "succeeded"
    snapshot = NativePublishedSnapshot.objects.get(version__run=run)
    start = native["start"]
    end = start + timedelta(days=1)
    first = list(snapshot_chunks.snapshot_rows(snapshot, start, end))
    assert [row["record_id"] for row in first] == ["1000"]
    from django.db.models import QuerySet

    with pytest.raises(ValidationError, match="immutable"):
        NativeSnapshotChunk.objects.filter(version=snapshot.version).delete()
    QuerySet(model=NativeSnapshotChunk).filter(
        version=snapshot.version, position=1,
    ).delete()
    with pytest.raises(ValidationError, match="Incomplete"):
        list(snapshot_chunks.snapshot_rows(snapshot))
