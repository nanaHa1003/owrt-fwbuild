"""Read GitHub release metadata and download bounded, verified assets."""

import hashlib
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .diagnostics import PublicDiagnosticNote

DOWNLOAD_LIMIT = 8 * 1024 * 1024


def read(url: str, *, token: str | None = None) -> bytes:
    request = Request(url, headers={"User-Agent": "owrt-fwbuild"})
    if token and url.startswith("https://api.github.com/repos/"):
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    with urlopen(request, timeout=60) as response:
        data = response.read(DOWNLOAD_LIMIT + 1)
    if len(data) > DOWNLOAD_LIMIT:
        raise ValueError("External asset too large")
    return data


def download_release_asset(
    repo: str, tag: str, pattern: str, *, token: str | None = None
) -> tuple[str, str, bytes]:
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Expected a stable release tag")
    try:
        release = json.loads(
            read(f"https://api.github.com/repos/{repo}/releases/tags/{tag}", token=token)
        )
    except HTTPError as exc:
        if exc.code in (403, 429):
            # Only report numeric quota headers, never request credentials or response bodies.
            mode = "authenticated" if token else "anonymous"
            exc.add_note(
                PublicDiagnosticNote(f"GitHub release metadata for {repo} {tag} ({mode}).")
            )
            for header in (
                "X-RateLimit-Limit",
                "X-RateLimit-Remaining",
                "X-RateLimit-Reset",
                "Retry-After",
            ):
                value = (exc.headers or {}).get(header, "")
                if re.fullmatch(r"[0-9]{1,12}", value):
                    exc.add_note(PublicDiagnosticNote(f"{header}: {value}"))
        raise
    if release["tag_name"] != tag or release["draft"] or release["prerelease"]:
        raise ValueError("Expected a published stable release")
    matches = [a for a in release["assets"] if re.fullmatch(pattern, a["name"])]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching release asset")
    asset = matches[0]
    name = asset["name"]
    value = asset.get("digest") or ""
    if not re.fullmatch("sha256:[0-9a-f]{64}", value):
        raise ValueError("Missing GitHub release digest")
    data = read(f"https://github.com/{repo}/releases/download/{tag}/{name}")
    checksum = hashlib.sha256(data).hexdigest()
    if value != "sha256:" + checksum or len(data) != asset["size"]:
        raise ValueError("Upstream asset digest or size mismatch")
    return name, checksum, data
