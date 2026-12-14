"""Default Feishu destinations for the DevMind release deployment."""

from django.conf import settings
from django.db import transaction

from quotation.models import (
    DocumentType,
    StorageAuthMode,
    StorageConnection,
    StorageConnectionStatus,
    StorageMount,
    StorageMountPurpose,
)


RELEASE_FOLDERS = {
    "quotation:auto-pdf": ("GC7LfWWu2l0S4KdkLhoc1ZL3nUg", "Quotation PDFs"),
    "invoice:hk:latest": ("Kr16fXcfIlnKcrd6XYzcEpwAnnd", "HK Invoice Latest"),
    "invoice:hk:history": ("QIjcf98H3lqa0gd3NkRcbXvJnjh", "HK Invoice History"),
    "invoice:sg:latest": ("AP5PfFxE6lwY8Md6cErcP4vrnHb", "SG Invoice Latest"),
    "invoice:sg:history": ("F2zvfarHzlDoD0dYv17cAopcnlb", "SG Invoice History"),
}
RELEASE_INVOICE_ISSUERS = {
    "onepro cloud limited": "hk",
    "onepro cloud pte. ltd.": "sg",
}


def is_release_archive_mount(mount):
    """Allow only the fixed, deployment-approved automatic output routes."""
    folder = RELEASE_FOLDERS.get(mount.scope_key)
    return bool(
        settings.FEISHU_RELEASE_ARCHIVE_ENABLED
        and folder
        and mount.root_folder_token == folder[0]
    )


def _connections():
    """Find active Feishu connections with credentials for background use."""
    active = StorageConnection.objects.filter(
        provider="feishu", status=StorageConnectionStatus.ACTIVE,
    ).exclude(app_id="").exclude(app_secret="")
    return active.filter(
        auth_mode=StorageAuthMode.TENANT_APP,
    ) | active.filter(
        auth_mode=StorageAuthMode.MANAGED_ACCOUNT,
    ).exclude(access_token="").exclude(refresh_token="")


def _connection_for(mounts, manual_scope, connections):
    # Prefer the existing manual route; never guess between unrelated apps.
    active = mounts.filter(
        enabled=True, document_type="", connection__in=connections,
    )
    for scope in dict.fromkeys((manual_scope, "")):
        mount = active.filter(scope_key=scope).order_by(
            "-is_default", "id",
        ).first()
        if mount:
            return mount.connection
    default = list(connections.filter(is_default=True)[:2])
    if len(default) == 1:
        return default[0]
    if settings.FEISHU_APP_ID and settings.FEISHU_APP_SECRET:
        connection, _ = StorageConnection.objects.get_or_create(
            provider="feishu",
            external_tenant_id="release-auto-archive",
            defaults={
                "display_name": "DevMind release archive",
                "app_id": settings.FEISHU_APP_ID,
                "app_secret": settings.FEISHU_APP_SECRET,
            },
        )
        return connections.filter(pk=connection.pk).first()
    return None


@transaction.atomic
def initialize_release_archive():
    """Provision missing routes without replacing existing mounts."""
    mounts = StorageMount.objects.filter(
        purpose=StorageMountPurpose.QUOTATION_ARCHIVE,
    )
    connections = _connections()
    issues = []
    for manual_scope, scopes in (
        ("", ("quotation:auto-pdf",)),
        ("invoice", ("invoice:hk:latest", "invoice:hk:history")),
        ("invoice", ("invoice:sg:latest", "invoice:sg:history")),
    ):
        configured = mounts.filter(
            scope_key__in=scopes, document_type=DocumentType.PDF,
        )
        rows = list(configured)
        if (
            len({mount.scope_key for mount in rows}) != len(rows)
            or any(not mount.enabled for mount in rows)
            or len({mount.connection_id for mount in rows}) > 1
        ):
            issues.append(f"{scopes[0]}: existing routes need review")
            continue
        connection = (
            connections.filter(pk=rows[0].connection_id).first()
            if rows else _connection_for(mounts, manual_scope, connections)
        )
        if connection is None:
            issues.append(f"{scopes[0]}: no usable Feishu connection")
            continue
        folders = {mount.scope_key: mount.root_folder_token for mount in rows}
        targets = [folders.get(scope, RELEASE_FOLDERS[scope][0])
                   for scope in scopes]
        if not all(targets) or len(set(targets)) != len(scopes):
            issues.append(f"{scopes[0]}: invalid destination folders")
            continue
        for scope in scopes:
            if scope in folders:
                continue
            token, name = RELEASE_FOLDERS[scope]
            mounts.get_or_create(
                scope_key=scope, document_type=DocumentType.PDF,
                connection=connection,
                purpose=StorageMountPurpose.QUOTATION_ARCHIVE,
                defaults={
                    "root_folder_token": token, "root_folder_name": name,
                    "path_template": "",
                },
            )
    return issues
