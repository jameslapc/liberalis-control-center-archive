#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep a Changelog parser and a small, safe Markdown renderer."""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
CHANGELOG_PATH = ROOT / "CHANGELOG.md"
GITHUB_REPO_PREFIX = "https://github.com/jameslapc/suncomm-control-center/"
MAX_MD_CHARS = 16000
MAX_HTML_CHARS = 24000
MAX_VERSIONS = 12

_HEADING_RE = re.compile(
    r"^## \[([^\]]+)\](?:\s+-\s+(\d{4}-\d{2}-\d{2}))?\s*$",
    re.M,
)
_VERSION_RE = re.compile(
    r"^v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?$"
)


class ChangelogError(ValueError):
    """Raised when a requested changelog section is missing or unreadable."""


def allowed_github_url(url: str) -> bool:
    raw = str(url or "").strip()
    if not raw.startswith(GITHUB_REPO_PREFIX) and raw != GITHUB_REPO_PREFIX[:-1]:
        return False
    if any(c in raw for c in (" ", "\n", "\r", "\t", "<", ">", '"', "'")):
        return False
    lowered = raw.lower()
    if "javascript:" in lowered or "data:" in lowered:
        return False
    return True


def normalize_version(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith("refs/tags/"):
        text = text[len("refs/tags/"):]
    if text[:1] in ("v", "V"):
        text = text[1:]
    return text


def parse_changelog(text: str) -> list[dict[str, str]]:
    src = str(text or "")
    matches = list(_HEADING_RE.finditer(src))
    sections: list[dict[str, str]] = []
    for i, match in enumerate(matches):
        version = normalize_version(match.group(1))
        if not _VERSION_RE.match(version):
            continue
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(src)
        body = src[start:end].strip()
        sections.append({
            "version": version,
            "date": match.group(2) or "",
            "body": body,
        })
    return sections


def extract_section(text: str, version: str) -> str:
    wanted = normalize_version(version)
    for section in parse_changelog(text):
        if section["version"] == wanted:
            return section["body"]
    raise ChangelogError("CHANGELOG.md has no section for version " + wanted)


def extract_for_release(text: str, version: str) -> dict[str, Any]:
    try:
        body = extract_section(text, version)
    except ChangelogError as exc:
        return {"ok": False, "error": str(exc), "body": ""}
    if not body.strip():
        return {"ok": False, "error": "CHANGELOG.md section is empty", "body": ""}
    return {"ok": True, "error": "", "body": body}


def _version_key(version: str) -> tuple:
    parsed = _VERSION_RE.match(normalize_version(version) or "")
    if not parsed:
        return (-1, -1, -1, 0, "")
    pre = parsed.group("pre")
    # Final releases sort after their pre-releases.
    pre_rank = 1 if not pre else 0
    return (
        int(parsed.group("major")),
        int(parsed.group("minor")),
        int(parsed.group("patch")),
        pre_rank,
        pre or "",
    )


def versions_between(text: str, installed: str, latest: str) -> list[dict[str, str]]:
    low = _version_key(installed)
    high = _version_key(latest)
    chosen = []
    for section in parse_changelog(text):
        key = _version_key(section["version"])
        if key[0] < 0:
            continue
        if low < key <= high:
            chosen.append(section)
    chosen.sort(key=lambda s: _version_key(s["version"]), reverse=True)
    return chosen[:MAX_VERSIONS]


def _clip(text: str, limit: int) -> str:
    raw = str(text or "")
    if len(raw) <= limit:
        return raw
    return raw[:limit].rstrip() + "\n…"


def _render_inline(text: str) -> str:
    src = str(text or "")
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        if src[i] == "`":
            end = src.find("`", i + 1)
            if end != -1:
                out.append("<code>" + html.escape(src[i + 1:end]) + "</code>")
                i = end + 1
                continue
        if src.startswith("**", i):
            end = src.find("**", i + 2)
            if end != -1:
                out.append("<strong>" + html.escape(src[i + 2:end]) + "</strong>")
                i = end + 2
                continue
        if src[i] == "[":
            close = src.find("]", i + 1)
            if close != -1 and close + 1 < n and src[close + 1] == "(":
                end = src.find(")", close + 2)
                if end != -1:
                    label = src[i + 1:close]
                    url = src[close + 2:end].strip()
                    safe_label = html.escape(label)
                    if allowed_github_url(url):
                        out.append(
                            '<a href="' + html.escape(url, quote=True) +
                            '" rel="noopener noreferrer">' + safe_label + "</a>"
                        )
                    else:
                        out.append(safe_label)
                    i = end + 1
                    continue
        out.append(html.escape(src[i]))
        i += 1
    return "".join(out)


def render_markdown(text: str) -> str:
    src = _clip(text, MAX_MD_CHARS)
    lines = src.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    html_parts: list[str] = []
    in_list = False

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            html_parts.append("</ul>")
            in_list = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            close_list()
            continue
        heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        if heading:
            close_list()
            level = len(heading.group(1))
            html_parts.append(f"<h{level}>" + _render_inline(heading.group(2)) + f"</h{level}>")
            continue
        bullet = re.match(r"^[-*]\s+(.*)$", stripped)
        if bullet:
            if not in_list:
                html_parts.append("<ul>")
                in_list = True
            html_parts.append("<li>" + _render_inline(bullet.group(1)) + "</li>")
            continue
        close_list()
        html_parts.append("<p>" + _render_inline(stripped) + "</p>")
    close_list()
    rendered = "\n".join(html_parts)
    return _clip(rendered, MAX_HTML_CHARS)


def plain_summary(text: str, limit: int = 280) -> str:
    src = _clip(text, MAX_MD_CHARS)
    src = re.sub(r"```.*?```", " ", src, flags=re.S)
    src = re.sub(r"`([^`]*)`", r"\1", src)
    src = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", src)
    src = re.sub(r"^#+\s*", "", src, flags=re.M)
    src = re.sub(r"^[-*]\s+", "", src, flags=re.M)
    src = re.sub(r"[*_>`]", "", src)
    src = re.sub(r"\s+", " ", src).strip()
    if len(src) > limit:
        src = src[: limit - 1].rstrip() + "…"
    return src


def load_bundled_changelog() -> str:
    try:
        return CHANGELOG_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        raise ChangelogError("CHANGELOG.md could not be read") from exc


def bundled_section(version: str) -> dict[str, Any]:
    text = load_bundled_changelog()
    body = extract_section(text, version)
    return {
        "ok": True,
        "version": normalize_version(version),
        "body": body,
        "html": render_markdown(body),
        "summary": plain_summary(body),
        "source": "bundled",
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] == "extract":
        version = args[1]
        path = Path(args[2]) if len(args) > 2 else CHANGELOG_PATH
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            print("CHANGELOG.md is missing", file=sys.stderr)
            return 1
        result = extract_for_release(text, version)
        if not result["ok"]:
            print(result["error"], file=sys.stderr)
            return 1
        sys.stdout.write(result["body"].rstrip() + "\n")
        return 0
    print("Usage: python changelog.py extract <version> [CHANGELOG.md]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
