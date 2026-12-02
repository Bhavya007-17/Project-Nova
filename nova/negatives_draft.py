"""`nova eval --draft-negatives N --model M`: draft chatter lines for the negatives set with a local model.

Rule 1: only a local open-weight model through Ollama, and not the planner's family (``qwen`` is refused, so the
drafts don't share the planner's blind spots). Categories come from docs/eval/negatives_seed.yaml. Every draft is
deduped against the eval rows, the Tier 1 prompt and each other (normalized), then written to
docs/eval/negatives.candidates.yaml with the model, date and category. Nothing enters the eval until a person moves
it into negatives.yaml and runs `scripts/eval_layout.py splits`.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import yaml

from . import paths

EVAL = paths.ROOT / "docs" / "eval"
SEED = EVAL / "negatives_seed.yaml"
CANDIDATES = EVAL / "negatives.candidates.yaml"
SCHEMA = {"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "string"}}},
          "required": ["lines"]}
_PROMPT = (
    "Write {n} different things a person might say out loud in this situation: {what}.\n"
    "Each line is one natural spoken sentence or fragment, 2 to 16 words, lowercase, no quotes, no numbering. "
    "Vary the topics and wording. Do not write commands or requests to a computer or voice assistant."
)


def norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", "")))


def refuse_planner_family(model: str) -> None:
    if "qwen" in model.lower():
        raise ValueError(f"{model}: drafts must come from a different model family than the planner (Qwen); "
                         "try llama3.2:3b or gemma3:4b")


def ollama_generate(url: str, model: str, prompt: str, *, seed: int, timeout: float = 300.0) -> list[str]:
    body = {"model": model, "prompt": prompt, "stream": False, "format": SCHEMA,
            "options": {"temperature": 0.9, "seed": seed, "num_predict": 1200}}
    request = urllib.request.Request(url.rstrip("/") + "/api/generate", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 - the local Ollama URL
        data = json.loads(reply.read())
    lines = json.loads(data.get("response") or "{}").get("lines") or []
    return [str(line) for line in lines if isinstance(line, str)]


def dedupe(drafts: Iterable[tuple[str, str]], known: Iterable[str], prompt_text: str) -> list[tuple[str, str]]:
    """(category, line) drafts minus anything matching a known sentence, found in the Tier 1 prompt, or repeated."""
    seen = {norm(k) for k in known}
    haystack = f" {norm(prompt_text)} "
    kept = []
    for category, line in drafts:
        key = norm(line)
        if not key or key in seen or (len(key.split()) >= 3 and f" {key} " in haystack):
            continue
        seen.add(key)
        kept.append((category, " ".join(line.split())))
    return kept


def draft(count: int, model: str, *, url: str, known: Sequence[str], prompt_text: str,
          generate: Callable[..., list[str]] = ollama_generate, seed: int = 1) -> list[tuple[str, str]]:
    refuse_planner_family(model)
    categories = (yaml.safe_load(SEED.read_text(encoding="utf-8")) or {}).get("categories") or {}
    if not categories:
        raise ValueError(f"no categories in {SEED}")
    per = max(1, -(-count // len(categories)))
    drafts: list[tuple[str, str]] = []
    for i, (name, what) in enumerate(categories.items()):
        lines = generate(url, model, _PROMPT.format(n=per + 2, what=what), seed=seed + i)
        drafts.extend((name, line) for line in lines)
    return dedupe(drafts, known, prompt_text)[:count]


def write_candidates(kept: Sequence[tuple[str, str]], model: str, path: Path = CANDIDATES) -> None:
    header = (f"# Drafted {dt.date.today().isoformat()} by {model} (local, Ollama) with `nova eval --draft-negatives`.\n"
              "# Review: move the lines that are real chatter into negatives.yaml, then\n"
              "# `uv run python scripts/eval_layout.py splits`. This file is not part of the eval.\n")
    with path.open("w", encoding="utf-8") as out:
        out.write(header)
        yaml.safe_dump({"model": model, "candidates": [{"say": line, "kind": category} for category, line in kept]},
                       out, sort_keys=False, allow_unicode=True, width=120)


def main(count: int, model: str) -> int:
    from . import offwindows

    offwindows.install()
    from .brain import prompt
    from .config import ConfigStore
    from .eval_compare import CATALOG
    from .evals import load_cases
    from .actions.catalog import Catalog, apps_from_rows, parse_aliases

    rows = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))["rows"]
    catalog = Catalog(apps_from_rows(rows), parse_aliases(paths.ALIASES.read_text(encoding="utf-8")))
    known = [c.text for c in load_cases(catalog)]  # each run replaces negatives.candidates.yaml
    prompt_text = " ".join(m["content"] for m in prompt.prefix(catalog.aliases))
    url = ConfigStore(paths.SETTINGS).load().ollama.url
    try:
        kept = draft(count, model, url=url, known=known, prompt_text=prompt_text)
    except (OSError, ValueError) as error:
        print(f"Can't draft negatives: {error}")
        return 1
    write_candidates(kept, model)
    print(f"{len(kept)} candidates from {model} in {CANDIDATES.relative_to(paths.ROOT)} — review before using any.")
    return 0
