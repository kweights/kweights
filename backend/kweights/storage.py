"""One S3 bucket, reached through one connection (endpoint, bucket and keys).

A ModelStore is built per connection (see connections.py). The client settings suit
in-cluster S3 such as OpenShift Data Foundation / NooBaa: path-style addressing and
checksums only when the server requires them.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import ClientError

# Each model folder gets this small file with where it came from.
METADATA_FILE = ".kweights.json"
# Written by the first lab version: still read, so folders imported there keep their source.
LEGACY_METADATA_FILES = (".model-hub.json",)


@dataclass
class S3Object:
    key: str
    size: int
    modified: datetime


class ModelStore:
    def __init__(self, endpoint: str, bucket: str, access_key: str, secret_key: str,
                 region: str = "us-east-1", ca_bundle: str | None = None):
        self.bucket = bucket
        self.endpoint = endpoint
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint or None,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region or "us-east-1",
            verify=ca_bundle or True,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"max_attempts": 10, "mode": "standard"},
                connect_timeout=30,
                read_timeout=300,
                # Some S3 servers reject the checksum trailers newer boto3 sends by default.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        self.transfer = TransferConfig(
            multipart_threshold=64 * 1024 * 1024,
            multipart_chunksize=64 * 1024 * 1024,
            max_concurrency=4,
        )

    # ---- reading -----------------------------------------------------------

    def list_objects(self, prefix: str = "", limit: int | None = None) -> list[S3Object]:
        return self.list_limited(prefix, limit)[0]

    def list_limited(self, prefix: str = "", limit: int | None = None) -> tuple[list[S3Object], bool]:
        """List keys under prefix; stops after limit objects. Returns (objects, truncated)."""
        out: list[S3Object] = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for o in page.get("Contents", []):
                if limit is not None and len(out) >= limit:
                    return out, True
                out.append(S3Object(o["Key"], o["Size"], o["LastModified"]))
        return out, False

    def object_size(self, key: str) -> int | None:
        try:
            return self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"]
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def read(self, key: str, byte_range: tuple[int, int] | None = None) -> bytes:
        args = {"Bucket": self.bucket, "Key": key}
        if byte_range:
            args["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
        return self.client.get_object(**args)["Body"].read()

    def read_json(self, key: str) -> dict | None:
        try:
            return json.loads(self.read(key))
        except Exception:
            return None

    def prefix_exists(self, prefix: str) -> bool:
        resp = self.client.list_objects_v2(Bucket=self.bucket, Prefix=prefix.rstrip("/") + "/", MaxKeys=1)
        return resp.get("KeyCount", 0) > 0

    def check_access(self) -> None:
        """Raise ClientError if the bucket cannot be listed with these keys."""
        self.client.list_objects_v2(Bucket=self.bucket, MaxKeys=1)

    # ---- writing -----------------------------------------------------------

    def upload(self, path: Path, key: str, on_progress: Callable[[int], None] | None = None) -> None:
        sent = 0

        def _cb(n: int) -> None:
            nonlocal sent
            sent += n
            if on_progress:
                on_progress(sent)

        self.client.upload_file(str(path), self.bucket, key, Config=self.transfer, Callback=_cb)

    def write_json(self, key: str, data: dict) -> None:
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=json.dumps(data, indent=2).encode(),
            ContentType="application/json",
        )

    def delete_prefix(self, prefix: str) -> int:
        """Delete every object under prefix/ and unfinished uploads. Returns the object count."""
        prefix = prefix.rstrip("/") + "/"
        keys = [o.key for o in self.list_objects(prefix)]
        for i in range(0, len(keys), 1000):
            batch = [{"Key": k} for k in keys[i:i + 1000]]
            self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": batch, "Quiet": True})
        self.abort_uploads(prefix)
        return len(keys)

    def abort_uploads(self, prefix: str) -> None:
        try:
            uploads = self.client.list_multipart_uploads(Bucket=self.bucket, Prefix=prefix).get("Uploads", [])
        except ClientError:
            return
        for u in uploads:
            try:
                self.client.abort_multipart_upload(Bucket=self.bucket, Key=u["Key"], UploadId=u["UploadId"])
            except ClientError:
                pass


class LocalStore:
    """A folder on a mounted volume (a PVC), read and written like a bucket.

    Keys are paths below root. It offers what Catalog and the importer use, so a model on a
    PVC is checked by the same code as a model in S3. Partial downloads (*.part) are hidden.
    """

    PARTIAL_SUFFIX = ".part"

    def __init__(self, root: Path):
        self.root = Path(root)

    def path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if p != self.root.resolve() and self.root.resolve() not in p.parents:
            raise ValueError(f"key outside the volume: {key}")
        return p

    def list_objects(self, prefix: str = "", limit: int | None = None) -> list[S3Object]:
        return self.list_limited(prefix, limit)[0]

    def list_limited(self, prefix: str = "", limit: int | None = None) -> tuple[list[S3Object], bool]:
        base = self.path(prefix.rstrip("/")) if prefix.strip("/") else self.root
        out: list[S3Object] = []
        if not base.is_dir():
            return out, False
        for f in sorted(base.rglob("*")):
            if not f.is_file() or f.name.endswith(self.PARTIAL_SUFFIX):
                continue
            st = f.stat()
            out.append(S3Object(f.relative_to(self.root).as_posix(), st.st_size,
                                datetime.fromtimestamp(st.st_mtime, UTC)))
            if limit is not None and len(out) >= limit:
                return out, True
        return out, False

    def object_size(self, key: str) -> int | None:
        p = self.path(key)
        return p.stat().st_size if p.is_file() else None

    def read(self, key: str, byte_range: tuple[int, int] | None = None) -> bytes:
        with open(self.path(key), "rb") as fh:
            if not byte_range:
                return fh.read()
            fh.seek(byte_range[0])
            return fh.read(byte_range[1] - byte_range[0] + 1)

    def read_json(self, key: str) -> dict | None:
        try:
            return json.loads(self.read(key))
        except Exception:
            return None

    def write_json(self, key: str, data: dict) -> None:
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + self.PARTIAL_SUFFIX)
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(p)

    def delete_prefix(self, prefix: str) -> int:
        """Delete the folder prefix/ with partial downloads. Returns the number of files removed."""
        if not prefix.strip("/"):
            raise ValueError("refusing to delete the whole volume")
        folder = self.path(prefix.rstrip("/"))
        if not folder.is_dir():
            return 0
        count = sum(1 for f in folder.rglob("*") if f.is_file() and not f.name.endswith(self.PARTIAL_SUFFIX))
        shutil.rmtree(folder)
        return count
