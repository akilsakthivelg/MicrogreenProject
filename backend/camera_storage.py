"""Private camera image storage adapters; no adapter exposes public object URLs."""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class StoredImage:
    filename: str
    modified_at: datetime


class CameraStorage(Protocol):
    def save(self, filename: str, data: bytes) -> StoredImage: ...

    def list_images(self) -> list[StoredImage]: ...

    def read(self, filename: str) -> bytes: ...


def _validate_filename(filename: str) -> str:
    if not filename or Path(filename).name != filename or "/" in filename or "\\" in filename:
        raise ValueError("Invalid camera image name.")
    if not filename.lower().endswith(".jpg"):
        raise ValueError("Invalid camera image name.")
    return filename


class LocalCameraStorage:
    """Development adapter that stores images below a configured local directory."""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def _path(self, filename: str) -> Path:
        filename = _validate_filename(filename)
        path = self.directory / filename
        if path.is_symlink() or path.resolve().parent != self.directory.resolve():
            raise FileNotFoundError("Camera image not found.")
        return path

    def save(self, filename: str, data: bytes) -> StoredImage:
        filename = _validate_filename(filename)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._path(filename).write_bytes(data)
        return StoredImage(filename, datetime.now(timezone.utc))

    def list_images(self) -> list[StoredImage]:
        if not self.directory.exists():
            return []
        images = [
            StoredImage(path.name, datetime.fromtimestamp(path.stat().st_mtime, timezone.utc))
            for path in self.directory.glob("*.jpg")
            if path.is_file() and not path.is_symlink()
        ]
        return sorted(images, key=lambda image: image.modified_at, reverse=True)

    def read(self, filename: str) -> bytes:
        filename = _validate_filename(filename)
        return self._path(filename).read_bytes()


class S3CameraStorage:
    """S3-compatible private object storage accessed only through the backend."""

    def __init__(self, config: dict, client=None):
        self.config = config
        self.bucket = config["bucket"]
        self.prefix = config["prefix"].strip("/")
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = self._create_client(self.config)
        return self._client

    @staticmethod
    def _create_client(config: dict):
        import boto3
        from botocore.config import Config

        kwargs = {
            "region_name": config["region"],
            "endpoint_url": config["endpoint_url"],
            "verify": True,
            "config": Config(
                s3={"addressing_style": "path" if config["force_path_style"] else "auto"}
            ),
        }
        if config["access_key_id"]:
            kwargs["aws_access_key_id"] = config["access_key_id"]
            kwargs["aws_secret_access_key"] = config["secret_access_key"]
        return boto3.client("s3", **kwargs)

    def _key(self, filename: str) -> str:
        filename = _validate_filename(filename)
        return f"{self.prefix}/{filename}" if self.prefix else filename

    def save(self, filename: str, data: bytes) -> StoredImage:
        filename = _validate_filename(filename)
        # No public ACL or URL is created. Bucket public access must also be blocked by policy.
        self.client.put_object(
            Bucket=self.bucket,
            Key=self._key(filename),
            Body=data,
            ContentType="image/jpeg",
        )
        return StoredImage(filename, datetime.now(timezone.utc))

    def list_images(self) -> list[StoredImage]:
        prefix = f"{self.prefix}/" if self.prefix else ""
        paginator = self.client.get_paginator("list_objects_v2")
        images = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                key = item.get("Key", "")
                filename = key[len(prefix):] if key.startswith(prefix) else ""
                if "/" in filename or not filename.lower().endswith(".jpg"):
                    continue
                _validate_filename(filename)
                images.append(StoredImage(
                    filename,
                    item.get("LastModified") or datetime.fromtimestamp(0, timezone.utc),
                ))
        return sorted(images, key=lambda image: image.modified_at, reverse=True)

    def read(self, filename: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=self._key(filename))
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()


def create_camera_storage(settings: dict) -> CameraStorage:
    if settings["camera_storage_backend"] == "s3":
        return S3CameraStorage(settings["s3"])
    return LocalCameraStorage(settings["camera_storage_dir"])
