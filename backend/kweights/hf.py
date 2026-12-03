"""Hugging Face: read a model card and download files with resume.

The download logic comes from the first version of this tool, written for one lab:
HTTP Range resume, retries after time-outs, and a size check per file.
The token is passed in per call and never stored.
"""

from __future__ import annotations

import fnmatch
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlparse

import nh3
import requests
from huggingface_hub import HfApi
from huggingface_hub.utils import GatedRepoError, HfHubHTTPError, RepositoryNotFoundError, RevisionNotFoundError
from markdown_it import MarkdownIt

log = logging.getLogger(__name__)

# Set by configure() at start-up (HF_ENDPOINT, CA_BUNDLE): a mirror or proxy of the Hub
# can be used instead of huggingface.co.
HF_HOST = "https://huggingface.co"
VERIFY: bool | str = True


def configure(endpoint: str | None = None, ca_bundle: str | None = None) -> None:
    global HF_HOST, VERIFY
    HF_HOST = (endpoint or "https://huggingface.co").rstrip("/")
    VERIFY = ca_bundle or True


def _hosts() -> set[str]:
    return {"huggingface.co", "www.huggingface.co", urlparse(HF_HOST).netloc}

# Files vLLM does not need: duplicate checkpoints and other runtimes' formats.
SKIP_DIRS = ("original/", "onnx/", "openvino/", "coreml/", "flax_model", "tf_model")
SKIP_SUFFIXES = (".h5", ".msgpack", ".ot", ".onnx", ".onnx_data", ".tflite", ".mlmodel")
WEIGHT_SUFFIXES = (".safetensors", ".bin", ".pt", ".pth", ".gguf")

CONNECT_TIMEOUT = 30
READ_TIMEOUT = 120
CHUNK = 4 * 1024 * 1024
MAX_FAILURES = 20          # consecutive failures without progress before giving up


class HfError(Exception):
    """An error with a message that can be shown to the user as is."""


class AccessDenied(HfError):
    pass


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def parse_model_ref(value: str) -> tuple[str, str]:
    """Return (repo_id, revision) from a repo id or a huggingface.co URL.

    Accepted:  Qwen/Qwen2.5-1.5B-Instruct
               https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct
               https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct/tree/<revision>
    """
    value = (value or "").strip().rstrip("/")
    if not value:
        raise HfError("Enter a Hugging Face model URL or repository id.")

    if not value.startswith(("http://", "https://")):
        parts = value.split("/")
        if len(parts) != 2 or not all(parts):
            raise HfError("A repository id looks like 'organization/model'.")
        return value, "main"

    parsed = urlparse(value)
    if parsed.netloc not in _hosts():
        raise HfError(f"The URL must point to {urlparse(HF_HOST).netloc}.")
    parts = [p for p in parsed.path.split("/") if p]
    if parts and parts[0] in {"datasets", "spaces"}:
        raise HfError("This is a dataset or Space, not a model.")
    if len(parts) < 2:
        raise HfError("Could not find 'organization/model' in the URL.")
    revision = parts[3] if len(parts) >= 4 and parts[2] in {"tree", "blob", "resolve"} else "main"
    return f"{parts[0]}/{parts[1]}", revision


def file_url(repo_id: str, revision: str, filename: str) -> str:
    path = "/".join(quote(p, safe="") for p in filename.split("/"))
    return f"{HF_HOST}/{repo_id}/resolve/{quote(revision, safe='')}/{path}"


def _auth(token: str | None) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


# --------------------------------------------------------------------------
# File selection
# --------------------------------------------------------------------------

# GGUF repositories hold many quantizations of one model: tick only one, in this order.
# Q4_K_M is the usual best size/quality trade-off for CPU serving with llama.cpp.
GGUF_PREFERENCE = ("q4_k_m", "q4_k", "q5_k_m", "q4_k_s", "q6_k", "q8_0", "q4_0", "iq4_xs", "bf16", "f16")


GGUF_EXTRA_SUFFIXES = (".md", ".txt", ".json", "license")


# GGUF files that ship next to a model but are not the model: vision projectors (mmproj-*)
# and multi-token-prediction draft heads (mtp-*) for speculative decoding.
GGUF_HELPER_PREFIXES = ("mmproj", "mtp-")


