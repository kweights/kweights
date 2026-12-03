import pytest

from kweights import hf
from kweights.hf import HfError, default_selection, file_url, parse_model_ref
from kweights.util import check_prefix, default_prefix


@pytest.mark.parametrize("value, expected", [
    ("Qwen/Qwen2.5-0.5B-Instruct", ("Qwen/Qwen2.5-0.5B-Instruct", "main")),
    ("https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct", ("Qwen/Qwen2.5-0.5B-Instruct", "main")),
    ("https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/", ("Qwen/Qwen2.5-0.5B-Instruct", "main")),
    ("https://huggingface.co/meta-llama/Llama-3.1-8B/tree/v1.0", ("meta-llama/Llama-3.1-8B", "v1.0")),
    ("https://huggingface.co/org/model/blob/dev/config.json", ("org/model", "dev")),
])
def test_parse_ok(value, expected):
    assert parse_model_ref(value) == expected


@pytest.mark.parametrize("value", ["", "justname", "a/b/c", "https://example.com/a/b",
                                   "https://huggingface.co/datasets/x/y", "https://huggingface.co/onlyorg"])
def test_parse_rejects(value):
    with pytest.raises(HfError):
        parse_model_ref(value)


def test_file_url_encodes_parts():
    assert file_url("o/m", "main", "sub dir/a+b.json") == \
        "https://huggingface.co/o/m/resolve/main/sub%20dir/a%2Bb.json"


def test_default_selection_prefers_safetensors():
    paths = ["config.json", "model.safetensors", "pytorch_model.bin", "original/consolidated.pth",
             "onnx/model.onnx", "tokenizer.json", "flax_model.msgpack", "README.md", ".gitattributes",
             ".eval_results/ArguAna.yaml"]
    assert default_selection(paths) == {"config.json", "model.safetensors", "tokenizer.json", "README.md"}


def test_default_selection_keeps_bin_without_safetensors():
    assert "pytorch_model.bin" in default_selection(["config.json", "pytorch_model.bin"])


def test_prefix_rules():
    assert default_prefix("Qwen/Qwen2.5-1.5B-Instruct") == "qwen2.5-1.5b-instruct"
    assert check_prefix(" qwen2.5/ ") == "qwen2.5"
    assert check_prefix("/team-a/llm/qwen2.5/") == "team-a/llm/qwen2.5"      # nested, up to 4 levels
    for bad in ["", "A", "../x", "a/../b", "-x", "a//b", "a/b/c/d/e", "a/B"]:
        with pytest.raises(ValueError):
            check_prefix(bad)


def test_gguf_repo_picks_one_quantization():
    paths = ["README.md", "qwen-q2_k.gguf", "qwen-q4_k_m.gguf", "qwen-q8_0.gguf", "qwen-f16.gguf",
             "mmproj-qwen-f16.gguf", ".gitattributes"]
    assert default_selection(paths) == {"README.md", "qwen-q4_k_m.gguf"}


def test_gguf_split_parts_and_folders():
    paths = ["Q4_K_M/model-Q4_K_M-00001-of-00002.gguf", "Q4_K_M/model-Q4_K_M-00002-of-00002.gguf",
             "Q8_0/model-Q8_0-00001-of-00003.gguf", "Q8_0/model-Q8_0-00002-of-00003.gguf"]
    assert default_selection(paths) == {"Q4_K_M/model-Q4_K_M-00001-of-00002.gguf",
                                        "Q4_K_M/model-Q4_K_M-00002-of-00002.gguf"}


def test_gguf_fallback_when_no_known_quant():
    assert default_selection(["b-custom.gguf", "a-custom.gguf"]) == {"a-custom.gguf"}


def test_safetensors_repo_still_skips_gguf():
    assert "model.gguf" not in default_selection(["config.json", "model.safetensors", "model.gguf"])


