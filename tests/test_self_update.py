"""Update Version: compare with the LATEST release, then install it."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from runner import __version__
from runner.controller import RunnerController
from runner.config import ConfigManager
from runner.self_update import (
    UP_TO_DATE_LINE,
    LatestRelease,
    ReleaseFile,
    UpdateError,
    asset_name,
    download_release_file,
    fetch_latest,
    file_for,
    install_destination,
    is_behind,
    parse_release,
    replace_script,
    start_replace,
    up_to_date_line,
)


_PAYLOAD = {
    "body": "### 2.1.1\n\n#### Added\n- something\n",
    "assets": [
        {
            "name": "Runner-2.1.1-linux-x64",
            "browser_download_url": "https://example.invalid/linux",
            "digest": "sha256:abc",
            "size": 10,
        },
        {
            "name": "Runner-2.1.1-windows-x64.exe",
            "browser_download_url": "https://example.invalid/windows",
            "digest": "sha256:DEF",
            "size": 20,
        },
        {
            "name": "Runner-2.1.1-macos-arm64.dmg",
            "browser_download_url": "https://example.invalid/arm",
            "digest": "sha256:aaa",
            "size": 30,
        },
        {
            "name": "LICENSE",
            "browser_download_url": "https://example.invalid/license",
            "digest": "sha256:bbb",
            "size": 4,
        },
    ],
}


class _Body:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, count: int = -1) -> bytes:
        if count < 0 or count >= len(self._data):
            chunk, self._data = self._data, b""
            return chunk
        chunk, self._data = self._data[:count], self._data[count:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *args) -> bool:
        return False


def test_parse_release_reads_the_heading_and_the_files():
    release = parse_release(_PAYLOAD)
    assert release.version == "2.1.1"
    names = [item.name for item in release.files]
    assert "LICENSE" in names
    windows = file_for(release, "Windows", "AMD64")
    assert windows is not None
    assert windows.name == "Runner-2.1.1-windows-x64.exe"
    assert windows.digest == "def"
    assert file_for(release, "Linux", "x86_64").name == "Runner-2.1.1-linux-x64"
    assert file_for(release, "Darwin", "arm64").name == "Runner-2.1.1-macos-arm64.dmg"
    assert file_for(release, "Darwin", "x86_64") is None
    assert file_for(release, "Linux", "aarch64") is None


def test_a_release_without_a_heading_uses_the_file_name():
    payload = {
        "body": "",
        "assets": [
            {
                "name": "Runner-2.1.1-linux-x64",
                "browser_download_url": "https://example.invalid/linux",
                "digest": "sha256:abc",
                "size": 1,
            }
        ],
    }
    assert parse_release(payload).version == "2.1.1"


def test_a_release_with_no_version_is_refused():
    with pytest.raises(UpdateError, match="Could not read"):
        parse_release({"body": "no heading", "assets": []})


def test_the_bubble_says_when_this_copy_is_newer_than_the_release():
    assert up_to_date_line("2.1.1", "2.1.1") == UP_TO_DATE_LINE
    assert up_to_date_line("2.1.2", "2.1.1") == "This version is newer than the release"


def test_behind_means_older_than_the_release():
    assert is_behind("2.1.0", "2.1.1") is True
    assert is_behind("2.1.1", "2.1.1") is False
    assert is_behind("2.1.2", "2.1.1") is False
    assert is_behind("2.1.9", "2.1.10") is True
    assert is_behind("1.0.1b1", "1.0.1") is True
    assert is_behind("1.0.1", "1.0.1b1") is False


def test_asset_names_follow_the_release_files():
    assert asset_name("2.1.1", "Windows", "AMD64") == "Runner-2.1.1-windows-x64.exe"
    assert asset_name("2.1.1", "Linux", "x86_64") == "Runner-2.1.1-linux-x64"
    assert asset_name("2.1.1", "Darwin", "arm64") == "Runner-2.1.1-macos-arm64.dmg"
    assert asset_name("2.1.1", "Darwin", "x86_64") == "Runner-2.1.1-macos-intel.dmg"


def test_fetch_latest_reads_the_public_release():
    def urlopen(request, timeout=0):
        assert request.get_header("User-agent") == "Runner"
        assert request.full_url.endswith("/releases/tags/LATEST")
        return _Body(json.dumps(_PAYLOAD).encode())

    assert fetch_latest(urlopen).version == "2.1.1"


def test_download_keeps_a_file_only_when_the_sha256_matches(tmp_path):
    payload = b"runner-bytes"
    digest = hashlib.sha256(payload).hexdigest()
    item = ReleaseFile("Runner-9.0.0-macos-arm64.dmg", "https://example.invalid/r", digest, len(payload))
    dest = tmp_path / item.name

    saved = download_release_file(item, dest, urlopen=lambda request, timeout=0: _Body(payload))
    assert saved.read_bytes() == payload

    item = ReleaseFile(item.name, item.url, "0" * 64, len(payload))
    with pytest.raises(UpdateError, match="SHA-256"):
        download_release_file(item, dest, urlopen=lambda request, timeout=0: _Body(payload))
    assert dest.exists() is False


def test_download_refuses_a_file_with_no_digest(tmp_path):
    item = ReleaseFile("Runner-9.0.0-linux-x64", "https://example.invalid/r", "", 4)
    with pytest.raises(UpdateError, match="no SHA-256"):
        download_release_file(item, tmp_path / item.name, urlopen=lambda request, timeout=0: _Body(b"data"))


def test_install_destination_is_the_app_the_process_is_running(tmp_path):
    app = tmp_path / "Runner.app" / "Contents" / "MacOS" / "Runner"
    assert install_destination(frozen=True, executable=str(app), system="darwin") == app.parents[2]
    program = tmp_path / "Runner"
    assert install_destination(frozen=True, executable=str(program), system="linux") == program.resolve()
    assert install_destination(frozen=False, executable=str(program), system="darwin") == Path(
        "/Applications/Runner.app"
    )
    assert install_destination(frozen=False, executable=str(program), system="linux") is None


def test_the_helper_waits_for_this_process_then_swaps(tmp_path, monkeypatch):
    spawned: dict = {}

    def fake_popen(args, **kwargs):
        spawned["args"] = args
        spawned["kwargs"] = kwargs

    monkeypatch.setattr("runner.self_update.subprocess.Popen", fake_popen)
    dmg = tmp_path / "Runner-9.0.0-macos-arm64.dmg"
    dmg.write_bytes(b"x")
    start_replace(dmg, Path("/Applications/Runner.app"), system="darwin")
    script = Path(spawned["args"][1]).read_text(encoding="utf-8")
    assert spawned["args"][0] == "/bin/bash"
    assert spawned["kwargs"]["start_new_session"] is True
    assert "while kill -0" in script
    assert "hdiutil attach" in script
    assert "/Applications/Runner.app" in script
    assert "ditto" in script

    linux = replace_script(Path("/tmp/new bin"), Path("/opt/Runner app"), 7, system="linux")
    assert "'/opt/Runner app'" in linux
    assert "'/opt/Runner app.previous'" in linux
    assert "while kill -0 7" in linux

    windows = replace_script(Path(r"C:\Temp\new.exe"), Path(r"C:\Program\Runner.exe"), 42, system="win32")
    assert "$waitFor = 42" in windows
    assert r"C:\Program\Runner.exe" in windows
    assert "Start-Process" in windows


def test_a_disk_image_is_required_on_macos():
    with pytest.raises(UpdateError, match="disk image"):
        replace_script(Path("/tmp/Runner.exe"), Path("/Applications/Runner.app"), 1, system="darwin")


def _controller(qapp):
    return RunnerController(qapp, ConfigManager())


def test_update_version_shows_the_bubble_when_this_copy_is_current(qapp, qtbot, monkeypatch):
    ctl = _controller(qapp)
    monkeypatch.setattr(
        "runner.controller.fetch_latest",
        lambda: LatestRelease(version=__version__, files=()),
    )
    try:
        ctl.trigger._action_update.trigger()
        qtbot.waitUntil(
            lambda: ctl.greeting.bubble.isVisible()
            and ctl.greeting.bubble._lines == (UP_TO_DATE_LINE,)
        )
        assert ctl.greeting.border.isVisible() is True
        assert ctl.trigger._greeting_highlight is True
        assert ctl._update_running is False
    finally:
        ctl.greeting.shutdown()


def test_a_newer_copy_says_so_in_the_bubble(qapp, qtbot, monkeypatch):
    ctl = _controller(qapp)
    monkeypatch.setattr(
        "runner.controller.fetch_latest",
        lambda: LatestRelease(version="0.0.1", files=()),
    )
    try:
        ctl.trigger._action_update.trigger()
        qtbot.waitUntil(
            lambda: ctl.greeting.bubble.isVisible()
            and ctl.greeting.bubble._lines == ("This version is newer than the release",)
        )
    finally:
        ctl.greeting.shutdown()
        ctl.scheduler.stop()


def test_update_version_asks_before_installing_an_older_copy(qapp, qtbot, monkeypatch):
    ctl = _controller(qapp)
    release = LatestRelease(version="99.0.0", files=())
    monkeypatch.setattr("runner.controller.fetch_latest", lambda: release)
    asked = []

    def question(parent, title, text, buttons):
        asked.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr("runner.controller.stay_on_top_question", question)
    started = []
    monkeypatch.setattr(ctl, "_begin_install", lambda item, dest: started.append((item, dest)))
    try:
        ctl.trigger._action_update.trigger()
        qtbot.waitUntil(lambda: asked == [("Update Version", "Update Version?")])
        assert started == []
        assert ctl.greeting.bubble.isVisible() is False
    finally:
        ctl.greeting.shutdown()


def test_yes_starts_the_install(qapp, qtbot, monkeypatch):
    ctl = _controller(qapp)
    release = LatestRelease(version="99.0.0", files=())
    monkeypatch.setattr("runner.controller.fetch_latest", lambda: release)
    monkeypatch.setattr(
        "runner.controller.stay_on_top_question",
        lambda *args: QMessageBox.StandardButton.Yes,
    )
    chosen = ReleaseFile("Runner-99.0.0-macos-arm64.dmg", "https://example.invalid/r", "ab", 1)
    monkeypatch.setattr("runner.controller.file_for_this_computer", lambda item: chosen)
    destination = Path("/Applications/Runner.app")
    monkeypatch.setattr("runner.controller.install_destination", lambda: destination)
    started = []
    monkeypatch.setattr(ctl, "_begin_install", lambda item, dest: started.append((item, dest)))
    try:
        ctl.trigger._action_update.trigger()
        qtbot.waitUntil(lambda: started == [(chosen, destination)])
    finally:
        ctl.greeting.shutdown()


def test_yes_with_no_download_for_this_computer_stops(qapp, qtbot, monkeypatch):
    ctl = _controller(qapp)
    monkeypatch.setattr(
        "runner.controller.fetch_latest",
        lambda: LatestRelease(version="99.0.0", files=()),
    )
    monkeypatch.setattr(
        "runner.controller.stay_on_top_question",
        lambda *args: QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr("runner.controller.file_for_this_computer", lambda item: None)
    messages = []
    monkeypatch.setattr(
        "runner.controller.stay_on_top_warning",
        lambda parent, title, text: messages.append(text),
    )
    try:
        ctl.trigger._action_update.trigger()
        qtbot.waitUntil(lambda: messages == ["The latest release has no download for this computer."])
        assert ctl._update_running is False
    finally:
        ctl.greeting.shutdown()


def test_a_failed_check_tells_the_user(qapp, qtbot, monkeypatch):
    ctl = _controller(qapp)

    def boom():
        raise OSError("offline")

    monkeypatch.setattr("runner.controller.fetch_latest", boom)
    messages = []
    monkeypatch.setattr(
        "runner.controller.stay_on_top_warning",
        lambda parent, title, text: messages.append(text),
    )
    try:
        ctl.trigger._action_update.trigger()
        qtbot.waitUntil(lambda: messages == ["Could not check the latest release."])
    finally:
        ctl.greeting.shutdown()


def test_a_finished_install_quits_and_a_failed_one_does_not(qapp, monkeypatch):
    ctl = _controller(qapp)
    quits = []
    monkeypatch.setattr(ctl.app, "quit", lambda: quits.append(True))
    messages = []
    monkeypatch.setattr(
        "runner.controller.stay_on_top_warning",
        lambda parent, title, text: messages.append(text),
    )
    try:
        ctl._on_update_installed(None)
        assert quits == [True]
        ctl._on_update_installed(UpdateError("Runner-9.dmg does not match its SHA-256."))
        ctl._on_update_installed(RuntimeError("boom"))
        assert messages == [
            "Runner-9.dmg does not match its SHA-256.",
            "Could not install the latest release.",
        ]
        assert quits == [True]
    finally:
        ctl.greeting.shutdown()
