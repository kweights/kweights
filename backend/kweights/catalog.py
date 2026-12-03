"""What is in the bucket: model folders, their size, and whether they are complete.

The rules come from the first version of this tool, written for one lab: a model is a folder with config.json or GGUF
weights (sub-folders such as 1_Pooling/ belong to it). A model passes when its config,
weights, shards and tokenizer are all there.
"""

from __future__ import annotations

import json
import re
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from .storage import LEGACY_METADATA_FILES, METADATA_FILE, ModelStore, S3Object

WEIGHTS = (".safetensors", ".bin", ".pt", ".pth", ".gguf")
INDEXES = ("model.safetensors.index.json", "pytorch_model.bin.index.json")
TOKENIZERS = ("tokenizer.json", "tokenizer.model", "tokenizer_config.json", "vocab.json",
              "vocab.txt", "sentencepiece.bpe.model", "spiece.model")
IGNORED_DIRS = {".cache", ".git", ".locks"}

Reader = Callable[[str, "tuple[int, int] | None"], bytes]


@dataclass
class Folder:
    """A model folder, or a top-level folder that holds no model."""
    prefix: str                                      # "" means the bucket root
    is_model: bool
    files: dict[str, S3Object] = field(default_factory=dict)   # relative path -> object

    @property
    def size(self) -> int:
        return sum(o.size for o in self.files.values())

    @property
    def last_modified(self):
        return max((o.modified for o in self.files.values()), default=None)

    def signature(self) -> tuple:
        """Changes whenever the folder content changes (used to cache check results)."""
        return (len(self.files), self.size, self.last_modified)


def _is_gguf(key: str) -> bool:
    """A GGUF model file; mmproj-* (vision) and mtp-* (draft heads) are helpers, not models."""
    return key.endswith(".gguf") and not key.rsplit("/", 1)[-1].lower().startswith(("mmproj", "mtp-"))


SPLIT_RE = re.compile(r"^(?P<stem>.*)-(?P<part>\d{5})-of-(?P<total>\d{5})\.gguf$")


def _gguf_problems(read: Reader, key, files: dict[str, int]) -> list[str]:
    """GGUF checks: magic bytes, no empty files, every part of a split model present."""
    fail = []
    ggufs = [p for p in files if _is_gguf(p)]
    for p in ggufs:
        if files[p] < 4:
            fail.append(f"{p}: empty")
            continue
        try:
            if read(key(p), (0, 3)) != b"GGUF":
                fail.append(f"{p}: not a GGUF file")
        except Exception as exc:
            fail.append(f"{p}: unreadable ({exc})")
    splits: dict[str, tuple[int, set[int]]] = {}
    for p in ggufs:
        m = SPLIT_RE.match(p)
        if m:
            total, parts = splits.get(m["stem"], (int(m["total"]), set()))
            parts.add(int(m["part"]))
            splits[m["stem"]] = (total, parts)
    for stem, (total, parts) in splits.items():
        missing = sorted(set(range(1, total + 1)) - parts)
        if missing:
            fail.append(f"{stem}: split parts missing {missing[:5]} of {total}")
    return fail


def _parent(key: str) -> str:
    return key.rsplit("/", 1)[0] if "/" in key else ""


def _under(key: str, root: str) -> bool:
    return root == "" or key.startswith(root + "/")


def group_objects(objects: list[S3Object]) -> list[Folder]:
    """Split the bucket listing into model folders and other folders."""
    objs = [o for o in objects if not IGNORED_DIRS & set(o.key.split("/")[:-1])]

    # A model folder holds config.json (Transformers/vLLM) or GGUF weights (llama.cpp).
    roots = sorted({_parent(o.key) for o in objs
                    if o.key.rsplit("/", 1)[-1] == "config.json" or _is_gguf(o.key)}, key=len)
    models: list[str] = []
    for r in roots:                                   # keep only the top-most config.json folder
        if not any(_under(r, m) for m in models):
            models.append(r)
    by_depth = sorted(models, key=len, reverse=True)

    folders: dict[str, Folder] = {m: Folder(m, True) for m in models}
    for o in objs:
        m = next((m for m in by_depth if _under(o.key, m)), None)
        if m is not None:
            folders[m].files[o.key[len(m) + 1:] if m else o.key] = o
        else:
            top = o.key.split("/", 1)[0] if "/" in o.key else ""
            f = folders.setdefault(top, Folder(top, False))
            f.files[o.key[len(top) + 1:] if top else o.key] = o
    return sorted(folders.values(), key=lambda f: (not f.is_model, f.prefix))


def _safetensors_problem(read: Reader, key: str, size: int) -> str | None:
    """The header lists every tensor's byte range: the file must be exactly that long."""
    if size < 8:
        return "too small"
    n = struct.unpack("<Q", read(key, (0, 7)))[0]
    if n > 100_000_000:
        return "bad header"
    header = json.loads(read(key, (8, 8 + n - 1)))
    end = max((v["data_offsets"][1] for k, v in header.items() if k != "__metadata__"), default=0)
    expected = 8 + n + end
    return None if size == expected else f"truncated ({size} of {expected} bytes)"