def is_gguf_weight(path: str) -> bool:
    """A GGUF model file (not a vision projector or MTP draft head)."""
    return path.endswith(".gguf") and not path.rsplit("/", 1)[-1].lower().startswith(GGUF_HELPER_PREFIXES)


def gguf_quant(path: str) -> str | None:
    """The quantization named in a GGUF path (file or folder name), e.g. 'q4_k_m'."""
    low = path.lower()
    for q in GGUF_PREFERENCE:
        if re.search(rf"(^|[^a-z0-9]){re.escape(q)}(?![a-z0-9]|_[a-z0-9])", low):
            return q
    return None


_QUANT_LABEL_RE = re.compile(
    r"(?i)(?:^|[-_.])((?:IQ|Q)\d+(?:_[A-Z0-9]+)*|BF16|F16|F32)(?:-\d{5}-of-\d{5})?\.gguf$")


def gguf_quant_label(path: str) -> str | None:
    """Any quantization name in a GGUF path, for naming folders ('q8_0', 'q4_k_m', 'iq4_nl', ...)."""
    m = _QUANT_LABEL_RE.search(path.rsplit("/", 1)[-1])
    if m:
        return m.group(1).lower()
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    return gguf_quant(folder) if folder else None


def _gguf_selection(keep: list[str], quantization: str | None = None) -> set[str]:
    """One quantization (all its split parts) plus the small non-weight files.

    quantization: the one to take (e.g. "Q4_K_M", any case); default: the first of GGUF_PREFERENCE.
    """
    ggufs = [p for p in keep if is_gguf_weight(p)]
    if quantization:
        wanted = quantization.lower()
        weights = {p for p in ggufs if gguf_quant_label(p) == wanted}
        if not weights:
            available = sorted({gguf_quant_label(p) or "?" for p in ggufs})
            raise HfError(f"No GGUF files with quantization {quantization}. "
                          f"Available: {', '.join(q.upper() for q in available) or 'none'}.")
    else:
        present = {gguf_quant(p) for p in ggufs} - {None}
        chosen = next((q for q in GGUF_PREFERENCE if q in present), None)
        if chosen:
            weights = {p for p in ggufs if gguf_quant(p) == chosen}
        else:                               # unknown naming: take the smallest-named group
            weights = {sorted(ggufs)[0]}
    # Besides the weights, only small descriptive files at the top level: no scripts, keys
    # or extra folders (some GGUF repos ship tooling next to the model).
    others = {p for p in keep if "/" not in p and p.lower().endswith(GGUF_EXTRA_SUFFIXES)}
    return weights | others


def default_selection(paths: list[str], quantization: str | None = None) -> set[str]:
    """Files ticked by default: what the runtime needs, without duplicate weights.

    safetensors repos (vLLM): skip other weight formats.
    GGUF-only repos (llama.cpp): one quantization, see GGUF_PREFERENCE (or the one asked for).
    """
    keep = [p for p in paths
            if not p.startswith(SKIP_DIRS) and not p.endswith(SKIP_SUFFIXES)
            and not any(part.startswith(".") for part in p.split("/"))]   # .gitattributes, .eval_results/
    has_safetensors = any(p.endswith(".safetensors") for p in keep)
    if not has_safetensors and any(is_gguf_weight(p) for p in keep):
        return _gguf_selection(keep, quantization)
    if quantization:
        raise HfError(f"A quantization ({quantization}) was given, but this repository has no GGUF-only model.")
    selected = set()
    for p in keep:
        if has_safetensors and p.endswith((".bin", ".pt", ".pth", ".gguf")):
            continue                       # safetensors copy exists
        if p.endswith(".bin.index.json") and has_safetensors:
            continue
        selected.add(p)
    return selected


def select_files(paths: list[str], quantization: str | None = None,
                 include: list[str] | tuple[str, ...] = (), exclude: list[str] | tuple[str, ...] = ()) -> set[str]:
    """The files to import.

    include: glob patterns (fnmatch, matched against the whole path). When given they replace the
    default selection. exclude: patterns removed afterwards. Raises HfError when nothing is left.
    """
    if include:
        selected = {p for p in paths if any(fnmatch.fnmatchcase(p, pat) for pat in include)}
    else:
        selected = default_selection(paths, quantization)
    if exclude:
        selected = {p for p in selected if not any(fnmatch.fnmatchcase(p, pat) for pat in exclude)}
    if not selected:
        raise HfError("No files are selected: check include, exclude and quantization.")
    return selected


