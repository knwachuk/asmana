"""Pluggable object store for captures.

S3-compatible (MinIO locally, or a remote S3 when configured) with a local
filesystem fallback so a recording is never lost if the object store is down.

Configuration (environment):
  ASMANA_S3_ENDPOINT     host:port of the S3 endpoint (default: local MinIO
                         at 'asmana-minio:9000'). Set this to a remote S3
                         endpoint to use a remote store instead.
  ASMANA_S3_ACCESS_KEY   access key (default: 'asmana')
  ASMANA_S3_SECRET_KEY   secret key (default: 'asmana-secret')
  ASMANA_S3_BUCKET       bucket name (default: 'asmana-captures')
  ASMANA_S3_SECURE       '1' for HTTPS (remote); default '0' (local MinIO)
  ASMANA_CAPTURE_DIR     filesystem-fallback directory (default: /app/captures)

"Local object store (via Docker) if no remote version is configured" maps to:
leave ASMANA_S3_ENDPOINT at its default and run the bundled MinIO container.
"""

from __future__ import annotations

import io
import os


class FilesystemStore:
    """Last-resort local store — writes objects under a directory."""

    kind = "filesystem"

    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self.location = f"file://{root}"

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        path = os.path.join(self.root, key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        return f"file://{path}"

    def list(self, prefix: str = "") -> list[tuple[str, int]]:
        out = []
        for base, _dirs, files in os.walk(self.root):
            for f in files:
                p = os.path.join(base, f)
                key = os.path.relpath(p, self.root)
                if key.startswith(prefix):
                    out.append((key, os.path.getsize(p)))
        return out

    def get(self, key: str) -> bytes:
        with open(os.path.join(self.root, key), "rb") as fh:
            return fh.read()


class S3Store:
    """S3-compatible store (MinIO or AWS S3) via the minio SDK."""

    kind = "s3"

    def __init__(self, client, bucket: str, endpoint: str):
        self._c = client
        self.bucket = bucket
        self.location = f"s3://{bucket} @ {endpoint}"

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self._c.put_object(self.bucket, key, io.BytesIO(data), length=len(data),
                           content_type=content_type)
        return f"s3://{self.bucket}/{key}"

    def list(self, prefix: str = "") -> list[tuple[str, int]]:
        return [(o.object_name, o.size)
                for o in self._c.list_objects(self.bucket, prefix=prefix, recursive=True)]

    def get(self, key: str) -> bytes:
        resp = self._c.get_object(self.bucket, key)
        try:
            return resp.read()
        finally:
            resp.close()
            resp.release_conn()


def make_store():
    """Return an S3 store if reachable, else the filesystem fallback."""
    endpoint = os.environ.get("ASMANA_S3_ENDPOINT", "asmana-minio:9000")
    bucket = os.environ.get("ASMANA_S3_BUCKET", "asmana-captures")
    access = os.environ.get("ASMANA_S3_ACCESS_KEY", "asmana")
    secret = os.environ.get("ASMANA_S3_SECRET_KEY", "asmana-secret")
    secure = os.environ.get("ASMANA_S3_SECURE", "0") == "1"
    try:
        from minio import Minio  # lazy: absent until the image is rebuilt
        client = Minio(endpoint, access_key=access, secret_key=secret, secure=secure)
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
        store = S3Store(client, bucket, endpoint)
        print(f"[store] using {store.location}")
        return store
    except Exception as exc:  # noqa: BLE001 — any failure -> safe fallback
        fallback = os.environ.get("ASMANA_CAPTURE_DIR", "/app/captures")
        print(f"[store] S3 unavailable ({exc}); falling back to filesystem {fallback}")
        return FilesystemStore(fallback)
