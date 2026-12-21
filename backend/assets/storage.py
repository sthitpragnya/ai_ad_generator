"""All Azure Blob Storage access lives here (Azurite locally). Callers deal in storage keys and
short-lived SAS URLs only — file bytes never pass through Django."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import (
    BlobSasPermissions,
    BlobServiceClient,
    CorsRule,
    generate_blob_sas,
)
from django.conf import settings


@dataclass(frozen=True)
class BlobInfo:
    size: int
    content_type: str


@lru_cache(maxsize=4)
def _service(connection_string: str) -> BlobServiceClient:
    return BlobServiceClient.from_connection_string(connection_string)


def service() -> BlobServiceClient:
    return _service(settings.AZURE_STORAGE_CONNECTION_STRING)


def _blob(key: str):
    return service().get_blob_client(settings.AZURE_STORAGE_CONTAINER, key)


def ensure_container() -> None:
    """Idempotent: create the asset container and allow browser PUT/GET from the SPA origins."""
    svc = service()
    try:
        svc.create_container(settings.AZURE_STORAGE_CONTAINER)
    except ResourceExistsError:
        pass
    svc.set_service_properties(
        cors=[
            CorsRule(
                allowed_origins=list(settings.STORAGE_CORS_ORIGINS),
                allowed_methods=["GET", "PUT", "HEAD", "OPTIONS"],
                allowed_headers=["*"],
                exposed_headers=["*"],
                max_age_in_seconds=3600,
            )
        ]
    )


def container_exists() -> bool:
    return service().get_container_client(settings.AZURE_STORAGE_CONTAINER).exists()


def _sas_url(key: str, permission: BlobSasPermissions, ttl_seconds: int, **extra) -> str:
    svc = service()
    blob = _blob(key)
    token = generate_blob_sas(
        account_name=svc.account_name,
        container_name=settings.AZURE_STORAGE_CONTAINER,
        blob_name=key,
        account_key=svc.credential.account_key,
        permission=permission,
        start=datetime.now(UTC) - timedelta(minutes=1),  # tolerate small clock skew
        expiry=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        **extra,
    )
    return f"{blob.url}?{token}"


def upload_url(key: str) -> str:
    """Create-only SAS for exactly this blob: it can write the blob once but never overwrite it,
    so bytes cannot be swapped after /complete validated them."""
    return _sas_url(key, BlobSasPermissions(create=True), settings.UPLOAD_SAS_TTL_SECONDS)


def download_url(key: str, filename: str) -> str:
    """Read-only SAS for exactly this blob, served as an attachment with the original name."""
    safe = filename.replace('"', "")
    return _sas_url(
        key,
        BlobSasPermissions(read=True),
        settings.DOWNLOAD_SAS_TTL_SECONDS,
        content_disposition=f'inline; filename="{safe}"',
    )


def blob_info(key: str) -> BlobInfo | None:
    try:
        props = _blob(key).get_blob_properties()
    except ResourceNotFoundError:
        return None
    return BlobInfo(size=props.size, content_type=props.content_settings.content_type or "")


def read_head(key: str, length: int = 16) -> bytes:
    return _blob(key).download_blob(offset=0, length=length).readall()


def delete(key: str) -> None:
    try:
        _blob(key).delete_blob()
    except ResourceNotFoundError:
        pass


# --- server-side writes/reads (generated keyframes and clips, M3) -------------------------------


def put_bytes(key: str, data: bytes, content_type: str) -> None:
    from azure.storage.blob import ContentSettings

    _blob(key).upload_blob(
        data, overwrite=True, content_settings=ContentSettings(content_type=content_type)
    )


def put_file(key: str, path, content_type: str) -> int:
    from pathlib import Path

    from azure.storage.blob import ContentSettings

    with Path(path).open("rb") as fh:
        _blob(key).upload_blob(
            fh, overwrite=True, content_settings=ContentSettings(content_type=content_type)
        )
    return Path(path).stat().st_size


def read_bytes(key: str) -> bytes:
    return _blob(key).download_blob().readall()


def download_to(key: str, path) -> None:
    from pathlib import Path

    with Path(path).open("wb") as fh:
        _blob(key).download_blob().readinto(fh)
