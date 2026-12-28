#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check GitHub for a newer Suncomm Control Center release.

The checker asks only for release metadata. It sends a plain User-Agent and
never includes router details, IMEI, or other telemetry. Demo mode stays offline.
"""
from __future__ import annotations

import json
import logging
import os
import re
import ssl
import stat
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

import changelog

GITHUB_REPO = "jameslapc/suncomm-control-center"
GITHUB_API_ROOT = "https://api.github.com/repos/" + GITHUB_REPO
LATEST_URL = GITHUB_API_ROOT + "/releases/latest"
RELEASES_URL = GITHUB_API_ROOT + "/releases?per_page=20"
RELEASE_PAGE_PREFIX = "https://github.com/" + GITHUB_REPO + "/"
CHECK_INTERVAL_SEC = 24 * 3600
REMIND_LATER_SEC = 24 * 3600
STARTUP_DELAY_SEC = 1.6
HTTP_TIMEOUT_SEC = 8
CACHE_NAME = "update-check.json"
USER_AGENT_PREFIX = "SuncommControlCenter/"

_VERSION_RE = re.compile(
    r"^v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?$"
)
_PRE_TAG_RE = re.compile(r"(?:^|[.-])(rc|alpha|beta|pre)(?:[.-]|$)", re.I)

_runtime_lock = threading.Lock()
_check_lock = threading.Lock()
_startup_started = False


def _ui():
    import suncomm_ui as ui
    return ui


def app_version() -> str:
    return str(getattr(_ui(), "APP_VERSION", "0.0.0"))


# Tests may patch update_check.APP_VERSION. Do not import suncomm_ui at module load.
APP_VERSION = ""


def reset_runtime_state() -> None:
    global _startup_started, APP_VERSION
    with _runtime_lock:
        _startup_started = False
    APP_VERSION = ""


def parse_version(value: Any) -> tuple[int, int, int, int, str] | None:
    text = changelog.normalize_version(str(value or ""))
    match = _VERSION_RE.match(text)
    if not match:
        return None
    pre = match.group("pre") or ""
    pre_rank = 1 if not pre else 0
    return (int(match.group("major")), int(match.group("minor")), int(match.group("patch")), pre_rank, pre)


def compare_versions(left: Any, right: Any) -> int | None:
    a = parse_version(left)
    b = parse_version(right)
    if a is None or b is None:
        return None
    return (a > b) - (a < b)


def is_prerelease_tag(tag: Any) -> bool:
    text = changelog.normalize_version(str(tag or ""))
    parsed = parse_version(text)
    if parsed is None:
        return bool(_PRE_TAG_RE.search(str(tag or "")))
    return parsed[3] == 0 or bool(_PRE_TAG_RE.search(text))


def allowed_release_url(url: Any) -> bool:
    return changelog.allowed_github_url(str(url or "").strip())


def _config_dir() -> Path:
    return Path(_ui().CONFIG_DIR)


def cache_path() -> Path:
    return _config_dir() / CACHE_NAME


def _write_private_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    os.chmod(str(tmp), stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(path)
    os.chmod(str(path), stat.S_IRUSR | stat.S_IWUSR)


def load_cache() -> dict[str, Any]:
    path = cache_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        logging.debug("update cache could not be read", exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def save_cache(data: dict[str, Any]) -> None:
    _write_private_json(cache_path(), data)


def _is_demo(app: Any) -> bool:
    if getattr(app, "_forced_demo", False):
        return True
    return str(app.cfg.get("mode", "demo")) == "demo"


def _current_version() -> str:
    patched = globals().get("APP_VERSION")
    live = app_version()
    if patched and patched != live:
        return str(patched)
    return live


def _headers(etag: str | None = None) -> dict[str, str]:
    headers = {
        "User-Agent": USER_AGENT_PREFIX + _current_version(),
        "Accept": "application/vnd.github+json",
    }
    if etag:
        headers["If-None-Match"] = etag
    return headers


def _http_get(url: str, etag: str | None = None) -> dict[str, Any]:
    if not str(url).startswith("https://api.github.com/repos/" + GITHUB_REPO + "/"):
        raise ValueError("refusing non-GitHub update URL")
    req = urllib.request.Request(url, headers=_headers(etag), method="GET")
    context = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC, context=context) as resp:
            raw = resp.read()
            status = int(getattr(resp, "status", None) or resp.getcode() or 200)
            resp_headers = {k: v for k, v in resp.headers.items()} if resp.headers else {}
            return {"status": status, "body": raw, "headers": resp_headers}
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read() or b""
        except Exception:
            body = b""
        headers = {}
        try:
            headers = {k: v for k, v in (exc.headers.items() if exc.headers else [])}
        except Exception:
            headers = {}
        return {"status": int(exc.code), "body": body, "headers": headers}


def _decode_json(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"))


def _clean_release(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    if item.get("draft") is True:
        return None
    tag = str(item.get("tag_name") or "")
    version = changelog.normalize_version(tag)
    if parse_version(version) is None:
        return None
    html_url = str(item.get("html_url") or "")
    if html_url and not allowed_release_url(html_url):
        html_url = RELEASE_PAGE_PREFIX + "releases/tag/" + tag
        if not allowed_release_url(html_url):
            html_url = RELEASE_PAGE_PREFIX
    body = str(item.get("body") or "")
    if len(body) > changelog.MAX_MD_CHARS:
        body = body[: changelog.MAX_MD_CHARS]
    return {
        "tag_name": tag,
        "version": version,
        "name": str(item.get("name") or tag),
        "body": body,
        "html_url": html_url or (RELEASE_PAGE_PREFIX + "releases"),
        "prerelease": bool(item.get("prerelease")) or is_prerelease_tag(tag),
        "draft": False,
    }


def pick_latest_release(items: list[Any], include_prereleases: bool = False) -> dict[str, Any] | None:
    best = None
    best_key = None
    for item in items or []:
        cleaned = item if isinstance(item, dict) and "version" in item and "tag_name" in item else _clean_release(item)
        if not cleaned:
            continue
        if cleaned.get("draft"):
            continue
        if not include_prereleases and (cleaned.get("prerelease") or is_prerelease_tag(cleaned.get("tag_name"))):
            continue
        key = parse_version(cleaned.get("version") or cleaned.get("tag_name"))
        if key is None:
            continue
        if best_key is None or key > best_key:
            best = cleaned
            best_key = key
    return best


def _demo_releases() -> list[dict[str, Any]]:
    current = _current_version()
    return [
        _clean_release({
            "tag_name": "v1.7.0",
            "name": "Suncomm Control Center 1.7.0",
            "body": (
                "Example notes for a newer demo version. "
                "Open What's new to read every version between yours and this one.\n\n"
                "### Added\n"
                "- Example notes for a newer demo version.\n"
                "- A second line so the What's new panel has more than one version.\n\n"
                "See [the release page](https://github.com/jameslapc/suncomm-control-center/releases/tag/v1.7.0)."
            ),
            "html_url": "https://github.com/jameslapc/suncomm-control-center/releases/tag/v1.7.0",
            "prerelease": False,
            "draft": False,
        }),
        _clean_release({
            "tag_name": "v1.6.5",
            "name": "Suncomm Control Center 1.6.5",
            "body": (
                "### Fixed\n"
                "- Example middle version used only in demo mode.\n"
                "- Installed version in this demo is " + current + "."
            ),
            "html_url": "https://github.com/jameslapc/suncomm-control-center/releases/tag/v1.6.5",
            "prerelease": False,
            "draft": False,
        }),
    ]


def _settings(app: Any) -> dict[str, Any]:
    cfg = app.cfg
    return {
        "check_enabled": bool(cfg.get("update_check_enabled", True)),
        "include_prereleases": bool(cfg.get("update_include_prereleases", False)),
        "skipped_version": str(cfg.get("update_skipped_version") or ""),
        "remind_until": float(cfg.get("update_remind_until") or 0),
    }


def _save_app_cfg(app: Any) -> None:
    saver = getattr(app, "_save_cfg_preserving_forced_demo", None)
    if callable(saver):
        saver()
    else:
        _ui().save_config(app.cfg)


def _message_for(result: dict[str, Any]) -> str:
    if result.get("last_result") == "error" and not result.get("latest"):
        return "Couldn't check, try again later"
    if result.get("update_available"):
        return "Version " + str(result.get("latest")) + " is available"
    if result.get("last_result") == "error":
        return "Couldn't check, try again later"
    if result.get("latest") or result.get("last_result") == "current":
        return "You're up to date"
    if result.get("last_result") == "never":
        return "Couldn't check, try again later"
    return "You're up to date"


def status_payload(app: Any, cache: dict[str, Any] | None = None) -> dict[str, Any]:
    cache = load_cache() if cache is None else cache
    settings = _settings(app)
    current = _current_version()
    demo = _is_demo(app)
    latest_rel = None
    if demo:
        latest_rel = pick_latest_release(_demo_releases(), settings["include_prereleases"])
        last_result = "demo"
        last_checked = time.time()
        error = ""
    else:
        latest_rel = cache.get("latest_release") if isinstance(cache.get("latest_release"), dict) else None
        last_result = str(cache.get("last_result") or "never")
        last_checked = float(cache.get("last_checked") or 0)
        error = str(cache.get("last_error") or "")
        if latest_rel and not settings["include_prereleases"] and (
            latest_rel.get("prerelease") or is_prerelease_tag(latest_rel.get("tag_name"))
        ):
            latest_rel = pick_latest_release(cache.get("releases") or [], False)

    latest = str((latest_rel or {}).get("version") or "")
    cmp = compare_versions(latest, current) if latest else None
    update_available = bool(cmp is not None and cmp > 0)
    skipped = settings["skipped_version"]
    remind_until = settings["remind_until"]
    notify = update_available
    if skipped and latest and changelog.normalize_version(skipped) == latest:
        notify = False
    if remind_until and time.time() < remind_until:
        notify = False
    notes = str((latest_rel or {}).get("body") or "")
    first_para = notes.strip().split("\n\n", 1)[0] if notes.strip() else ""
    html_url = str((latest_rel or {}).get("html_url") or (RELEASE_PAGE_PREFIX + "releases"))
    if not allowed_release_url(html_url):
        html_url = RELEASE_PAGE_PREFIX + "releases"
    payload = {
        "ok": True,
        "demo": demo,
        "current": current,
        "latest": latest,
        "update_available": update_available,
        "notify": notify,
        "notes_plain": changelog.plain_summary(first_para or notes) if notes else "",
        "html_url": html_url,
        "check_enabled": settings["check_enabled"],
        "include_prereleases": settings["include_prereleases"],
        "skipped_version": skipped,
        "remind_until": remind_until,
        "last_checked": last_checked,
        "last_result": last_result,
        "error": error if last_result == "error" else "",
    }
    payload["message"] = _message_for(payload)
    if demo:
        payload["message"] = "Version " + latest + " is available" if update_available else "You're up to date"
    return payload


def _due(cache: dict[str, Any], force: bool) -> bool:
    if force:
        return True
    last = float(cache.get("last_checked") or 0)
    if last <= 0:
        return True
    return (time.time() - last) >= CHECK_INTERVAL_SEC


def _fetch_json(url: str, etag: str | None, cached_body: Any) -> tuple[Any, str | None, str | None]:
    reply = _http_get(url, etag)
    status = int(reply.get("status") or 0)
    headers = reply.get("headers") or {}
    new_etag = headers.get("ETag") or headers.get("Etag") or etag
    if status == 304:
        return cached_body, new_etag, None
    if status == 200:
        try:
            data = _decode_json(reply.get("body") or b"")
        except Exception:
            logging.debug("update check got bad JSON from %s", url, exc_info=True)
            return cached_body, etag, "bad-json"
        return data, new_etag, None
    logging.debug("update check HTTP %s from %s", status, url)
    if status in (403, 429):
        return cached_body, etag, "rate-limit" if status == 429 or status == 403 else "http"
    if status == 404:
        return cached_body, etag, "not-found"
    return cached_body, etag, "http-" + str(status)


def check_for_updates(app: Any, force: bool = False) -> dict[str, Any]:
    if _is_demo(app):
        return status_payload(app, cache={})

    settings = _settings(app)
    cache = load_cache()
    if not force and not settings["check_enabled"]:
        return status_payload(app, cache)
    if not _due(cache, force):
        return status_payload(app, cache)

    with _check_lock:
        cache = load_cache()
        if not _due(cache, force) and not force:
            return status_payload(app, cache)
        error = None
        try:
            latest_data, latest_etag, latest_err = _fetch_json(
                LATEST_URL, cache.get("etag_latest"), cache.get("latest_raw")
            )
            list_data, list_etag, list_err = _fetch_json(
                RELEASES_URL, cache.get("etag_releases"), cache.get("releases_raw")
            )
            error = latest_err or list_err
            latest_clean = _clean_release(latest_data) if isinstance(latest_data, dict) else None
            releases_clean = []
            if isinstance(list_data, list):
                for item in list_data:
                    cleaned = _clean_release(item)
                    if cleaned:
                        releases_clean.append(cleaned)
            include_pre = settings["include_prereleases"]
            picked = None
            if include_pre:
                picked = pick_latest_release(releases_clean or ([latest_clean] if latest_clean else []), True)
            else:
                picked = latest_clean if latest_clean and not latest_clean.get("prerelease") else None
                if picked is None:
                    picked = pick_latest_release(releases_clean, False)
            cache.update({
                "etag_latest": latest_etag,
                "etag_releases": list_etag,
                "latest_raw": latest_data if isinstance(latest_data, dict) else cache.get("latest_raw"),
                "releases_raw": list_data if isinstance(list_data, list) else cache.get("releases_raw"),
                "latest_release": picked,
                "releases": releases_clean,
                "last_checked": time.time(),
            })
            if picked:
                cache["last_result"] = "ok"
                cache["last_error"] = ""
            elif error:
                cache["last_result"] = "error"
                cache["last_error"] = error
            else:
                cache["last_result"] = "current"
                cache["last_error"] = ""
            save_cache(cache)
        except Exception as exc:
            logging.debug("update check failed: %s", exc, exc_info=True)
            cache["last_checked"] = time.time()
            cache["last_result"] = "error"
            cache["last_error"] = "unavailable"
            try:
                save_cache(cache)
            except Exception:
                logging.debug("could not save update cache", exc_info=True)
        return status_payload(app, cache)


def _notes_from_releases(releases: list[dict[str, Any]], current: str, latest: str) -> list[dict[str, Any]]:
    chosen = []
    low = parse_version(current)
    high = parse_version(latest)
    if low is None or high is None:
        return []
    for item in releases:
        key = parse_version(item.get("version"))
        if key is None:
            continue
        if low < key <= high:
            body = str(item.get("body") or "")
            chosen.append({
                "version": item["version"],
                "body": body,
                "html": changelog.render_markdown(body),
                "html_url": item.get("html_url") or "",
            })
    chosen.sort(key=lambda s: parse_version(s["version"]) or (0, 0, 0, 0, ""), reverse=True)
    return chosen[: changelog.MAX_VERSIONS]


def whats_new_payload(app: Any) -> dict[str, Any]:
    status = status_payload(app)
    current = status["current"]
    latest = status["latest"] or current
    versions: list[dict[str, Any]] = []
    source = "releases"
    if _is_demo(app):
        versions = _notes_from_releases(_demo_releases(), current, latest)
        source = "demo"
    else:
        cache = load_cache()
        releases = cache.get("releases") if isinstance(cache.get("releases"), list) else []
        versions = _notes_from_releases(releases, current, latest)
        if not versions:
            latest_rel = cache.get("latest_release") if isinstance(cache.get("latest_release"), dict) else None
            if latest_rel and latest_rel.get("body"):
                body = str(latest_rel.get("body") or "")
                versions = [{
                    "version": latest_rel.get("version") or latest,
                    "body": body,
                    "html": changelog.render_markdown(body),
                    "html_url": latest_rel.get("html_url") or "",
                }]
                source = "latest"
    return {
        "ok": True,
        "current": current,
        "latest": latest,
        "source": source,
        "versions": versions,
    }


def bundled_changelog_payload(version: str | None = None) -> dict[str, Any]:
    wanted = changelog.normalize_version(version or _current_version())
    try:
        return changelog.bundled_section(wanted)
    except changelog.ChangelogError as exc:
        return {"ok": False, "error": str(exc), "version": wanted, "html": "", "body": ""}


def remind_later(app: Any) -> dict[str, Any]:
    with getattr(app, "_lock", threading.Lock()):
        app.cfg["update_remind_until"] = time.time() + REMIND_LATER_SEC
        _save_app_cfg(app)
    return status_payload(app)


def skip_version(app: Any, version: str | None = None) -> dict[str, Any]:
    status = status_payload(app)
    wanted = changelog.normalize_version(version or status.get("latest") or "")
    with getattr(app, "_lock", threading.Lock()):
        app.cfg["update_skipped_version"] = wanted
        app.cfg["update_remind_until"] = 0
        _save_app_cfg(app)
    return status_payload(app)


def set_update_settings(app: Any, body: dict[str, Any]) -> dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    with getattr(app, "_lock", threading.Lock()):
        if "check_enabled" in body:
            app.cfg["update_check_enabled"] = bool(body.get("check_enabled"))
        if "include_prereleases" in body:
            app.cfg["update_include_prereleases"] = bool(body.get("include_prereleases"))
        if body.get("reset_prompts") and _is_demo(app):
            app.cfg["update_skipped_version"] = ""
            app.cfg["update_remind_until"] = 0
        _save_app_cfg(app)
    return status_payload(app)


def open_release_url(app: Any, url: str, open_browser: bool = True) -> dict[str, Any]:
    target = str(url or "").strip()
    if not allowed_release_url(target):
        return {"ok": False, "error": "That download link is not allowed."}
    if open_browser:
        try:
            webbrowser.open(target)
        except Exception:
            logging.debug("could not open release URL", exc_info=True)
            return {"ok": False, "error": "Could not open the release page."}
    return {"ok": True, "url": target}


def maybe_start_background_check(app: Any) -> None:
    if _is_demo(app):
        return
    settings = _settings(app)
    if not settings["check_enabled"]:
        return
    cache = load_cache()
    if not _due(cache, False):
        return

    def run() -> None:
        try:
            check_for_updates(app, force=False)
        except Exception:
            logging.debug("background update check failed", exc_info=True)

    threading.Thread(target=run, name="scc-update-check", daemon=True).start()


def schedule_startup_check(app: Any, delay: float = STARTUP_DELAY_SEC) -> None:
    global _startup_started
    with _runtime_lock:
        if _startup_started:
            return
        _startup_started = True

    def run() -> None:
        time.sleep(max(0.2, float(delay)))
        maybe_start_background_check(app)

    threading.Thread(target=run, name="scc-update-startup", daemon=True).start()