def check_folder(folder: Folder, read: Reader) -> dict:
    """Return {"status": OK|WARN|FAIL, "issues": [...]} for a model folder."""
    if not folder.is_model:
        weights = [p for p in folder.files if p.endswith(WEIGHTS)]
        msg = f"{len(weights)} weight files but no config.json" if weights else "no config.json: not a model"
        return {"status": "WARN" if weights else "INFO", "issues": [msg]}

    def key(rel: str) -> str:
        return f"{folder.prefix}/{rel}" if folder.prefix else rel

    files = {p: o.size for p, o in folder.files.items()}
    fail, warn = [], []

    # llama.cpp model: the GGUF file carries config and tokenizer itself. Some GGUF repos
    # (e.g. unsloth) also ship a config.json, so decide on the weights, not on config.json.
    has_hf_weights = any(p.endswith((".safetensors", ".bin", ".pt", ".pth")) for p in files)
    if not has_hf_weights and any(_is_gguf(p) for p in files):
        fail = _gguf_problems(read, key, files)
        # Count models, not files: all parts of a split model are one model.
        distinct = {SPLIT_RE.match(p)["stem"] if SPLIT_RE.match(p) else p for p in files if _is_gguf(p)}
        if len(distinct) > 1:
            warn.append("several GGUF models in one folder: set MODEL_FILE in the deployment")
        return {"status": "FAIL" if fail else "WARN" if warn else "OK", "issues": fail + warn, "format": "gguf"}

    try:
        json.loads(read(key("config.json"), None))
    except Exception as exc:
        fail.append(f"config.json unreadable ({exc})")

    weights = [p for p in files if p.endswith(WEIGHTS)]
    if not weights:
        fail.append("no weight files")
    for idx in INDEXES:
        if idx in files:
            try:
                shards = set(json.loads(read(key(idx), None))["weight_map"].values())
            except Exception as exc:
                fail.append(f"{idx} unreadable ({exc})")
                continue
            missing = sorted(s for s in shards if s not in files)
            if missing:
                fail.append(f"{len(missing)} of {len(shards)} shards missing: {', '.join(missing[:5])}")
    for p in weights:
        if files[p] == 0:
            fail.append(f"empty weight file {p}")
        elif p.endswith(".safetensors"):
            try:
                problem = _safetensors_problem(read, key(p), files[p])
            except Exception as exc:
                problem = f"unreadable ({exc})"
            if problem:
                fail.append(f"{p}: {problem}")

    if not any(p.rsplit("/", 1)[-1] in TOKENIZERS for p in files):
        warn.append("no tokenizer files")
    empty = [p for p in files if files[p] == 0 and not p.endswith(WEIGHTS) and not p.startswith(".")]
    if empty:
        warn.append(f"empty files: {', '.join(empty[:5])}")

    return {"status": "FAIL" if fail else "WARN" if warn else "OK", "issues": fail + warn}


class Catalog:
    """Bucket overview with cached check results."""

    def __init__(self, store: ModelStore, max_objects: int | None = None):
        self.store = store
        self.max_objects = max_objects
        self.truncated = False          # the last folders() call hit max_objects
        self._cache: dict[str, tuple[tuple, dict]] = {}
        self._lock = threading.Lock()

    def _read(self, key: str, rng=None) -> bytes:
        return self.store.read(key, rng)

    def check(self, folder: Folder, force: bool = False) -> dict:
        sig = folder.signature()
        with self._lock:
            hit = self._cache.get(folder.prefix)
        if hit and hit[0] == sig and not force:
            return hit[1]
        result = check_folder(folder, self._read)
        with self._lock:
            self._cache[folder.prefix] = (sig, result)
        return result

    def folders(self) -> list[Folder]:
        objects, self.truncated = self.store.list_limited("", self.max_objects)
        return group_objects(objects)

    def folder(self, prefix: str) -> Folder | None:
        objs = self.store.list_objects(prefix + "/") if prefix else self.store.list_objects()
        for f in group_objects(objs):
            if f.prefix == prefix:
                return f
        return None

    def summary(self, folder: Folder, busy: set[str], force: bool = False) -> dict:
        meta = None
        name = next((n for n in (METADATA_FILE, *LEGACY_METADATA_FILES) if n in folder.files), None)
        if name:
            meta = self.store.read_json(f"{folder.prefix}/{name}" if folder.prefix else name)
        importing = folder.prefix in busy
        check = {"status": "IMPORTING", "issues": []} if importing else self.check(folder, force)
        weights = [p for p in folder.files if p.endswith(WEIGHTS)]
        return {
            "prefix": folder.prefix,
            "is_model": folder.is_model,
            "size": folder.size,
            "file_count": len(folder.files),
            "weight_files": len(weights),
            "last_modified": folder.last_modified.isoformat() if folder.last_modified else None,
            "source": meta,
            "status": check["status"],
            "issues": check["issues"],
        }

    def forget(self, prefix: str) -> None:
        with self._lock:
            self._cache.pop(prefix, None)
