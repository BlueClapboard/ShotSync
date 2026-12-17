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


_patterns: list = []
_patterns_for = [None]


def program_text(text: str) -> str:
    """A line of the program (it always writes in English) in the language of the interface, also those with
    values in them ("Reading the source: {0} %"), as the page translated the progress labels."""
    t = str(text or "").strip()
    if t in _texts:
        return _texts[t].strip()
    if _patterns_for[0] is not _texts:  # the patterns of the texts with {0}, {1}... (made once per language)
        _patterns.clear()
        for k, v in _texts.items():
            if not re.search(r"\{\d+(:[^}]*)?\}", k):
                continue
            order = []

            def hole(m):
                order.append(int(m.group(1)))
                return "(.+?)"

            body = re.sub(r"\\\{(\d+)(?::[^}]*)?\\\}", hole, re.escape(k.strip()))
            _patterns.append((re.compile("^" + body + "$"), order, v.strip()))
        _patterns_for[0] = _texts
    for rx, order, out in _patterns:
        m = rx.match(t)
        if m:
            vals = {n: m.group(i + 1) for i, n in enumerate(order)}
            return re.sub(r"\{(\d+)(?::[^}]*)?\}", lambda x: vals.get(int(x.group(1)), x.group(0)), out)
    return t
