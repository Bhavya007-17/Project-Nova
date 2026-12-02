"""Ollama's model store read from disk (fix F1): fake manifest trees, no server."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from nova.brain import store
from nova.brain.store import Local, resolve

MT = "application/vnd.ollama.image."


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _blob(root: Path, digest: str, data: bytes) -> None:
    path = root / "blobs" / digest.replace(":", "-")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def put_model(root: Path, name: str, *, config: dict | None = None, layers: list[tuple[str, bytes]] | None = None,
              host: str = "registry.ollama.ai", null_layers: bool = False) -> None:
    """A manifest + its blobs as `ollama pull` leaves them. ``layers``: (kind, bytes) in manifest order."""
    repo, _, tag = name.partition(":")
    if "/" not in repo:
        repo = "library/" + repo
    config_bytes = json.dumps(config if config is not None else {}).encode()
    config_digest = _digest(config_bytes)
    _blob(root, config_digest, config_bytes)
    rows = []
    for kind, data in layers or []:
        digest = _digest(data)
        _blob(root, digest, data)
        rows.append({"mediaType": MT + kind, "digest": digest, "size": len(data)})
    manifest = {"schemaVersion": 2, "config": {"digest": config_digest, "size": len(config_bytes)},
                "layers": None if null_layers else rows}
    path = root / "manifests" / host / repo / (tag or "latest")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest))


QWEN35 = {"model_format": "gguf", "model_family": "qwen35", "model_families": ["qwen35"], "model_type": "4.2B",
          "file_type": "Q4_K_M", "renderer": "qwen3.5", "parser": "qwen3.5", "requires": "0.30.0"}


def test_resolves_model_projector_size_and_config(tmp_path):
    # qwen3.5's manifest lists the projector before the model
    put_model(tmp_path, "qwen3.5:4b", config=QWEN35,
              layers=[("projector", b"p" * 7), ("model", b"m" * 11), ("template", b"{{ .Prompt }}"),
                      ("params", b'{"temperature":1}')])
    local = resolve("qwen3.5:4b", root=tmp_path)
    assert isinstance(local, Local)
    assert Path(local.model).read_bytes() == b"m" * 11
    assert Path(local.projector).read_bytes() == b"p" * 7
    assert local.size == 11  # the model layer only: llama-server never loads the projector
    assert (local.family, local.file_type, local.renderer, local.parser) == ("qwen35", "Q4_K_M", "qwen3.5", "qwen3.5")
    assert local.params == {"temperature": 1}
    assert local.thinking


def test_bare_name_is_latest_tag(tmp_path):
    put_model(tmp_path, "llama3", config={"model_family": "llama"}, layers=[("model", b"x")])
    assert resolve("llama3", root=tmp_path) is not None
    assert resolve("llama3:latest", root=tmp_path) is not None


def test_namespaced_name_keeps_its_namespace(tmp_path):
    put_model(tmp_path, "someone/tiny:q4", config={"model_family": "qwen2"}, layers=[("model", b"x")])
    assert resolve("someone/tiny:q4", root=tmp_path) is not None
    assert resolve("tiny:q4", root=tmp_path) is None


def test_host_namespace_model_name(tmp_path):
    put_model(tmp_path, "user/repo:Q4_K_M", config={"model_family": "qwen2"}, layers=[("model", b"x")], host="hf.co")
    assert resolve("hf.co/user/repo:Q4_K_M", root=tmp_path) is not None


def test_bad_names_are_none(tmp_path):
    for name in ("", ":4b", "../../etc:x", "a/b/c/d:1"):
        assert resolve(name, root=tmp_path) is None


def test_missing_model_tag_or_store_is_none(tmp_path):
    assert resolve("qwen3.5:4b", root=tmp_path) is None
    assert resolve("qwen3.5:4b", root=tmp_path / "nowhere") is None
    put_model(tmp_path, "qwen3.5:4b", config=QWEN35, layers=[("model", b"x")])
    assert resolve("qwen3.5:9b", root=tmp_path) is None


def test_cloud_tag_is_none(tmp_path):
    # `ollama pull qwen3.5:397b-cloud` writes a manifest with layers: null and a remote host in the config
    put_model(tmp_path, "qwen3.5:397b-cloud", config={"remote_host": "https://ollama.com:443",
                                                      "remote_model": "qwen3.5:397b"}, null_layers=True)
    assert resolve("qwen3.5:397b-cloud", root=tmp_path) is None


def test_broken_manifest_missing_blob_or_bad_config_is_none(tmp_path):
    put_model(tmp_path, "a:1", config=QWEN35, layers=[("model", b"x")])
    (tmp_path / "manifests/registry.ollama.ai/library/a/1").write_text("{not json")
    assert resolve("a:1", root=tmp_path) is None

    put_model(tmp_path, "b:1", config=QWEN35, layers=[("model", b"gguf of b")])
    (tmp_path / "blobs" / _digest(b"gguf of b").replace(":", "-")).unlink()
    assert resolve("b:1", root=tmp_path) is None  # the GGUF itself is gone

    put_model(tmp_path, "c:1", config=QWEN35, layers=[("template", b"t")])
    assert resolve("c:1", root=tmp_path) is None  # no model layer


def test_unreadable_config_is_none(tmp_path):
    # without the config the dialect is a guess: better ask Ollama (if it answers) than guess
    put_model(tmp_path, "d:1", config=QWEN35, layers=[("model", b"x")])
    config = json.dumps(QWEN35).encode()
    (tmp_path / "blobs" / _digest(config).replace(":", "-")).write_text("{nope")
    assert resolve("d:1", root=tmp_path) is None


def test_ollama_models_env_is_the_root(tmp_path, monkeypatch):
    put_model(tmp_path, "qwen3.5:4b", config=QWEN35, layers=[("model", b"x")])
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path))
    assert store.models_dir() == tmp_path
    assert resolve("qwen3.5:4b") is not None
    monkeypatch.delenv("OLLAMA_MODELS")
    assert store.models_dir() == Path.home() / ".ollama" / "models"


@pytest.mark.parametrize(("parser", "template", "thinking"), [
    ("qwen3.5", "{{ .Prompt }}", True),
    ("gemma4", "", True),
    ("", "{{ if .System }}<|im_start|>system{{ end }}", False),  # qwen2.5: template only, no thinking
    ("", "{{- if .Think }}<think>{{ end }}", True),  # a template that switches thinking (Ollama's own rule)
])
def test_thinking_from_parser_or_template(tmp_path, parser, template, thinking):
    put_model(tmp_path, "m:1", config={"model_family": "qwen3", "parser": parser},
              layers=[("model", b"x"), ("template", template.encode())])
    assert resolve("m:1", root=tmp_path).thinking is thinking
