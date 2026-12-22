import hashlib
import io
import threading

import pytest

from surround_tuner import __version__, changelog, updates
from surround_tuner.engine.host import Result


def release(tag, assets=(), **extra):
    return {"tag_name": tag, "body": f"- notes {tag}", "published_at": "2026-12-20T10:00:00Z",
            "assets": list(assets), **extra}


def asset(version, machine="x86_64", **extra):
    name = f"surround-tuner-{version}-{machine}.flatpak"
    return {"name": name, "size": 5, "state": "uploaded", "digest": "sha256:" + "AB" * 32,
            "browser_download_url": f"{updates.DOWNLOAD_PREFIX}v{version}/{name}", **extra}


# ---- versions and notes --------------------------------------------------------


def test_version_order():
    assert changelog.is_newer("v0.10.0", "0.9.9")
    assert not changelog.is_newer("0.3", "0.3.0")
    assert not changelog.is_newer("0.2.0", "0.2.1")
    assert not changelog.is_newer("nightly", "0.2.1")


def test_changelog_has_notes_for_this_version():
    notes = {n.version: n for n in changelog.load()}
    assert notes[__version__].body and notes[__version__].date


def test_unreleased_changes_are_left_out():
    notes = changelog.parse_changelog("# C\n\n## Unreleased\n- secret\n\n## 1.2.0 (2026-01-02)\n- a\n\n## 1.1.0\n- b\n")
    assert [(n.version, n.date, n.body) for n in notes] == [("1.2.0", "2026-01-02", "- a"), ("1.1.0", "", "- b")]


def test_blocks_and_markup():
    got = changelog.blocks("### New\n- one\n  more\n\nText\n")
    assert [(b.kind, b.text) for b in got] == [("heading", "New"), ("bullet", "one more"), ("text", "Text")]
    assert changelog.to_markup("**A** & `**b**`") == "<b>A</b> &amp; <tt>**b**</tt>"
    assert changelog.to_markup("[x](docs/a.md)") == f'<a href="{changelog.REPO_URL}/blob/main/docs/a.md">x</a>'


# ---- picking a release ----------------------------------------------------------


def test_finds_newest_and_collects_notes():
    found = updates.find_update(
        [release("v0.3.0"), release("v0.4.0", [asset("0.4.0", "aarch64"), asset("0.4.0")]), release("v0.2.1"),
         release("v0.9.0", draft=True), release("v0.8.0", prerelease=True)],
        current="0.2.1", machine="x86_64")
    assert found.version == "0.4.0"
    assert [n.version for n in found.notes] == ["0.4.0", "0.3.0"]
    assert found.bundle.url.endswith("/v0.4.0/surround-tuner-0.4.0-x86_64.flatpak")
    assert found.bundle.sha256 == "ab" * 32


def test_owner_name_in_links_can_have_capitals():
    real = asset("0.3.0")
    real["browser_download_url"] = real["browser_download_url"].replace("jomeloche", "JoMeloche")
    found = updates.find_update([release("v0.3.0", [real])], current="0.2.1", machine="x86_64")
    assert found.bundle.url == real["browser_download_url"]


def test_up_to_date():
    assert updates.find_update([release("v0.2.1")], current="0.2.1") is None
    assert updates.find_update([], current="0.2.1") is None


@pytest.mark.parametrize("bad", [
    asset("1.0.0", "aarch64"),
    asset("1.0.0", digest=None),
    asset("1.0.0", state="starter"),
    asset("1.0.0", browser_download_url="https://example.com/surround-tuner-1.0.0-x86_64.flatpak"),
])
def test_unusable_bundles_are_not_offered(bad):
    found = updates.find_update([release("v1.0.0", [bad])], current="0.2.1", machine="x86_64")
    assert found.version == "1.0.0" and found.bundle is None


# ---- installation ----------------------------------------------------------------


def test_installation_scope():
    info = "[Application]\nname=x\n\n[Instance]\ninstance-id=42\napp-path={}/app/x/x86_64/master/1/files\n"
    assert updates.parse_installation(info.format("/home/jo/.local/share/flatpak")) == \
        updates.Installation("user", "42")
    assert updates.parse_installation(info.format("/var/lib/flatpak")).scope == "system"
    assert not updates.parse_installation("nonsense").can_update


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    return tmp_path


def serve(monkeypatch, data):
    monkeypatch.setattr(updates, "_open", lambda url, accept: io.BytesIO(data))


def test_download_checks_the_hash(cache, monkeypatch):
    data = b"x" * 300_000
    serve(monkeypatch, data)
    seen = []
    bundle = updates.Bundle("u", len(data), hashlib.sha256(data).hexdigest())
    path = updates.download(bundle, lambda d, t: seen.append((d, t)), threading.Event())
    assert path.read_bytes() == data and seen[-1] == (len(data), len(data))

    updates.clear_downloads()
    for size, error in ((1, "damaged"), (len(data) + 1, "cut off")):
        with pytest.raises(updates.UpdateError, match=error):
            updates.download(updates.Bundle("u", size, "00" * 32), lambda d, t: None, threading.Event())
        assert not list(updates.download_dir().iterdir())


def test_cancelled_download_leaves_nothing(cache, monkeypatch):
    serve(monkeypatch, b"x" * 300_000)
    cancel = threading.Event()
    with pytest.raises(updates.Cancelled):
        updates.download(updates.Bundle("u", 1, "00"), lambda d, t: cancel.set(), cancel)
    assert not list(updates.download_dir().iterdir())


@pytest.mark.parametrize("result, error", [
    (Result(0, "", ""), None),
    (Result(1, "", "Error: Failed to install bundle x: x already installed"), None),
    (Result(1, "", "Warning: a\nerror: No space\n"), "error: No space"),
    (Result(124, "", ""), "too long"),
])
def test_install(cache, monkeypatch, result, error):
    calls = []

    def run(argv, **_kw):
        calls.append(argv)
        return result

    monkeypatch.setattr(updates.host, "run", run)
    where = updates.Installation("user")
    if error:
        with pytest.raises(updates.UpdateError, match=error):
            updates.install(cache / "dl" / "a.flatpak", where)
        assert len(calls) == 1
    else:
        updates.install(cache / "dl" / "a.flatpak", where)
        assert calls[1][:3] == ["systemctl", "--user", "try-restart"]
    assert "--user" in calls[0] and calls[0][-2:] == ["--bundle", str(cache / "dl" / "a.flatpak")]


def test_reports_the_version_it_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.paths, "app_dir", lambda: tmp_path)
    assert updates.Settings().note_running_version("0.3.0") == ""  # first run
    assert updates.Settings().note_running_version("0.3.0") == ""
    assert updates.Settings().note_running_version("0.4.0") == "0.3.0"
    assert updates.Settings().note_running_version("0.3.0") == ""  # went back
