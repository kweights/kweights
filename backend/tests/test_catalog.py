import json
import struct
from datetime import UTC, datetime

from kweights.catalog import check_folder, group_objects
from kweights.storage import S3Object

NOW = datetime(2026, 11, 24, tzinfo=UTC)


def safetensors(payload_len: int) -> bytes:
    header = json.dumps({"w": {"dtype": "F32", "shape": [payload_len // 4], "data_offsets": [0, payload_len]}}).encode()
    return struct.pack("<Q", len(header)) + header + b"\0" * payload_len


def bucket(blobs: dict[str, bytes]):
    objects = [S3Object(k, len(v), NOW) for k, v in blobs.items()]

    def read(key, rng=None):
        data = blobs[key]
        return data[rng[0]:rng[1] + 1] if rng else data

    return objects, read


def test_grouping_models_and_other_folders():
    objects, _ = bucket({
        "m1/config.json": b"{}", "m1/model.safetensors": b"x", "m1/1_Pooling/config.json": b"{}",
        "junk/file.txt": b"x", "readme.txt": b"x",
    })
    folders = {f.prefix: f for f in group_objects(objects)}
    assert folders["m1"].is_model
    assert set(folders["m1"].files) == {"config.json", "model.safetensors", "1_Pooling/config.json"}
    assert not folders["junk"].is_model
    assert not folders[""].is_model


def test_complete_model_is_ok():
    objects, read = bucket({"m/config.json": b"{}", "m/model.safetensors": safetensors(16), "m/tokenizer.json": b"{}"})
    (folder,) = group_objects(objects)
    assert check_folder(folder, read) == {"status": "OK", "issues": []}


def test_truncated_and_missing_shard_fail():
    full = safetensors(16)
    objects, read = bucket({
        "m/config.json": b"{}",
        "m/model-00001-of-00002.safetensors": full[:-4],
        "m/model.safetensors.index.json": json.dumps({"weight_map": {
            "a": "model-00001-of-00002.safetensors", "b": "model-00002-of-00002.safetensors"}}).encode(),
        "m/tokenizer.json": b"{}",
    })
    (folder,) = group_objects(objects)
    result = check_folder(folder, read)
    assert result["status"] == "FAIL"
    assert any("shards missing" in i for i in result["issues"])
    assert any("truncated" in i for i in result["issues"])


def test_missing_tokenizer_warns():
    objects, read = bucket({"m/config.json": b"{}", "m/model.safetensors": safetensors(8)})
    (folder,) = group_objects(objects)
    assert check_folder(folder, read)["status"] == "WARN"


def test_gguf_folder_is_a_model_and_checked():
    gguf = b"GGUF" + b"\0" * 60
    objects, read = bucket({"g/model-q4_k_m.gguf": gguf, "g/README.md": b"x"})
    (folder,) = group_objects(objects)
    assert folder.is_model
    assert check_folder(folder, read)["status"] == "OK"


def test_gguf_bad_magic_and_missing_split_part_fail():
    objects, read = bucket({
        "g/m-00001-of-00003.gguf": b"GGUF" + b"\0" * 8,
        "g/m-00002-of-00003.gguf": b"XXXX" + b"\0" * 8,
    })
    (folder,) = group_objects(objects)
    issues = check_folder(folder, read)["issues"]
    assert any("not a GGUF" in i for i in issues)
    assert any("split parts missing [3]" in i for i in issues)


def test_several_gguf_models_warn():
    gguf = b"GGUF" + b"\0" * 8
    objects, read = bucket({"g/a-q4_k_m.gguf": gguf, "g/b-q8_0.gguf": gguf})
    (folder,) = group_objects(objects)
    result = check_folder(folder, read)
    assert result["status"] == "WARN" and "MODEL_FILE" in result["issues"][0]


def test_gguf_folder_with_config_json_is_checked_as_gguf():
    # unsloth GGUF repos ship a config.json: no tokenizer files are needed (they are in the GGUF)
    objects, read = bucket({"g/config.json": b"{}", "g/README.md": b"x",
                            "g/gemma-4-E2B-it-Q4_K_M.gguf": b"GGUF" + b"\0" * 60})
    (folder,) = group_objects(objects)
    assert check_folder(folder, read) == {"status": "OK", "issues": [], "format": "gguf"}
