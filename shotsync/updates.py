"""New versions of ShotSync on GitHub: which release is newer than this one (the program window asks GitHub at
most once a day, see ui/analysis/updating.py; nothing but that question leaves the computer).

A test version (2.0.0b1, tag v2.0.0-beta.1) hears of test versions and of final ones; a final version only of
final ones. On Windows, the copy installed with the installer (the file 'shotsync-install.ini' that it leaves
in the program folder) can download the new installer and run it; the others open the page of the release."""

from __future__ import annotations

import os
import re
import sys

REPO = "BlueClapboard/ShotSync"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
PAGE = f"https://github.com/{REPO}/releases"
SETUP_ASSET = "ShotSync-Windows-Setup.exe"
DAY = 24 * 3600
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # (the folder of the program)
INSTALL_MARK = os.path.join(ROOT, "shotsync-install.ini")

_PRE = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2, "c": 2}
_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:[-.]?(alpha|beta|rc|a|b|c)[-.]?(\d*))?$", re.IGNORECASE)


def parse(v: str):
    """'2.0.0b1', 'v2.0.0-beta.1', '2.1' → a key that sorts the versions (None if it is not a version)."""
    m = _RE.match(str(v or "").strip())
    if not m:
        return None
    nums = [int(x) for x in m.group(1).split(".")]
    nums += [0] * (3 - len(nums))
    pre = (_PRE[m.group(2).lower()], int(m.group(3) or 0)) if m.group(2) else (3, 0)  # (final after its tests)
    return (tuple(nums), pre)


def is_test(v: str) -> bool:
    k = parse(v)
    return bool(k) and k[1][0] < 3


def pick(releases: list, current: str):
    """The newest release newer than ``current`` (test versions only for a test version), or None:
    {"version", "url", "setup", "notes"}."""
    now = parse(current)
    if now is None:
        return None
    best = None
    for r in releases or []:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        tag = str(r.get("tag_name") or "")
        k = parse(tag)
        if k is None or k <= now or (k[1][0] < 3 and not is_test(current)):
            continue
        if best is None or k > best[0]:
            best = (k, r)
    if best is None:
        return None
    r = best[1]
    setup = next((a.get("browser_download_url") or "" for a in r.get("assets") or []
                  if a.get("name") == SETUP_ASSET), "")  # fmt: skip
    return {"version": str(r.get("tag_name")).lstrip("vV"), "url": r.get("html_url") or PAGE, "setup": setup,
            "notes": r.get("body") or ""}  # fmt: skip


def installed() -> bool:
    """This copy was installed with the Windows installer (it can update itself with the new one)."""
    return sys.platform == "win32" and os.path.isfile(INSTALL_MARK)


def due(last: float, now: float) -> bool:
    """Time to ask again (once a day; also when the clock went back)."""
    return not (0 <= now - float(last or 0) < DAY)
