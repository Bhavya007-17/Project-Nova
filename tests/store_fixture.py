"""Fake Ollama model stores on disk, as `ollama pull` leaves them (fix F1)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

MT = "application/vnd.ollama.image."

QWEN35 = {"model_format": "gguf", "model_family": "qwen35", "model_families": ["qwen35"], "model_type": "4.2B",
          "file_type": "Q4_K_M", "renderer": "qwen3.5", "parser": "qwen3.5", "requires": "0.30.0"}


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def put_blob(root: Path, sha: str, data: bytes) -> None:
    path = root / "blobs" / sha.replace(":", "-")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def put_model(root: Path, name: str, *, config: dict | None = None, layers: list[tuple[str, bytes]] | None = None,
              host: str = "registry.ollama.ai", null_layers: bool = False) -> None:
    """A manifest + its blobs. ``layers``: (kind, bytes) in manifest order."""
    repo, _, tag = name.partition(":")
    if "/" not in repo:
        repo = "library/" + repo
    config_bytes = json.dumps(config if config is not None else {}).encode()
    config_digest = digest(config_bytes)
    put_blob(root, config_digest, config_bytes)
    rows = []
    for kind, data in layers or []:
        sha = digest(data)
        put_blob(root, sha, data)
        rows.append({"mediaType": MT + kind, "digest": sha, "size": len(data)})
    manifest = {"schemaVersion": 2, "config": {"digest": config_digest, "size": len(config_bytes)},
                "layers": None if null_layers else rows}
    path = root / "manifests" / host / repo / (tag or "latest")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest))
