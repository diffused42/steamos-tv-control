"""Check GitHub for a newer version, download it, verify it, and only then switch to it."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import ssl
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Protocol
from urllib.parse import urlsplit

import certifi

from . import APP_ID, REPO, __version__
from .host import clean_env
from .versions import VersionError, VersionStore, is_prerelease, sort_key

API = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
ASSET = "SteamOS-TV-Control-x86_64.AppImage"
SUMS = "SHA256SUMS"
MAX_APP = 400 * 1024 * 1024
MAX_TEXT = 2 * 1024 * 1024
ALLOWED_HOSTS = ("github.com", "api.github.com", ".githubusercontent.com")

Progress = Callable[[int, int], None]


class UpdateError(Exception):
    pass


class Fetcher(Protocol):
    def open(self, url: str) -> tuple[BinaryIO, int]: ...


@dataclass(frozen=True)
class Release:
    version: str
    prerelease: bool
    notes: str
    app_url: str
    sums_url: str
    page: str


def _host_ok(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and any(
        host == a or (a.startswith(".") and host.endswith(a)) for a in ALLOWED_HOSTS
    )


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not _host_ok(newurl):
            raise UpdateError("GitHub sent the download somewhere unexpected.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HttpsFetcher:
    def open(self, url: str) -> tuple[BinaryIO, int]:
        if not _host_ok(url):
            raise UpdateError("Refused a download address outside GitHub.")
        context = ssl.create_default_context(cafile=certifi.where())
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context), _Redirects()
        )
        agent = {"User-Agent": f"{APP_ID}/{__version__}"}
        request = urllib.request.Request(url, headers=agent)  # noqa: S310 - https checked above
        try:
            reply = opener.open(request, timeout=30)
        except (OSError, urllib.error.URLError) as exc:
            raise UpdateError(f"Could not reach GitHub: {exc}") from exc
        return reply, int(reply.headers.get("Content-Length") or 0)


def _read_text(fetcher: Fetcher, url: str) -> str:
    stream, _ = fetcher.open(url)
    try:
        with stream:
            raw = stream.read(MAX_TEXT + 1)
    except OSError as exc:
        raise UpdateError(f"The connection was interrupted: {exc}") from exc
    if len(raw) > MAX_TEXT:
        raise UpdateError("GitHub's answer was too large.")
    return raw.decode("utf-8", "replace")


def releases(fetcher: Fetcher) -> list[Release]:
    try:
        data = json.loads(_read_text(fetcher, API))
    except ValueError as exc:
        raise UpdateError("GitHub's answer could not be read.") from exc
    if not isinstance(data, list):
        raise UpdateError("GitHub did not return a list of releases.")
    found = [r for r in map(_release, data) if r]
    return sorted(found, key=lambda r: sort_key(r.version), reverse=True)


def _release(raw: Any) -> Release | None:
    if not isinstance(raw, dict) or raw.get("draft"):
        return None
    version = str(raw.get("tag_name", "")).removeprefix("v")
    urls = {a.get("name"): a.get("browser_download_url") for a in raw.get("assets") or []}
    try:
        pre = is_prerelease(version) or bool(raw.get("prerelease"))
    except VersionError:
        return None
    if not (urls.get(ASSET) and urls.get(SUMS)):
        return None
    return Release(
        version, pre, str(raw.get("body") or ""), urls[ASSET], urls[SUMS],
        str(raw.get("html_url") or ""),
    )


def newer(found: list[Release], prereleases: bool, running: str = __version__) -> Release | None:
    """The newest release worth offering. Test versions only if asked for or already on one."""
    allow = prereleases or is_prerelease(running)
    for release in found:
        if sort_key(release.version) > sort_key(running) and (allow or not release.prerelease):
            return release
    return None


def expected_sum(text: str) -> str:
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line.strip())
        if match and match[2] == ASSET:
            return match[1].lower()
    raise UpdateError("The release has no checksum for the app, so it was not installed.")


def run_self_check(app: Path, version: str) -> None:
    """Start the new file once, without a window, and confirm it is the version it claims."""
    env = clean_env()
    for args, wanted in ((["--version"], version), (["--self-check"], None)):
        try:
            done = subprocess.run(
                [str(app), *args], capture_output=True, text=True, timeout=90, env=env, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateError(f"The new version does not start: {exc}") from exc
        if done.returncode or (wanted and done.stdout.strip() != wanted):
            raise UpdateError("The new version failed its self-check, so it was not installed.")


def download(
    store: VersionStore,
    release: Release,
    fetcher: Fetcher,
    progress: Progress = lambda _a, _b: None,
    cancelled: Callable[[], bool] = lambda: False,
    self_check: Callable[[Path, str], None] = run_self_check,
) -> None:
    """Fetch, verify, store and activate. Any failure leaves the current version untouched."""
    if store.current and sort_key(release.version) <= sort_key(store.current):
        raise UpdateError("That version is not newer than the one in use.")
    store.clean_staging()
    wanted = expected_sum(_read_text(fetcher, release.sums_url))
    staging = store.staging()
    try:
        target = staging / "app.AppImage"
        digest = hashlib.sha256()
        got = 0
        stream, total = fetcher.open(release.app_url)
        if total > MAX_APP or shutil.disk_usage(staging).free < max(total, 1) * 2:
            stream.close()
            raise UpdateError("There is not enough free space for the update.")
        try:
            with stream, target.open("wb") as out:
                while chunk := stream.read(256 * 1024):
                    if cancelled():
                        raise UpdateError("The update was cancelled.")
                    got += len(chunk)
                    if got > MAX_APP:
                        raise UpdateError("The download is larger than expected.")
                    out.write(chunk)
                    digest.update(chunk)
                    progress(got, total)
        except OSError as exc:
            raise UpdateError(f"The download was interrupted: {exc}") from exc
        if total and got != total:
            raise UpdateError("The download was interrupted. The current version is unchanged.")
        if digest.hexdigest() != wanted:
            raise UpdateError(
                "The download does not match its checksum, so it was thrown away. "
                "The current version is unchanged."
            )
        target.chmod(0o755)
        self_check(target, release.version)
        store.commit(staging, release.version)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    store.activate_new(release.version)
