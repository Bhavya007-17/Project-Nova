"""Where Nova keeps things (SPEC §17). Everything lives in the repo checkout."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
SETTINGS = CONFIG / "settings.local.yaml"  # his settings: git-ignored, made from the shipped copy on first run
SHIPPED_SETTINGS = CONFIG / "settings.yaml"  # the defaults as shipped: equal to config.DEFAULT_YAML (a test checks)
VOCAB = CONFIG / "vocab.yaml"
ALIASES = CONFIG / "aliases.yaml"
NUMBERS = CONFIG / "numbers.yaml"  # spoken number words, matched as digits in names (nova/spoken.py)
ICON_WORDS = CONFIG / "icon_words.yaml"  # toggle state words + icon look -> control name words (nova/actions/marks.py)
DATA = ROOT / "data"
CATALOG_CACHE = DATA / "catalog.json"
CHROME_BRIDGE = DATA / "chrome-bridge.json"  # the extension's pipe name + key (nova chrome --install)
DICTATION_HISTORY = DATA / "dictation_history.jsonl"  # the last 50 dictations (SPEC §11)
LOGS = ROOT / "logs"
MODELS = ROOT / "models"
RECORDINGS = ROOT / "fixtures" / "voicebar-recordings"
