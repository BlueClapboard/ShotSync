"""The texts of the Qt interface in the language of the window: written in English in the code, translated
with ``locale/ui.<language>.json`` (the texts of the interface, taken over from the web page) and, for the
messages of the program itself (progress, errors), ``locale/<language>.json``."""

from __future__ import annotations

import json
import re
from pathlib import Path

LANGUAGES = ("en", "es")
_LOCALE = Path(__file__).resolve().parents[1] / "locale"
_texts: dict = {}
_language = "en"


def set_language(language: str) -> None:
    """The language of the interface ("en" or "es"; anything else: English)."""
    global _texts, _language
    _language = language if language in LANGUAGES else "en"
    _texts = {}
    if _language == "en":
        return
    for name in (f"{_language}.json", f"ui.{_language}.json"):  # (the interface's own texts win)
        try:
            _texts.update(json.loads((_LOCALE / name).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass


def language() -> str:
    return _language


def T(text: str, *args) -> str:
    """``text`` in the language of the interface; {0}, {1}... replaced by ``args``, as the page did."""
    t = _texts.get(text, text)
    if not args:
        return t
    return re.sub(r"\{(\d+)\}", lambda m: str(args[int(m.group(1))]) if int(m.group(1)) < len(args) else m.group(0), t)