def list_repo(repo_id: str, revision: str, token: str | None) -> tuple[str, list[dict]]:
    """The commit a revision points to, and the repository's files with their sizes."""
    api = HfApi(endpoint=HF_HOST, token=token or False)
    try:
        info = api.model_info(repo_id, revision=revision, files_metadata=True)
    # GatedRepoError is a subclass of RepositoryNotFoundError: catch it first.
    except GatedRepoError:
        raise AccessDenied(f"'{repo_id}' is gated: accept its licence on huggingface.co and use a token.") from None
    except RepositoryNotFoundError:
        raise HfError(f"Model '{repo_id}' not found (or it is private and the token has no access).") from None
    except RevisionNotFoundError:
        raise HfError(f"Revision '{revision}' of '{repo_id}' not found.") from None
    except HfHubHTTPError as exc:
        raise HfError(f"Hugging Face answered: {exc}") from exc
    except requests.RequestException as exc:
        raise HfError(f"Could not reach {HF_HOST}: {exc}") from exc
    files = sorted(({"path": s.rfilename, "size": s.size} for s in (info.siblings or [])), key=lambda f: f["path"])
    return info.sha or revision, files


# --------------------------------------------------------------------------
# Model card
# --------------------------------------------------------------------------

_md = MarkdownIt("commonmark", {"html": True, "linkify": False}).enable("table")


def _render_readme(text: str) -> str:
    # Drop the YAML front matter that model cards start with.
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    html = _md.render(text)
    return nh3.clean(
        html,
        link_rel="noopener noreferrer nofollow",
        set_tag_attribute_values={"a": {"target": "_blank"}},
    )


@dataclass
class TokenStatus:
    provided: bool
    valid: bool | None = None
    user: str | None = None
    can_download: bool | None = None
    message: str = ""


def _check_access(repo_id: str, revision: str, filename: str, token: str | None) -> bool:
    """True if the token (or anonymous access) may download files of the repo."""
    try:
        r = requests.head(
            file_url(repo_id, revision, filename),
            headers=_auth(token),
            allow_redirects=False,
            timeout=(CONNECT_TIMEOUT, 60),
            verify=VERIFY,
        )
    except requests.RequestException as exc:
        log.warning("access check failed: %s", exc)
        return False
    return r.status_code < 400


def get_model_card(model_ref: str, token: str | None) -> dict:
    """Everything the import page shows about a model."""
    repo_id, revision = parse_model_ref(model_ref)
    api = HfApi(endpoint=HF_HOST, token=token or False)

    status = TokenStatus(provided=bool(token))
    if token:
        try:
            who = api.whoami(token=token)
            status.valid, status.user = True, who.get("name")
        except Exception:
            status.valid = False
            status.message = "Hugging Face did not accept this token."

    try:
        info = api.model_info(repo_id, revision=revision, files_metadata=True)
    # GatedRepoError is a subclass of RepositoryNotFoundError: catch it first.
    except GatedRepoError:
        raise AccessDenied(f"'{repo_id}' is gated: accept its licence on huggingface.co and use a token.") from None
    except RepositoryNotFoundError:
        raise HfError(f"Model '{repo_id}' not found (or it is private and the token has no access).") from None
    except HfHubHTTPError as exc:
        raise HfError(f"Hugging Face answered: {exc}") from exc
    except requests.RequestException as exc:
        raise HfError(f"Could not reach {HF_HOST}: {exc}") from exc

    files = [{"path": s.rfilename, "size": s.size} for s in (info.siblings or [])]
    files.sort(key=lambda f: f["path"])
    selected = default_selection([f["path"] for f in files])
    for f in files:
        f["selected"] = f["path"] in selected
        f["weight"] = f["path"].endswith(WEIGHT_SUFFIXES)
        f["quant"] = gguf_quant_label(f["path"]) if is_gguf_weight(f["path"]) else None

    gated = info.gated or False
    probe = "config.json" if any(f["path"] == "config.json" for f in files) else (files[0]["path"] if files else None)
    if probe:
        status.can_download = _check_access(repo_id, revision, probe, token if status.valid is not False else None)
        if not status.can_download:
            status.message = (
                "This model is gated: accept its licence on huggingface.co with the account of the token."
                if gated else "Hugging Face refused the download."
            )

    readme_html = ""
    if any(f["path"].lower() == "readme.md" for f in files):
        try:
            r = requests.get(file_url(repo_id, revision, "README.md"), headers=_auth(token),
                             timeout=(CONNECT_TIMEOUT, 60), verify=VERIFY)
            if r.ok:
                readme_html = _render_readme(r.text[:400_000])
        except requests.RequestException:
            pass

    params = None
    if getattr(info, "safetensors", None) is not None:
        params = getattr(info.safetensors, "total", None)

    card = info.card_data.to_dict() if getattr(info, "card_data", None) else {}
    return {
        "repo_id": repo_id,
        "revision": revision,
        "sha": info.sha,
        "url": f"{HF_HOST}/{repo_id}",
        "author": info.author or repo_id.split("/")[0],
        "pipeline_tag": info.pipeline_tag,
        "library": info.library_name,
        "license": card.get("license") or next(
            (t.split(":", 1)[1] for t in (info.tags or []) if t.startswith("license:")), None),
        "languages": card.get("language"),
        "base_model": card.get("base_model"),
        "tags": [t for t in (info.tags or []) if ":" not in t][:20],
        "gated": gated,
        "private": bool(info.private),
        "downloads": info.downloads,
        "likes": info.likes,
        "last_modified": info.last_modified.isoformat() if info.last_modified else None,
        "parameters": params,
        "files": files,
        "gguf": not any(f["path"].endswith(".safetensors") for f in files) and any(f["quant"] for f in files),
        "token": status.__dict__,
        "readme_html": readme_html,
    }


