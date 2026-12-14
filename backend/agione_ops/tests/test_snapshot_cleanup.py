"""Exercise bounded retention, read leases and cleanup delivery policy."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from time import monotonic
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core.cache.backends.locmem import LocMemCache
from django.db import connection, models, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from agione_ops import snapshot_cleanup
from agione_ops.models import DatasetVersion, SourceConnection, SyncRun
from agione_ops.native_sync_models import (
    NativePublishedSnapshot,
    NativeSnapshotChunk,
    NativeSnapshotLease,
)
from agione_ops.tasks import cleanup_native_snapshots, run_sync

pytestmark = pytest.mark.django_db


@pytest.fixture
def history(settings, monkeypatch):
    """Insert synthetic historical payloads without running acquisition."""
    now = timezone.now()
    monkeypatch.setattr(snapshot_cleanup.timezone, "now", lambda: now)
    settings.AGIONE_OPS_ALLOWED_ENDPOINT_HOSTS = ["fake-native.example"]
    user = get_user_model().objects.create_user(username="cleanup-test")
    source = SourceConnection.objects.create(
        name="Cleanup test", platform="pro", principal_kind="provider",
        source_kind="native", endpoint="https://fake-native.example",
        expected_tenant_id="100", created_by=user,
    )

    def publish(age, trigger=None, *, pk=None, chunked=False):
        at = now - timedelta(days=age)
        run = SyncRun.objects.create(
            connection=source, initiated_by=user,
            window_start=at - timedelta(days=1), window_end=at,
            credential_version=1, config_version=1, grant_revision=1,
            idempotency_key=uuid4().hex, status="succeeded",
        )
        version = DatasetVersion(
            connection=source, run=run, window_start=run.window_start,
            window_end=run.window_end, published_at=at,
            coverage={} if trigger is None else {"trigger": trigger},
        )
        if pk is not None:
            version.pk = pk
        models.QuerySet(model=DatasetVersion).bulk_create([version])
        payload = ["synthetic" * 4096]
        data = {"rows": [] if chunked else payload}
        if chunked:
            data["chunkDigests"] = ["synthetic"]
            models.QuerySet(model=NativeSnapshotChunk).bulk_create([
                NativeSnapshotChunk(version=version, position=0, rows=payload),
            ])
        models.QuerySet(model=NativePublishedSnapshot).bulk_create([
            NativePublishedSnapshot(version=version, data=data),
        ])
        return version.pk

    return now, publish


@pytest.fixture
def cleanup_cache(monkeypatch):
    """Use an independent cache without clearing configured test caches."""
    isolated = LocMemCache(uuid4().hex, {})
    monkeypatch.setattr(snapshot_cleanup, "cache", isolated)
    return isolated


def test_cleanup_selects_only_ids_and_filters_before_limit(
    history, settings, monkeypatch,
):
    settings.AGIONE_OPS_SNAPSHOT_RETENTION_DAYS = 90
    settings.AGIONE_OPS_MANUAL_SNAPSHOT_RETENTION_DAYS = 30
    monkeypatch.setattr(snapshot_cleanup, "_BATCH_SIZE", 2)
    monkeypatch.setattr(snapshot_cleanup, "_MAX_BATCHES", 1)
    _, publish = history
    automatic = publish(60, "automatic")
    unlabeled = publish(50)
    legacy = publish(32, "manual")
    chunked = publish(31, "manual", chunked=True)
    boundary = publish(30, "manual")
    latest = publish(1)

    with CaptureQueriesContext(connection) as queries:
        removed, examined, _ = snapshot_cleanup._sweep(monotonic() + 45)

    selects = [
        query["sql"].lower() for query in queries.captured_queries
        if query["sql"].lstrip().upper().startswith("SELECT")
    ]
    assert selects and not any(
        token in sql for sql in selects
        for token in ('."data"', '."rows"', "select *")
    )
    assert removed == examined == 2
    remaining = NativePublishedSnapshot.objects.values_list("pk", flat=True)
    assert set(remaining) == {automatic, unlabeled, boundary, latest}
    assert not NativeSnapshotChunk.objects.filter(version_id=chunked).exists()
    assert DatasetVersion.objects.filter(pk__in=[legacy, chunked]).count() == 2


def test_cleanup_rechecks_lease_and_uses_each_configured_cutoff(
    history, settings, monkeypatch,
):
    settings.AGIONE_OPS_SNAPSHOT_RETENTION_DAYS = 60
    settings.AGIONE_OPS_MANUAL_SNAPSHOT_RETENTION_DAYS = 120
    now, publish = history
    renewed = publish(130, "manual")
    manual = publish(100, "manual")
    unlabeled = publish(61)
    latest_for_source = publish(60)
    original = snapshot_cleanup._delete_snapshot

    def renew_before_lock(version_id, *args):
        if version_id == renewed:
            NativeSnapshotLease.objects.create(
                version_id=renewed, expires_at=now + timedelta(hours=1),
            )
        return original(version_id, *args)

    monkeypatch.setattr(
        snapshot_cleanup, "_delete_snapshot", renew_before_lock,
    )
    assert snapshot_cleanup._sweep(monotonic() + 45)[:2] == (1, 2)
    assert not NativePublishedSnapshot.objects.filter(pk=unlabeled).exists()
    remaining = NativePublishedSnapshot.objects.values_list("pk", flat=True)
    assert set(remaining) == {renewed, manual, latest_for_source}


def test_cleanup_orders_ties_bounds_batches_and_continues(
    history, monkeypatch,
):
    _, publish = history
    ids = [UUID(int=number) for number in (1, 2, 3, 4)]
    for version_id in reversed(ids):
        publish(100, pk=version_id)
    monkeypatch.setattr(snapshot_cleanup, "_BATCH_SIZE", 1)
    monkeypatch.setattr(snapshot_cleanup, "_MAX_BATCHES", 2)

    assert snapshot_cleanup._sweep(monotonic() + 45) == (2, 2, "batch_limit")
    assert set(
        NativePublishedSnapshot.objects.values_list("pk", flat=True)
    ) == set(ids[2:])
    assert snapshot_cleanup._sweep(monotonic() + 45) == (1, 1, "complete")
    assert NativePublishedSnapshot.objects.get().pk == ids[-1]
    assert DatasetVersion.objects.count() == len(ids)


def test_cleanup_stops_before_starting_another_version(history, monkeypatch):
    _, publish = history
    publish(110)
    remaining = publish(100)
    publish(1)
    original = snapshot_cleanup._delete_snapshot
    clock = [0]

    def spend_budget(*args):
        removed = original(*args)
        clock[0] = 45
        return removed

    monkeypatch.setattr(snapshot_cleanup, "monotonic", lambda: clock[0])
    monkeypatch.setattr(snapshot_cleanup, "_delete_snapshot", spend_budget)
    assert snapshot_cleanup._sweep(45) == (1, 1, "time_budget")
    assert NativePublishedSnapshot.objects.filter(pk=remaining).exists()


def test_cleanup_rolls_back_chunks_if_snapshot_delete_fails(
    history, monkeypatch,
):
    _, publish = history
    old = publish(100, chunked=True)
    publish(1)
    original = models.QuerySet.delete

    def fail_manifest_delete(queryset):
        if queryset.model is NativePublishedSnapshot:
            chunks = NativeSnapshotChunk.objects.filter(version_id=old)
            assert not chunks.exists()
            raise RuntimeError("interrupted cleanup")
        return original(queryset)

    monkeypatch.setattr(models.QuerySet, "delete", fail_manifest_delete)
    with pytest.raises(RuntimeError, match="interrupted cleanup"):
        snapshot_cleanup._sweep(monotonic() + 45)
    assert NativePublishedSnapshot.objects.filter(pk=old).exists()
    assert NativeSnapshotChunk.objects.filter(version_id=old).exists()


@pytest.mark.django_db(transaction=True)
def test_cleanup_skips_row_held_by_postgresql_reader(history, monkeypatch):
    """A busy version must not prevent cleanup of other candidates."""
    if connection.vendor != "postgresql":
        pytest.skip("Read lease locking requires PostgreSQL")
    monkeypatch.setattr(snapshot_cleanup, "_BATCH_SIZE", 1)
    now, publish = history
    leased = publish(102, chunked=True)
    other = publish(101)
    publish(1)
    ready = Event()
    release = Event()

    def reader():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                table = connection.ops.quote_name(
                    NativePublishedSnapshot._meta.db_table,
                )
                cursor.execute(
                    f"SELECT version_id FROM {table} "
                    "WHERE version_id = %s FOR KEY SHARE",
                    [leased],
                )
                assert cursor.fetchone()
                NativeSnapshotLease.objects.create(
                    version_id=leased, expires_at=now + timedelta(days=1),
                )
                ready.set()
                assert release.wait(10)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        reading = pool.submit(reader)
        try:
            assert ready.wait(5)
            assert snapshot_cleanup._sweep(monotonic() + 5)[:2] == (1, 2)
        finally:
            release.set()
        reading.result(timeout=5)

    assert not NativePublishedSnapshot.objects.filter(pk=other).exists()
    assert snapshot_cleanup._sweep(monotonic() + 45)[0] == 0
    assert NativeSnapshotChunk.objects.filter(version_id=leased).exists()


@pytest.mark.django_db(transaction=True)
def test_cleanup_excludes_another_database_session(cleanup_cache, caplog):
    if connection.vendor != "postgresql":
        pytest.skip("Cross-session cleanup exclusion requires PostgreSQL")

    def run_contender():
        try:
            return snapshot_cleanup.run_snapshot_cleanup("contender")
        finally:
            connection.close()

    with caplog.at_level("INFO"), snapshot_cleanup._cleanup_slot() as acquired:
        assert acquired
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(run_contender).result(timeout=5) == 0
    assert "reason=locked" in caplog.text
    assert cleanup_cache.get(snapshot_cleanup._COOLDOWN_KEY) is None


def test_cleanup_delivery_is_early_ack_with_no_automatic_retry():
    assert cleanup_native_snapshots.name == (
        "agione_ops.tasks.cleanup_native_snapshots"
    )
    assert cleanup_native_snapshots.acks_late is False
    assert cleanup_native_snapshots.reject_on_worker_lost is False
    assert cleanup_native_snapshots.max_retries == 0
    assert cleanup_native_snapshots.soft_time_limit == 55
    assert cleanup_native_snapshots.time_limit == 60
    assert run_sync.acks_late is True


def test_cleanup_cools_down_and_pauses_after_unfinished_runs(
    cleanup_cache, caplog, monkeypatch,
):
    sweep = Mock(side_effect=RuntimeError("interrupted cleanup"))
    monkeypatch.setattr(snapshot_cleanup, "_sweep", sweep)
    for attempt in range(3):
        with pytest.raises(RuntimeError, match="interrupted cleanup"):
            snapshot_cleanup.run_snapshot_cleanup(f"run-{attempt}")
        assert snapshot_cleanup.run_snapshot_cleanup("duplicate") == 0
        cleanup_cache.delete(snapshot_cleanup._COOLDOWN_KEY)
    assert sweep.call_count == 3
    assert snapshot_cleanup.run_snapshot_cleanup("pauses") == 0
    assert "reason=consecutive_failures" in caplog.text
    assert cleanup_cache.get(snapshot_cleanup._ATTEMPTS_KEY) == "paused"
    cleanup_cache.delete(snapshot_cleanup._COOLDOWN_KEY)
    assert snapshot_cleanup.run_snapshot_cleanup("paused") == 0
    assert sweep.call_count == 3

    cleanup_cache.delete(snapshot_cleanup._COOLDOWN_KEY)
    cleanup_cache.delete(snapshot_cleanup._ATTEMPTS_KEY)
    sweep.side_effect = None
    sweep.return_value = (2, 2, "complete")
    assert cleanup_native_snapshots() == 2
    assert cleanup_cache.get(snapshot_cleanup._ATTEMPTS_KEY) is None
