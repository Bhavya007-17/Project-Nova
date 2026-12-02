"""Runs one checkout's intent eval in its own process, for `nova eval --compare` (and `nova eval --tier0`).

Usage (internal): ``python -I eval_child.py ROOT CATALOG ALIASES OUT [--tier0] [--sessions]``

``ROOT`` is the checkout whose ``nova`` package and eval files are scored; it may be an older ref that has none of
the newer eval options, so this file only uses what has long existed there: ``nova.evals.load_cases`` /
``run_case``, ``nova.brain.router.Router`` and the catalog helpers. ``CATALOG`` (docs/eval/catalog.yaml) and
``ALIASES`` come from the *newer* checkout, so both sides see the same screen. Off Windows the Win32 stand-ins are
loaded from this file's own folder (an older ref may not have them). Writes one JSON object per row to ``OUT``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path


def row_id(group: str, text: str) -> str:
    """Stable across refs and file layouts: the row's group and its normalized words."""
    words = " ".join(re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", "")))
    return hashlib.sha1(f"{group}:{words}".encode()).hexdigest()[:12]


def _install_stubs() -> None:
    spec = importlib.util.spec_from_file_location("_nova_offwindows", Path(__file__).with_name("offwindows.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.install()


def main(argv: list[str]) -> int:
    root, catalog_file, aliases_file, out = (Path(a) for a in argv[:4])
    tier0 = "--tier0" in argv
    if sys.platform != "win32":
        _install_stubs()
    sys.path.insert(0, str(root))
    import yaml

    from nova.actions.catalog import Catalog, apps_from_rows, parse_aliases
    from nova.brain.router import Router
    from nova.evals import load_cases, run_case

    rows = yaml.safe_load(catalog_file.read_text(encoding="utf-8"))["rows"]
    catalog = Catalog(apps_from_rows(rows), parse_aliases(aliases_file.read_text(encoding="utf-8")))
    if "--sessions" in argv:
        return _sessions(catalog, out)
    if not tier0:
        from nova.say import brain_parts

        class _Store:
            def current(self):
                return catalog

        router, tier1 = brain_parts(_Store())
        tier1.warm(tier1.governor.choose(fresh=True))
    else:
        router = Router(None)
    with out.open("w", encoding="utf-8") as sink:
        for case in load_cases(catalog):
            item = run_case(router, case, catalog)
            record = dict(item.__dict__)
            record["id"] = row_id(case.group, case.text)
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
    return 0


def _sessions(catalog, out: Path) -> int:
    """The talk sessions, Tier 0 only (clauses -> machine -> gate -> Tier 0), one JSON object per line."""
    from nova.brain.router import Router
    from nova.session_eval import _env_parts, _line_json, handle_runner, load_sessions, run_session

    wake, resolver = _env_parts(catalog)
    runner = handle_runner(Router(None), catalog)
    with out.open("w", encoding="utf-8") as sink:
        for session in load_sessions(catalog):
            for result in run_session(session, runner, catalog, wake=wake, resolver=resolver):
                record = _line_json(result)
                record["id"] = f"{session.name}#{result.index + 1}"
                record["group"] = "session"
                record["ok"] = bool(result.right == result.units and not result.quiet_actions)
                record["text"] = result.say
                record["got"] = " | ".join(f"{g['tier']}:{g['shown']}" for g in record["got"])
                sink.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
