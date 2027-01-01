import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from camera_storage import LocalCameraStorage, S3CameraStorage


class FakeBody:
    def __init__(self, data):
        self.data = data
        self.closed = False

    def read(self):
        return self.data

    def close(self):
        self.closed = True


class FakePaginator:
    def paginate(self, **kwargs):
        return [{"Contents": [
            {"Key": "camera/one.jpg", "LastModified": datetime(2025, 1, 1, tzinfo=timezone.utc)},
            {"Key": "camera/newer.jpg", "LastModified": datetime(2025, 1, 2, tzinfo=timezone.utc)},
            {"Key": "camera/ignore.txt", "LastModified": datetime(2025, 1, 2, tzinfo=timezone.utc)},
        ]}]


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.body = None

    def put_object(self, **kwargs):
        self.objects[kwargs["Key"]] = kwargs["Body"]
        self.put_args = kwargs

    def get_object(self, Bucket, Key):
        self.body = FakeBody(self.objects[Key])
        return {"Body": self.body}

    def head_object(self, Bucket, Key):
        return {"Metadata": self.put_args.get("Metadata", {})}

    def get_paginator(self, operation):
        if operation != "list_objects_v2":
            raise AssertionError("Unexpected storage operation")
        return FakePaginator()


class CameraStorageTests(unittest.TestCase):
    def test_local_adapter_writes_under_configured_directory(self):
        directory = Path("offline-camera-storage-test")
        storage = LocalCameraStorage(directory)
        with patch.object(Path, "mkdir", autospec=True) as mkdir, patch.object(Path, "write_bytes", autospec=True) as write_bytes:
            stored = storage.save("capture.jpg", b"jpeg")
        self.assertEqual(stored.filename, "capture.jpg")
        mkdir.assert_called_once_with(directory, parents=True, exist_ok=True)
        write_bytes.assert_called_once_with(directory / "capture.jpg", b"jpeg")

    def test_local_adapter_rejects_path_traversal(self):
        storage = LocalCameraStorage("offline-camera-storage-test")
        with patch.object(Path, "write_bytes") as write_bytes:
            with self.assertRaises(ValueError):
                storage.save("../outside.jpg", b"jpeg")
        write_bytes.assert_not_called()

    def test_s3_adapter_saves_lists_and_reads_without_public_acl_or_url(self):
        client = FakeS3()
        storage = S3CameraStorage({"bucket": "private-test", "prefix": "camera"}, client=client)
        request_id = "123e4567-e89b-42d3-a456-426614174000"
        saved = storage.save("capture.jpg", b"jpeg", request_id=request_id)
        self.assertEqual(saved.filename, "capture.jpg")
        self.assertEqual(saved.request_id, request_id)
        self.assertEqual(client.put_args["Key"], "camera/capture.jpg")
        self.assertNotIn("ACL", client.put_args)
        self.assertEqual(client.put_args["Metadata"], {"request_id": request_id})
        self.assertEqual(storage.read("capture.jpg"), b"jpeg")
        self.assertTrue(client.body.closed)
        images = storage.list_images()
        self.assertEqual([image.filename for image in images], ["newer.jpg", "one.jpg"])
        self.assertEqual(images[0].request_id, request_id)
        self.assertFalse(hasattr(storage, "public_url"))

    def test_local_adapter_persists_request_metadata_in_private_sidecar(self):
        request_id = "123e4567-e89b-42d3-a456-426614174000"
        storage = LocalCameraStorage("offline-camera-storage-test")
        with patch.object(Path, "mkdir"), patch.object(Path, "write_bytes") as image_write, patch.object(
            Path, "write_text"
        ) as metadata_write:
            saved = storage.save("capture.jpg", b"jpeg", request_id=request_id)
        self.assertEqual(saved.request_id, request_id)
        image_write.assert_called_once_with(b"jpeg")
        metadata_write.assert_called_once_with('{"request_id": "123e4567-e89b-42d3-a456-426614174000"}', encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
