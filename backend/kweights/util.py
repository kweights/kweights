"""Small helpers shared by the modules."""

from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

# A folder in the bucket: up to 4 levels, e.g. "models/qwen2.5-0.5b-instruct".
SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
MAX_DEPTH = 4


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def default_prefix(repo_id: str) -> str:
    """Bucket folder for a repository: its model name in lower case.

    "Qwen/Qwen2.5-1.5B-Instruct" -> "qwen2.5-1.5b-instruct".
    """
    name = repo_id.split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).lower().strip("-.")
    return name or "model"


def gguf_prefix(repo_id: str, quant: str | None) -> str:
    """Folder for one quantization of a GGUF repo, so Q4 and Q8 never share a folder:
    "unsloth/Qwen3.5-2B-GGUF" + "q8_0" -> "qwen3.5-2b-gguf-q8_0"."""
    base = default_prefix(repo_id)
    return f"{base}-{quant}" if quant else base


def check_prefix(prefix: str) -> str:
    """Validate a folder path; returns it without leading or trailing slashes."""
    prefix = (prefix or "").strip().strip("/")
    parts = prefix.split("/") if prefix else []
    if not parts or len(parts) > MAX_DEPTH or not all(SEGMENT_RE.match(p) for p in parts):
        raise ValueError(
            "Folder must be lower-case letters, digits, '.', '_' or '-', "
            f"up to {MAX_DEPTH} levels separated by '/' (128 characters per level)."
        )
    if any(p in (".", "..") for p in parts):
        raise ValueError("Folder may not contain '.' or '..' levels.")
    return prefix


def join_prefix(root: str, name: str) -> str:
    root = (root or "").strip("/")
    return f"{root}/{name}" if root else name


def check_file_path(path: str) -> str:
    """A repository file path that is safe to use under a local folder and an S3 prefix."""
    path = (path or "").strip()
    parts = path.split("/")
    if (not path or path.startswith("/") or "\\" in path or "\0" in path or len(path) > 1024
            or any(p in ("", ".", "..") for p in parts)):
        raise ValueError(f"Invalid file path: {path[:200]!r}")
    return path


# Kubernetes object names: namespaces are DNS-1123 labels, Secrets DNS-1123 subdomains.
NAMESPACE_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
OBJECT_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")


def check_namespace(name: str) -> str:
    if not NAMESPACE_RE.match(name or ""):
        raise ValueError(f"Invalid project name: {name[:100]!r}")
    return name


def check_object_name(name: str) -> str:
    if not OBJECT_NAME_RE.match(name or "") or ".." in name:
        raise ValueError(f"Invalid connection name: {name[:100]!r}")
    return name


def combine_ca_files(spec: str | None) -> str | None:
    """CA_BUNDLE may list several PEM files ("a.pem,b.pem"), e.g. the cluster's trusted CA bundle
    and the service CA (in-cluster S3). Returns one file with all of them, or None."""
    log = logging.getLogger(__name__)
    paths = [p.strip() for p in (spec or "").split(",") if p.strip()]
    found = [p for p in paths if Path(p).is_file()]
    for missing in sorted(set(paths) - set(found)):
        log.warning("CA file %s not found: ignored", missing)
    if len(found) <= 1:
        return found[0] if found else None
    fd, combined = tempfile.mkstemp(prefix="kweights-ca-", suffix=".pem")
    with os.fdopen(fd, "w") as out:
        for path in found:
            out.write(Path(path).read_text().rstrip("\n") + "\n")
    return combined
