"""Resolve, install and verify pinned external packages."""

import hashlib
import re
from pathlib import Path

from . import argon, upx
from .github_assets import download_release_asset
from .models import External, Theme, Tool


def resolve_asset(
    provider: Theme | Tool, tag: str, *, token: str | None = None
) -> tuple[Theme | Tool, bytes]:
    if isinstance(provider, Theme):
        name, checksum, data = download_release_asset(
            provider.repository, tag, argon.THEME_ASSET_PATTERN, token=token
        )
        version, _ = argon.inspect_theme(data)
        details = {"version": version}
    else:
        base = upx.archive_base(tag)
        name, checksum, data = download_release_asset(
            provider.repository, tag, re.escape(base + ".tar.xz"), token=token
        )
        member = base + "/upx"
        data = upx.extract_tool(data, member)
        details = {"member": member, "executable_sha256": hashlib.sha256(data).hexdigest()}
    values = provider.model_dump() | {"asset": name, "sha256": checksum, "tag": tag} | details
    return External.model_validate(values).root, data


def verified_asset(pin: Theme | Tool, *, token: str | None = None) -> bytes:
    current, payload = resolve_asset(pin, pin.tag, token=token)
    if current != pin:
        raise ValueError("External pin differs from the verified upstream release")
    return payload


def stage_external(
    pins: dict, builder: Path, files: Path, architecture: str, *, token: str | None = None
) -> list[str]:
    settings = (builder / ".config").read_text().splitlines()
    packages = []
    for name, values in pins.items():
        pin = External.model_validate(values).root
        if isinstance(pin, Theme):
            argon.prepare_theme(settings, files)
            argon.stage_theme(pin, builder, files, verified_asset(pin, token=token))
            packages.append(name)
        else:
            upx.check_target(settings, architecture)
            upx.stage_tool(pin, files, verified_asset(pin, token=token))
    return packages


def check_external(
    pins: dict, builder: Path, root: Path, installed: dict[str, str], filesystem: str
) -> None:
    for name, values in pins.items():
        pin = External.model_validate(values).root
        if isinstance(pin, Theme):
            argon.verify_theme(name, pin, builder, root, installed)
        else:
            upx.verify_tool(name, pin, builder, root, installed, filesystem)
