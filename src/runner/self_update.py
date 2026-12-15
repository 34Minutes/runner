"""Check the LATEST GitHub release and replace this install with it.

The release named LATEST is a copy of the current versioned release. Its
notes start with a heading like ``### 2.1.1``, and its files are named
``Runner-<version>-windows-x64.exe``, ``Runner-<version>-linux-x64``,
``Runner-<version>-macos-arm64.dmg``, and
``Runner-<version>-macos-intel.dmg``.

A running app cannot overwrite its own file. The replace step starts a
helper that waits for this process to exit, swaps the file, and opens the
new one.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

LATEST_API = "https://api.github.com/repos/34Minutes/runner/releases/tags/LATEST"
UP_TO_DATE_LINE = "This version is the latest"
# macOS install used when this process is the source tree, not a frozen app.
_MAC_APP = Path("/Applications/Runner.app")

_BODY_VERSION = re.compile(r"^###\s+(\d+\.\d+\.\d+)\b", re.M)
_ASSET_VERSION = re.compile(r"^Runner-(\d+\.\d+\.\d+)-")
_RANK = re.compile(
    r"(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:(a|b|rc|alpha|beta)(\d+))?$",
    re.IGNORECASE,
)


class UpdateError(Exception):
    """A check or install that stopped. The message is what to show."""


@dataclass(frozen=True)
class ReleaseFile:
    name: str
    url: str
    digest: str
    size: int


@dataclass(frozen=True)
class LatestRelease:
    version: str
    files: tuple[ReleaseFile, ...]


def version_rank(text: str) -> tuple[int, int, int, int, int]:
    """Order two versions. A final release sorts after its own beta."""
    match = _RANK.fullmatch(text.strip())
    if match is None:
        raise UpdateError(f"Cannot compare version {text}.")
    major, minor, patch, pre, pre_n = match.groups()
    kind = 1
    if pre:
        kind = {"a": -3, "alpha": -3, "b": -2, "beta": -2, "rc": -1}[pre.lower()]
    return (
        int(major),
        int(minor or 0),
        int(patch or 0),
        kind,
        int(pre_n or 0) if pre else 0,
    )


def is_behind(installed: str, latest: str) -> bool:
    """True when installed is older than the published release."""
    return version_rank(installed) < version_rank(latest)


def up_to_date_line(installed: str, latest: str) -> str:
    """The bubble when this copy is the release, or newer than it."""
    if version_rank(installed) > version_rank(latest):
        return "This version is newer than the release"
    return UP_TO_DATE_LINE


def parse_release(payload: dict) -> LatestRelease:
    """The version and files from a GitHub release JSON object."""
    body = str(payload.get("body") or "")
    heading = _BODY_VERSION.search(body)
    files: list[ReleaseFile] = []
    asset_versions: set[str] = set()
    for asset in payload.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        digest = str(asset.get("digest") or "")
        hexdigest = ""
        if digest.lower().startswith("sha256:"):
            hexdigest = digest.split(":", 1)[1].strip().lower()
        found = _ASSET_VERSION.match(name)
        if found:
            asset_versions.add(found.group(1))
        files.append(
            ReleaseFile(
                name=name,
                url=str(asset.get("browser_download_url") or ""),
                digest=hexdigest,
                size=int(asset.get("size") or 0),
            )
        )
    if heading:
        version = heading.group(1)
    elif len(asset_versions) == 1:
        version = next(iter(asset_versions))
    else:
        raise UpdateError("Could not read the latest release.")
    return LatestRelease(version=version, files=tuple(files))


def asset_name(version: str, system: str, machine: str) -> str | None:
    """The file this computer installs from a release of this version."""
    if system == "Windows":
        return f"Runner-{version}-windows-x64.exe"
    if system == "Linux" and machine in {"x86_64", "amd64"}:
        return f"Runner-{version}-linux-x64"
    if system == "Darwin" and machine == "arm64":
        return f"Runner-{version}-macos-arm64.dmg"
    if system == "Darwin" and machine in {"x86_64", "amd64"}:
        return f"Runner-{version}-macos-intel.dmg"
    return None


def file_for(release: LatestRelease, system: str, machine: str) -> ReleaseFile | None:
    name = asset_name(release.version, system, machine)
    if name is None:
        return None
    for item in release.files:
        if item.name == name:
            return item
    return None


def file_for_this_computer(release: LatestRelease) -> ReleaseFile | None:
    return file_for(release, platform.system(), platform.machine())


def fetch_latest(urlopen=urllib.request.urlopen) -> LatestRelease:
    """Read the public LATEST release. Raises UpdateError when it cannot."""
    request = urllib.request.Request(
        LATEST_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Runner",
        },
    )
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        raise UpdateError("Could not check the latest release.") from exc
    if not isinstance(payload, dict):
        raise UpdateError("Could not read the latest release.")
    return parse_release(payload)


def download_release_file(
    release_file: ReleaseFile,
    dest: Path | None = None,
    urlopen=urllib.request.urlopen,
) -> Path:
    """Save the file and refuse it unless the SHA-256 matches the release."""
    if not release_file.digest:
        raise UpdateError(f"{release_file.name} has no SHA-256, so it was not installed.")
    if not release_file.url:
        raise UpdateError("Could not download the latest release.")
    if dest is None:
        folder = Path(tempfile.mkdtemp(prefix="runner-update-"))
        dest = folder / release_file.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(release_file.url, headers={"User-Agent": "Runner"})
    hasher = hashlib.sha256()
    size = 0
    try:
        with urlopen(request, timeout=60) as response, dest.open("wb") as out:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                hasher.update(chunk)
                size += len(chunk)
    except OSError as exc:
        dest.unlink(missing_ok=True)
        raise UpdateError("Could not download the latest release.") from exc
    if release_file.size and size != release_file.size:
        dest.unlink(missing_ok=True)
        raise UpdateError(f"{release_file.name} is the wrong size.")
    if hasher.hexdigest() != release_file.digest:
        dest.unlink(missing_ok=True)
        raise UpdateError(f"{release_file.name} does not match its SHA-256.")
    return dest


def install_destination(
    *,
    frozen: bool | None = None,
    executable: str | None = None,
    system: str | None = None,
) -> Path | None:
    """The app or program this process should replace.

    A frozen Mac build replaces its own .app. A frozen Windows or Linux
    build replaces its own file. A source checkout on macOS installs into
    /Applications. A source checkout elsewhere has no install to replace.
    """
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    executable = sys.executable if executable is None else executable
    system = sys.platform if system is None else system
    if frozen:
        exe = Path(executable).resolve()
        if system == "darwin":
            for parent in exe.parents:
                if parent.name.endswith(".app"):
                    return parent
            return None
        return exe
    if system == "darwin":
        return _MAC_APP
    return None


def replace_script(
    downloaded: Path, destination: Path, pid: int, *, system: str | None = None
) -> str:
    """The helper that runs after this process has exited."""
    system = sys.platform if system is None else system
    # Bash helpers need forward slashes. str(Path) on Windows uses backslashes,
    # so a macOS or Linux script built in a Windows test would name the wrong file.
    source = str(downloaded) if system == "win32" else downloaded.as_posix()
    target = str(destination) if system == "win32" else destination.as_posix()
    if system == "darwin":
        if downloaded.suffix.lower() != ".dmg":
            raise UpdateError("The macOS download is not a disk image.")
        return _mac_script(source, target, pid)
    if system == "win32":
        return _windows_script(source, target, pid)
    return _linux_script(source, target, pid)


def start_replace(
    downloaded: Path, destination: Path, *, system: str | None = None
) -> None:
    """Start the helper. It waits for this process, then swaps and relaunches."""
    system = sys.platform if system is None else system
    script = replace_script(downloaded, destination, os.getpid(), system=system)
    folder = downloaded.parent
    if system == "win32":
        path = folder / "replace.ps1"
        path.write_text(script, encoding="utf-8")
        flags = getattr(subprocess, "DETACHED_PROCESS", 0)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)],
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    path = folder / "replace.sh"
    path.write_text(script, encoding="utf-8")
    path.chmod(0o755)
    subprocess.Popen(
        ["/bin/bash", str(path)],
        start_new_session=True,
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _mac_script(dmg: str, target: str, pid: int) -> str:
    dmg_q = shlex.quote(dmg)
    target_q = shlex.quote(target)
    return f"""#!/bin/bash