# --------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------

def download_file(
    repo_id: str,
    revision: str,
    filename: str,
    dest: Path,
    expected_size: int | None,
    token: str | None,
    on_progress: Callable[[int], None],
    should_stop: Callable[[], bool],
) -> int:
    """Download one file to dest, resuming a previous partial download.

    on_progress receives the number of bytes on disk so far. Returns the final size.
    Raises Cancelled, AccessDenied or HfError.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    url = file_url(repo_id, revision, filename)
    failures = 0
    session = requests.Session()
    session.verify = VERIFY

    while True:
        if should_stop():
            raise Cancelled()
        have = part.stat().st_size if part.exists() else 0
        if expected_size is not None:
            if have == expected_size:
                break
            if have > expected_size:
                part.unlink()
                have = 0
        on_progress(have)

        headers = _auth(token)
        if have:
            headers["Range"] = f"bytes={have}-"
        before = have
        try:
            # Authorization is dropped by requests when the redirect goes to the CDN host.
            with session.get(url, headers=headers, stream=True, allow_redirects=True,
                             timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)) as r:
                if r.status_code in (401, 403):
                    raise AccessDenied(f"Hugging Face refused {filename} (HTTP {r.status_code}): "
                                       "check the token and that the licence was accepted.")
                if r.status_code == 404:
                    raise HfError(f"{filename} not found on Hugging Face.")
                if r.status_code == 416:
                    # Range starts past the end: the partial file is already complete or wrong.
                    if expected_size is None:
                        break
                    part.unlink(missing_ok=True)
                    continue
                r.raise_for_status()

                mode = "ab" if have and r.status_code == 206 else "wb"
                if mode == "wb":
                    have = 0
                with open(part, mode) as fh:
                    for chunk in r.iter_content(CHUNK):
                        if should_stop():
                            raise Cancelled()
                        if chunk:
                            fh.write(chunk)
                            have += len(chunk)
                            on_progress(have)
            if expected_size is None:
                break                       # unknown size: one complete response is enough
            # Otherwise loop: the size check at the top decides whether we are done.
            if have > before:
                failures = 0
            else:
                failures += 1
        except (requests.ConnectionError, requests.Timeout,
                requests.exceptions.ChunkedEncodingError) as exc:
            failures = 0 if (part.exists() and part.stat().st_size > before) else failures + 1
            log.warning("download of %s interrupted (%s), retry %d", filename, exc, failures)
        except requests.HTTPError as exc:
            failures += 1
            log.warning("download of %s: %s, retry %d", filename, exc, failures)

        if failures >= MAX_FAILURES:
            raise HfError(f"Giving up on {filename} after {MAX_FAILURES} failed attempts.")
        if failures:
            _sleep(min(60, 2 ** failures), should_stop)

    part.replace(dest)
    return dest.stat().st_size


def _sleep(seconds: float, should_stop: Callable[[], bool]) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if should_stop():
            raise Cancelled()
        time.sleep(0.5)
