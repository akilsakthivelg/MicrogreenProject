"""Private camera image storage adapters; no adapter exposes public object URLs."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from camera_capture import normalize_request_id
from supabase_auth import api_key_headers


@dataclass(frozen=True)
class StoredImage:
    filename: str
    modified_at: datetime
    request_id: str | None = None
    object_path: str | None = None


class CameraStorage(Protocol):
    def save(
        self, filename: str, data: bytes, request_id: str | None = None,
        captured_at: datetime | None = None,
    ) -> StoredImage: ...

    def list_images(self, limit: int | None = None) -> list[StoredImage]: ...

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

    def save(self, filename: str, data: bytes, request_id: str | None = None, captured_at=None) -> StoredImage:
        filename = _validate_filename(filename)
        if request_id is not None:
            request_id = normalize_request_id(request_id)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._path(filename).write_bytes(data)
        if request_id is not None:
            metadata_path = self._path(filename).with_suffix(".jpg.json")
            if metadata_path.is_symlink():
                raise ValueError("Invalid camera image metadata.")
            metadata_path.write_text(json.dumps({"request_id": request_id}), encoding="utf-8")
        return StoredImage(filename, datetime.now(timezone.utc), request_id)

    def list_images(self, limit: int | None = None) -> list[StoredImage]:
        if not self.directory.exists():
            return []
        images = [
            StoredImage(path.name, datetime.fromtimestamp(path.stat().st_mtime, timezone.utc), self._read_request_id(path))
            for path in self.directory.glob("*.jpg")
            if path.is_file() and not path.is_symlink()
        ]
        images.sort(key=lambda image: image.modified_at, reverse=True)
        return images[:limit] if limit is not None else images

    def _read_request_id(self, image_path: Path) -> str | None:
        metadata_path = image_path.with_suffix(".jpg.json")
        if metadata_path.is_symlink() or not metadata_path.is_file():
            return None
        try:
            value = json.loads(metadata_path.read_text(encoding="utf-8")).get("request_id")
            return normalize_request_id(value) if value else None
        except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
            return None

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

    def save(self, filename: str, data: bytes, request_id: str | None = None, captured_at=None) -> StoredImage:
        filename = _validate_filename(filename)
        if request_id is not None:
            request_id = normalize_request_id(request_id)
        # No public ACL or URL is created. Bucket public access must also be blocked by policy.
        metadata = {"request_id": request_id} if request_id is not None else None
        self.client.put_object(
            Bucket=self.bucket,
            Key=self._key(filename),
            Body=data,
            ContentType="image/jpeg",
            **({"Metadata": metadata} if metadata is not None else {}),
        )
        return StoredImage(filename, datetime.now(timezone.utc), request_id)

    def list_images(self, limit: int | None = None) -> list[StoredImage]:
        prefix = f"{self.prefix}/" if self.prefix else ""
        paginator = self.client.get_paginator("list_objects_v2")
        candidates = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                key = item.get("Key", "")
                filename = key[len(prefix):] if key.startswith(prefix) else ""
                if "/" in filename or not filename.lower().endswith(".jpg"):
                    continue
                _validate_filename(filename)
                candidates.append((
                    filename,
                    key,
                    item.get("LastModified") or datetime.fromtimestamp(0, timezone.utc),
                ))
        candidates.sort(key=lambda image: image[2], reverse=True)
        if limit is not None:
            candidates = candidates[:limit]
        images = []
        for filename, key, modified_at in candidates:
            metadata = self.client.head_object(Bucket=self.bucket, Key=key).get("Metadata", {})
            request_id = metadata.get("request_id")
            try:
                request_id = normalize_request_id(request_id) if request_id else None
            except ValueError:
                request_id = None
            images.append(StoredImage(filename, modified_at, request_id))
        return images

    def read(self, filename: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=self._key(filename))
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()


class SupabaseCameraStorage:
    """Private Supabase Storage adapter; objects are only read through the backend."""

    def __init__(self, config: dict, opener=urlopen):
        self.url = config["url"].rstrip("/")
        self.bucket = config["bucket"]
        self.prefix = config.get("prefix", "camera").strip("/")
        self._key = config["service_role_key"]
        self._timeout = config["timeout_seconds"]
        self._opener = opener

    def _object_path(self, path: str) -> str:
        if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
            raise ValueError("Invalid camera object path.")
        parts = path.split("/")
        if any(part in {"", ".", ".."} for part in parts) or not parts[-1].lower().endswith(".jpg"):
            raise ValueError("Invalid camera object path.")
        return "/".join(parts)

    def _url(self, endpoint: str, path: str) -> str:
        bucket = quote(self.bucket, safe="")
        object_path = "/".join(quote(part, safe="") for part in self._object_path(path).split("/"))
        endpoint_path = f"/{endpoint}" if endpoint else ""
        return f"{self.url}/storage/v1/object{endpoint_path}/{bucket}/{object_path}"

    def _request(self, method: str, url: str, data: bytes | None = None) -> bytes:
        headers = api_key_headers(self._key)
        headers.update({
            "Content-Type": "image/jpeg" if data is not None else "application/octet-stream",
            "x-upsert": "false",
        })
        request = Request(url, data=data, method=method, headers=headers)
        try:
            with self._opener(request, timeout=self._timeout) as response:
                return response.read()
        except HTTPError as error:
            raise RuntimeError(f"Supabase image storage failed with HTTP {error.code}.") from None
        except (URLError, TimeoutError, OSError) as error:
            raise RuntimeError("Supabase image storage is unavailable.") from None

    def save(self, filename: str, data: bytes, request_id: str | None = None, captured_at=None) -> StoredImage:
        filename = _validate_filename(filename)
        if request_id is not None:
            request_id = normalize_request_id(request_id)
        now = datetime.now(timezone.utc)
        path_time = captured_at or now
        if path_time.tzinfo is None:
            path_time = path_time.replace(tzinfo=timezone.utc)
        path_time = path_time.astimezone(timezone.utc)
        relative_path = f"{path_time:%Y/%m/%d}/{filename}"
        object_path = f"{self.prefix}/{relative_path}" if self.prefix else relative_path
        self._request("POST", self._url("", object_path), data)
        return StoredImage(filename, now, request_id, object_path)

    def read_path(self, object_path: str) -> bytes:
        object_path = self._object_path(object_path)
        if self.prefix and not object_path.startswith(self.prefix + "/"):
            raise FileNotFoundError("Camera image not found.")
        return self._request("GET", self._url("authenticated", object_path))

    def read(self, filename: str) -> bytes:
        raise ValueError("Supabase images must be retrieved by their persisted object path.")


def create_camera_storage(settings: dict) -> CameraStorage:
    if settings["camera_storage_backend"] == "supabase":
        return SupabaseCameraStorage(settings["supabase"])
    if settings["camera_storage_backend"] == "r2":
        return S3CameraStorage(settings["r2"])
    if settings["camera_storage_backend"] == "s3":
        return S3CameraStorage(settings["s3"])
    return LocalCameraStorage(settings["camera_storage_dir"])