def test_gguf_q4_k_without_suffix_and_no_tooling():
    paths = ["README.md", "LICENSE", "m-ggml-model-Q2_K.gguf", "m-ggml-model-Q4_K.gguf", "m-ggml-model-Q6_K.gguf",
             "m-ggml-model-Q8_0.gguf", "mmproj-model-f16.gguf",
             "patch-unsloth/patch-dec.py", "patch-unsloth/patch-all/x.gguf.key", "patch-unsloth/README-patch.md"]
    assert default_selection(paths) == {"README.md", "LICENSE", "m-ggml-model-Q4_K.gguf"}


def test_gguf_q4_k_m_still_preferred_over_q4_k_s():
    paths = ["m-Q4_K_S.gguf", "m-Q4_K_M.gguf", "m-Q4_K_P.gguf"]
    assert default_selection(paths) == {"m-Q4_K_M.gguf"}


def test_gguf_mtp_draft_head_is_not_the_model():
    paths = ["gemma-4-E2B-it-Q8_0.gguf", "mtp-gemma-4-E2B-it-Q8_0.gguf", "mmproj-gemma-4-E2B-it-Q8_0.gguf",
             "MTP/mtp-gemma-4-E2B-it-BF16.gguf"]
    assert default_selection(paths) == {"gemma-4-E2B-it-Q8_0.gguf"}


@pytest.mark.parametrize("path, quant", [
    ("Qwen3.5-2B-Q8_0.gguf", "q8_0"),
    ("Qwen3.5-2B-Q4_K_M.gguf", "q4_k_m"),
    ("Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-IQ4_NL.gguf", "iq4_nl"),
    ("Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q8_K_P.gguf", "q8_k_p"),
    ("Huihui-Qwen3.6-35B-A3B-abliterated-ggml-model-Q4_K.gguf", "q4_k"),
    ("gemma-4-E2B-it-BF16.gguf", "bf16"),
    ("m-Q4_K_M-00001-of-00002.gguf", "q4_k_m"),
    ("Q6_K/model-00001-of-00002.gguf", "q6_k"),
    ("custom.gguf", None),
])
def test_gguf_quant_label(path, quant):
    from kweights.hf import gguf_quant_label
    assert gguf_quant_label(path) == quant


def test_gguf_prefix_per_quant():
    from kweights.util import gguf_prefix
    assert gguf_prefix("unsloth/Qwen3.5-2B-GGUF", "q8_0") == "qwen3.5-2b-gguf-q8_0"
    assert gguf_prefix("unsloth/Qwen3.5-2B-GGUF", None) == "qwen3.5-2b-gguf"


# ---- gated models: GatedRepoError is a subclass of RepositoryNotFoundError ----

class _GatedApi:
    def __init__(self, *args, **kwargs):
        pass

    def model_info(self, *args, **kwargs):
        import httpx
        from huggingface_hub.utils import GatedRepoError
        response = httpx.Response(401, request=httpx.Request("GET", "https://huggingface.co/api/models/x"))
        raise GatedRepoError("gated", response=response)


@pytest.mark.parametrize("call", [
    lambda: hf.get_model_card("meta-llama/Llama-3.2-1B", None),
    lambda: hf.list_repo("meta-llama/Llama-3.2-1B", "main", None),
])
def test_gated_model_says_gated_not_missing(monkeypatch, call):
    monkeypatch.setattr(hf, "HfApi", _GatedApi)
    with pytest.raises(hf.AccessDenied, match="gated"):
        call()


def test_explicit_quantization_and_patterns():
    paths = ["README.md", "m-Q4_K_M.gguf", "m-Q8_0.gguf", "mmproj-f16.gguf", "tool.py"]
    assert hf.select_files(paths) == {"README.md", "m-Q4_K_M.gguf"}
    assert hf.select_files(paths, "Q8_0") == {"README.md", "m-Q8_0.gguf"}
    assert hf.select_files(paths, include=["*.gguf"], exclude=["mmproj-*"]) == {"m-Q4_K_M.gguf", "m-Q8_0.gguf"}
    with pytest.raises(HfError, match="no GGUF-only model"):
        hf.select_files(["config.json", "model.safetensors"], "Q4_K_M")