set -euo pipefail
while kill -0 {pid} 2>/dev/null; do
  sleep 0.1
done
mount=$(mktemp -d)
cleanup() {{
  hdiutil detach "$mount" >/dev/null 2>&1 || true
  rm -rf "$mount"
}}
trap cleanup EXIT
hdiutil attach -nobrowse -readonly -mountpoint "$mount" {dmg_q}
app="$mount/Runner.app"
if [ ! -d "$app" ]; then
  echo "The disk image has no Runner.app" >&2
  exit 1
fi
parent=$(dirname {target_q})
staging="$parent/.Runner.app.new"
backup="$parent/.Runner.app.old"
rm -rf "$staging" "$backup"
ditto "$app" "$staging"
hdiutil detach "$mount" >/dev/null
trap - EXIT
rm -rf "$mount"
if [ -d {target_q} ]; then
  mv {target_q} "$backup"
fi
if ! mv "$staging" {target_q}; then
  if [ -d "$backup" ]; then
    mv "$backup" {target_q}
  fi
  exit 1
fi
rm -rf "$backup"
env -u QT_QPA_PLATFORM open {target_q}
rm -f {dmg_q}
rm -f "$0"
"""


def _linux_script(src: str, target: str, pid: int) -> str:
    src_q = shlex.quote(src)
    target_q = shlex.quote(target)
    backup_q = shlex.quote(target + ".previous")
    return f"""#!/bin/bash
set -euo pipefail
while kill -0 {pid} 2>/dev/null; do
  sleep 0.1
done
chmod +x {src_q}
rm -f {backup_q}
if [ -e {target_q} ]; then
  mv {target_q} {backup_q}
fi
if ! mv {src_q} {target_q}; then
  if [ -e {backup_q} ]; then
    mv {backup_q} {target_q}
  fi
  exit 1
fi
chmod +x {target_q}
nohup {target_q} >/dev/null 2>&1 &
rm -f {backup_q}
rm -f "$0"
"""


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _windows_script(src: str, target: str, pid: int) -> str:
    src_q = _ps_quote(src)
    target_q = _ps_quote(target)
    return f"""$src = {src_q}
$target = {target_q}
$waitFor = {pid}
while (Get-Process -Id $waitFor -ErrorAction SilentlyContinue) {{
  Start-Sleep -Milliseconds 100
}}
$backup = "${{target}}.previous"
if (Test-Path -LiteralPath $backup) {{ Remove-Item -LiteralPath $backup -Force }}
if (Test-Path -LiteralPath $target) {{
  Move-Item -LiteralPath $target -Destination $backup -Force
}}
try {{
  Move-Item -LiteralPath $src -Destination $target -Force
}} catch {{
  if (Test-Path -LiteralPath $backup) {{
    Move-Item -LiteralPath $backup -Destination $target -Force
  }}
  exit 1
}}
Start-Process -FilePath $target
if (Test-Path -LiteralPath $backup) {{ Remove-Item -LiteralPath $backup -Force }}
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force
"""
