"""Translation of the messages shown to the user.

The texts are written in English in the code; ``_t(text)`` returns them in the selected language, using the
catalogues in ``locale/<language>.json`` (English text -> translated text). The language is chosen with
``set_language()`` (``--lang`` option) or the ``SHOTSYNC_LANG`` environment variable; English by default.
"""

import json
import os
import sys
from pathlib import Path

_CATALOGUE: dict = {}
LANGUAGES = ("en", "es")


def set_language(language: str) -> None:
    """Loads the catalogue of ``language`` ("en" or "es"). Unknown languages fall back to English."""
    global _CATALOGUE
    _CATALOGUE = {}
    if language and language != "en":
        path = Path(__file__).with_name("locale") / f"{language}.json"
        try:
            _CATALOGUE = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _CATALOGUE = {}


def _t(text: str) -> str:
    """``text`` in the selected language (or unchanged if there is no translation)."""
    return _CATALOGUE.get(text, text)


def _language_from_command_line(argv) -> str:
    """Value of ``--lang`` in the command line, if present. It is read when the package is imported, before
    the modules that translate texts at import time (option help, codec descriptions...) are loaded."""
    for i, arg in enumerate(argv):
        if arg == "--lang" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--lang="):
            return arg.split("=", 1)[1]
    return ""


set_language(_language_from_command_line(sys.argv[1:]) or os.environ.get("SHOTSYNC_LANG", "en"))
