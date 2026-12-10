"""Ollama's model store, read straight from disk (fix F1): which GGUF a model is and what kind of model it is,
without asking a running Ollama.

Layout (Ollama 0.30, checked 2026-12-01 against ``/api/show`` for every model on the reference laptop):
- ``<root>/manifests/<host>/<namespace>/<model>/<tag>``: JSON with a ``config`` digest and ``layers`` (mediaType
  ``application/vnd.ollama.image.{model,projector,template,params,license,system,draft}``, digest, size). The order
  isn't fixed: qwen3.5 lists the projector before the model. A cloud tag's ``layers`` is null.
- ``<root>/blobs/sha256-<hex>``: every layer and the config. The config holds ``model_family``, ``file_type`` and,
  on newer models, the ``renderer`` / ``parser`` Ollama formats them with.
- ``<root>`` = ``OLLAMA_MODELS`` or ``~/.ollama/models``. Bare names are ``registry.ollama.ai/library/<model>``;
  no tag = ``latest``.

Pure file reads, no HTTP. Anything missing or unreadable = None: then Ollama is asked, if it answers.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_MT = "application/vnd.ollama.image."
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# Parsers Ollama runs a thinking model's output through (seen with capabilities ["thinking", ...] in /api/show).
# Older models say it in their template instead ({{ .Think }}), which Ollama checks the same way.
THINKING_PARSERS = frozenset({"qwen3.5", "gemma4"})


@dataclass(frozen=True)
class Local:
    """One pulled model as its files say."""

    name: str
    model: str  # the GGUF llama-server opens
    projector: str | None  # the vision projector (loaded with the GPU model when llm.vision is on, fix F6)
    size: int  # bytes of the model layer: what goes on the GPU, without the projector
    family: str  # = /api/show details.family
    file_type: str  # quantization, e.g. Q4_K_M
    renderer: str = ""
    parser: str = ""
    thinking: bool = False  # = "thinking" in /api/show capabilities
    params: Mapping[str, Any] = field(default_factory=dict)
    projector_size: int = 0  # bytes of the projector (0 = none)


def models_dir() -> Path:
    """Where Ollama keeps its models."""
    env = os.environ.get("OLLAMA_MODELS", "").strip()
    return Path(env) if env else Path.home() / ".ollama" / "models"


def manifest_path(name: str, base: Path) -> Path | None:
    """``qwen3.5:4b`` -> its manifest file (None for a name Ollama wouldn't accept)."""
    repo, _, tag = name.partition(":")
    parts = repo.split("/")
    if len(parts) == 1:
        parts = ["registry.ollama.ai", "library", *parts]
    elif len(parts) == 2:
        parts = ["registry.ollama.ai", *parts]
    tag = tag or "latest"
    if len(parts) != 3 or not all(_PART.fullmatch(p) for p in (*parts, tag)) or ".." in (*parts, tag):
        return None
    return base.joinpath("manifests", *parts, tag)


def _blob(base: Path, digest: Any) -> Path | None:
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        return None
    return base / "blobs" / digest.replace(":", "-")


def _json(path: Path | None) -> Any:
    if path is None:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def resolve(name: str, *, root: Path | None = None) -> Local | None:  # noqa: PLR0911 - one exit per missing piece
    """The model's files and kind from the store; None when the store doesn't have all of it (not pulled, a cloud
    tag, a file gone, a config Nova can't read)."""
    base = root if root is not None else models_dir()
    path = manifest_path(name, base)
    manifest = _json(path)
    if not isinstance(manifest, Mapping):
        return None
    layers = manifest.get("layers")
    config = _json(_blob(base, (manifest.get("config") or {}).get("digest")))
    if not isinstance(layers, list) or not isinstance(config, Mapping) or config.get("remote_host"):
        return None
    first: dict[str, Mapping[str, Any]] = {}
    for layer in layers:
        if isinstance(layer, Mapping) and isinstance(layer.get("mediaType"), str):
            first.setdefault(layer["mediaType"].removeprefix(_MT), layer)
    model = _blob(base, first.get("model", {}).get("digest"))
    if model is None or not model.is_file():
        return None
    projector = _blob(base, first.get("projector", {}).get("digest"))
    template = _text(_blob(base, first.get("template", {}).get("digest")))
    params = _json(_blob(base, first.get("params", {}).get("digest")))
    parser = str(config.get("parser") or "")
    size = first["model"].get("size")
    has_projector = projector is not None and projector.is_file()
    projector_size = first["projector"].get("size") if has_projector else 0
    return Local(
        name=name,
        model=str(model),
        projector=str(projector) if has_projector else None,
        size=size if isinstance(size, int) and size > 0 else model.stat().st_size,
        family=str(config.get("model_family") or ""),
        file_type=str(config.get("file_type") or ""),
        renderer=str(config.get("renderer") or ""),
        parser=parser,
        thinking=parser in THINKING_PARSERS or ".Think" in template,
        params=params if isinstance(params, Mapping) else {},
        projector_size=projector_size if isinstance(projector_size, int) and projector_size > 0
        else (projector.stat().st_size if has_projector and projector is not None else 0),
    )


def _text(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
