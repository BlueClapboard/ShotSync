"""New versions on GitHub (shotsync.updates): the versions compared, which release is offered to whom."""

from shotsync import updates


def rel(tag, pre=False, draft=False, setup=True):
    assets = [{"name": updates.SETUP_ASSET, "browser_download_url": f"https://x/{tag}/setup.exe"}] if setup else []
    return {"tag_name": tag, "prerelease": pre, "draft": draft, "html_url": f"https://x/{tag}", "assets": assets,
            "body": "notes"}  # fmt: skip


def test_versions_are_compared_as_versions():
    p = updates.parse
    assert p("2.0.0b1") == p("v2.0.0-beta.1") == p("2.0.0-beta1")
    assert p("2.0.0a3") < p("2.0.0b1") < p("2.0.0rc1") < p("2.0.0") < p("2.0.1") < p("2.1") < p("10.0")
    assert p("2.0.0-beta.2") > p("2.0.0b1") and p("v2") == p("2.0.0")
    assert p("latest") is None and p("") is None
    assert updates.is_test("2.0.0b1") and not updates.is_test("2.0.0")


def test_a_test_version_hears_of_tests_and_finals():
    rs = [rel("v2.0.0-beta.1", True), rel("v2.0.0-beta.3", True), rel("v2.0.0-beta.2", True), rel("nightly")]
    r = updates.pick(rs, "2.0.0b1")
    assert r["version"] == "2.0.0-beta.3" and r["url"] == "https://x/v2.0.0-beta.3" and r["setup"].endswith("setup.exe")
    assert updates.pick(rs + [rel("v2.0.0")], "2.0.0b1")["version"] == "2.0.0"
    assert updates.pick(rs, "2.0.0b3") is None  # (already the newest)


def test_a_final_version_only_hears_of_finals():
    rs = [rel("v2.1.0-beta.1", True), rel("v2.0.1")]
    assert updates.pick(rs, "2.0.0")["version"] == "2.0.1"
    assert updates.pick([rel("v2.1.0-beta.1", True)], "2.0.0") is None
    assert updates.pick([rel("v3.0.0", draft=True)], "2.0.0") is None  # (drafts are not published)
    assert updates.pick([rel("v3.0.0", setup=False)], "2.0.0")["setup"] == ""


def test_asked_once_a_day():
    assert updates.due(0, 1e9) and not updates.due(1e9, 1e9 + 3600) and updates.due(1e9, 1e9 + 25 * 3600)
    assert updates.due(1e9, 1e9 - 10)  # (the clock went back)
