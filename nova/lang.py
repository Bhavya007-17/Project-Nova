"""Per-language word lists (rule 10): acknowledgements and fillers live in config/lang/<code>.yaml, not in code.

``words(section, key)`` and ``phrases(section, key)`` read the file once. Nova works without it (empty lists);
a broken file is reported once in the log and treated the same way.
"""

from __future__ import annotations

import logging
from functools import lru_cache

import yaml

from . import paths

_log = logging.getLogger(__name__)

LANG_DIR = paths.CONFIG / "lang"
DEFAULT = "en"


@lru_cache(maxsize=8)
def table(lang: str = DEFAULT) -> dict:
    path = LANG_DIR / f"{lang}.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}
    except (OSError, yaml.YAMLError) as error:
        _log.warning("%s: %s; using no %s word lists", path.name, error, lang)
        return {}
    return data if isinstance(data, dict) else {}


def phrases(section: str, key: str, lang: str = DEFAULT) -> tuple[str, ...]:
    """The phrases under ``section.key``, in file order, as normalized strings."""
    values = (table(lang).get(section) or {}).get(key) or ()
    bad = [v for v in values if not isinstance(v, str)]
    if bad:  # YAML reads unquoted yes / no / on / off as booleans: say so instead of matching "true"
        _log.warning("config/lang/%s.yaml %s.%s: quote %r (YAML read it as %s)", lang, section, key, bad[0],
                     type(bad[0]).__name__)
    return tuple(" ".join(v.lower().split()) for v in values if isinstance(v, str))


def words(section: str, key: str, lang: str = DEFAULT) -> frozenset[str]:
    return frozenset(phrases(section, key, lang))
