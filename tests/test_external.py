import shutil
from pathlib import Path

import pytest

from openwrt_builder.config import resolve
from openwrt_builder.planning import plan


@pytest.fixture
def catalog(root):
    return shutil.copytree(Path("config/external"), root / "config/external")


def test_scoped_pin(root, catalog):
    device = root / "config/devices/gl-mt6000.yaml"
    with device.open("a") as out:
        out.write("external_packages: [upx, upx]\nprovisional: false\n")
    with (root / "config/devices/rock-pi-e.yaml").open("a") as out:
        out.write("provisional: false\n")
    base = shutil.copytree(root / "config", root / "old/config").parent
    for name in ("luci-theme-argon", "upx"):
        path = catalog / f"{name}.yaml"
        current = path.read_text()
        import re

        path.write_text(re.sub(r"\nsha256: .*", "\nsha256: " + "a" * 64, current))
        result = plan(root, base=base, event="pull_request")
        assert [row["device"] for row in result["matrix"]["include"]] == (
            ["gl-mt6000"] if name == "upx" else []
        )
    assert plan(root, base=base, event="push", main=True, enabled=True)["release"][
        "members"
    ] == ["gl-mt6000", "rock-pi-e"]
    assert list(resolve(root).devices["gl-mt6000"]["external_packages"]) == ["upx"]


def test_common_feature_device_union(root, catalog):
    (root / "config/common.yaml").write_text("packages: [sample]\nexternal_packages: [upx]")
    (root / "config/features/monitoring.yaml").write_text(
        "external_packages: [upx,luci-theme-argon]"
    )
    d = resolve(root).devices["gl-mt6000"]
    assert d["packages"] == ["sample"]
    assert set(d["external_packages"]) == {"luci-theme-argon", "upx"}


@pytest.mark.parametrize("package", ["upx", "-upx"])
def test_conflicting_origin(root, catalog, package):
    (root / "config/common.yaml").write_text(f"packages: [{package}]\nexternal_packages: [upx]")
    with pytest.raises(ValueError, match="origins"):
        resolve(root)


def test_unknown_provider(root):
    (root / "config/common.yaml").write_text("external_packages: [unknown]")
    with pytest.raises(ValueError, match="Unknown external"):
        resolve(root)


@pytest.mark.parametrize(
    "path", ["usr/bin/upx", "usr/bin", "usr/bin/upx/other", "www/luci-static/argon/a"]
)
def test_collision(root, catalog, path):
    (root / "config/common.yaml").write_text("external_packages: [upx,luci-theme-argon]")
    file = root / "overlays/common" / path
    file.parent.mkdir(parents=True)
    file.touch()
    with pytest.raises(ValueError, match="collision"):
        resolve(root)


def test_duplicate_provider(root, catalog):
    shutil.copyfile(catalog / "upx.yaml", catalog / "again.yaml")
    with pytest.raises(ValueError, match="ID mismatch"):
        resolve(root)


@pytest.mark.parametrize("name", ["upx", "luci-theme-argon"])
def test_tag_only_update(root, catalog, name):
    import re

    file = catalog / f"{name}.yaml"
    file.write_text(re.sub("tag: .*", "tag: v9.9.9", file.read_text()))
    with pytest.raises(ValueError, match="Refresh"):
        resolve(root)


def test_wrong_target(root, catalog):
    from openwrt_builder.external import stage_external

    (root / "config/common.yaml").write_text("external_packages: [upx]")
    pins = resolve(root).devices["gl-mt6000"]["external_packages"]
    (root / ".config").write_text('CONFIG_TARGET_ARCH_PACKAGES="x86_64"')
    with pytest.raises(ValueError, match="target"):
        stage_external(pins, root, root / "files", "x86_64")


def archive_fixture(data, kind, member_name="bin/upx"):
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as archive:
        member = tarfile.TarInfo("../upx" if kind == "escape" else member_name)
        member.mode = 0o644 if kind == "mode" else 0o755
        member.size = len(data)
        if kind == "link":
            member.type = tarfile.SYMTYPE
        archive.addfile(member, io.BytesIO(data))
        if kind == "duplicate":
            archive.addfile(member, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize(
    "kind",
    ["valid", "escape", "link", "duplicate", "mode", "cpu", "dynamic", "large", "interpreter"],
)
def test_tool_archive(kind):
    import struct

    from openwrt_builder.upx import extract_tool

    data = bytearray(120)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HH", data, 16, 2, 62 if kind == "cpu" else 183)
    struct.pack_into("<Q", data, 32, 64)
    struct.pack_into("<HH", data, 54, 56, 1)
    struct.pack_into("<I", data, 64, {"dynamic": 2, "interpreter": 3}.get(kind, 1))
    if kind == "large":
        data.extend(bytes(4 * 1024 * 1024))
    payload = archive_fixture(data, kind)
    if kind == "valid":
        assert extract_tool(payload, "bin/upx") == data
    else:
        with pytest.raises(ValueError):
            extract_tool(payload, "bin/upx")


def apk_fixture(name="luci-theme-argon", arch="noarch", deps=None):
    import struct
    import zlib

    from openwrt_builder.argon import DEPENDENCIES

    block = bytearray(8)

    def string(value):
        offset = len(block)
        block.extend(bytes([len(value)]) + value.encode())
        return offset | 0x80000000

    def obj(*fields):
        offset = len(block)
        block.extend(struct.pack(f"<{len(fields) + 1}I", len(fields) + 1, *fields))
        return offset | 0xE0000000

    requires = obj(*(obj(string(dep)) for dep in sorted(deps or DEPENDENCIES)))
    info = obj(string(name), string("1.2.3-r1"), 0, 0, string(arch), *([0] * 9), requires)
    entries = obj(obj(string("settings")))
    paths = obj(obj(string("etc"), 0, entries))
    struct.pack_into("<I", block, 4, obj(info, paths))
    return b"ADBd" + zlib.compress(
        b"ADB.pckg" + struct.pack("<I", len(block) + 4) + block, wbits=-15
    )


def test_apk_metadata():
    from openwrt_builder.argon import inspect_theme

    assert inspect_theme(apk_fixture())[0] == "1.2.3-r1"
    for data in (
        b"bad",
        apk_fixture("other"),
        apk_fixture(arch="x86_64"),
        apk_fixture(deps={"other"}),
    ):
        with pytest.raises(ValueError):
            inspect_theme(data)


@pytest.mark.parametrize(
    "issue",
    [
        "ok",
        "ambiguous",
        "missing",
        "digest",
        "wrong_tag",
        "draft",
        "prerelease",
        "stale",
        "filename",
    ],
)
def test_release_evidence(monkeypatch, issue):
    import hashlib
    import json

    from openwrt_builder import external as ex
    from openwrt_builder import github_assets

    data = apk_fixture()
    digest = hashlib.sha256(data).hexdigest()
    pin = ex.Theme(
        kind="apk",
        repository="jerrykuku/luci-theme-argon",
        tag="v1.2.3",
        version="1.2.3-r1",
        asset="luci-theme-argon-1.2.3-r1.apk",
        sha256="a" * 64 if issue == "stale" else digest,
        architecture="noarch",
        destination="packages",
    )
    asset = {"name": pin.asset, "digest": "sha256:" + digest, "size": len(data)}
    release = {
        "tag_name": pin.tag,
        "draft": False,
        "prerelease": False,
        "assets": [
            asset,
            {"name": "luci-app-argon-config-1.2.3-r1.apk"},
            {"name": "translations.ipk"},
        ],
    }
    if issue == "ambiguous":
        release["assets"].append(asset)
    if issue == "missing":
        del asset["digest"]
    if issue == "digest":
        asset["digest"] = "sha256:" + "b" * 64
    if issue == "wrong_tag":
        release["tag_name"] = "v1.0.0"
    if issue in ("draft", "prerelease"):
        release[issue] = True
    if issue == "filename":
        asset["name"] = "luci-theme-argon-0.1.0-r1.apk"
    monkeypatch.setattr(
        github_assets,
        "read",
        lambda url, **kwargs: json.dumps(release).encode() if "api.github.com" in url else data,
    )
    if issue == "ok":
        assert ex.verified_asset(pin) == data
    else:
        with pytest.raises(ValueError):
            ex.verified_asset(pin)


@pytest.mark.parametrize("name", ["upx", "luci-theme-argon"])
def test_renovate_matches(name, renovate_rule):
    import re

    rule, dependency = renovate_rule(f"config/external/{name}.yaml")
    assert rule["datasourceTemplate"] == "github-releases"
    version = re.compile(rule["extractVersionTemplate"].replace("(?<", "(?P<"))
    path = Path("config/external") / f"{name}.yaml"
    from openwrt_builder.config import load
    from openwrt_builder.models import External

    pin = load(path, External).root
    assert dependency == {"depName": pin.repository, "currentValue": pin.tag[1:]}
    assert version.fullmatch(pin.tag)
    assert not version.fullmatch(pin.tag + "-rc1")


def test_apk_file_collision(tmp_path):
    from openwrt_builder.argon import inspect_theme

    inspect_theme(apk_fixture(), tmp_path)
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc/settings").touch()
    with pytest.raises(ValueError, match="collision"):
        inspect_theme(apk_fixture(), tmp_path)


@pytest.mark.parametrize("upgrade", [False, True])
def test_argon_default(tmp_path, upgrade):
    import subprocess

    from openwrt_builder.argon import DEFAULT, PRESERVE

    marker = tmp_path / "10_disable_services"
    if upgrade:
        marker.touch()
    scripts = [
        s.replace("/etc/uci-defaults/10_disable_services", str(marker))
        for s in (PRESERVE, DEFAULT)
    ]
    result = subprocess.check_output(
        ["sh", "-c", 'uci() { echo "$@"; }\n' + "\n".join(f"( {s}\n)" for s in scripts)],
        text=True,
    )
    assert ("set luci.main.mediaurlbase=/luci-static/argon" in result) == (not upgrade)
    assert ("set luci.themes.Argon=" in result) == upgrade


def test_pin_diff_against_legacy_and_current_baselines(tmp_path):
    from openwrt_builder.comparison import compare

    previous = {"tag": "test", "manifest": "pkg - 1", "artifacts": []}
    pins = {"tool": {"sha256": "a" * 64, "destination": "/usr/bin/tool"}}

    def diff(new):
        return compare(previous, "pkg - 1", [], tmp_path, new)["external_packages"]

    assert diff(pins) == {"tool": {"before": None, "after": pins["tool"]}}
    previous["external_packages"] = pins
    assert diff(pins) == {}
    assert diff({}) == {"tool": {"before": pins["tool"], "after": None}}
    changed = pins["tool"] | {"sha256": "b" * 64}
    assert diff({"tool": changed}) == {"tool": {"before": pins["tool"], "after": changed}}


def test_release_token_is_scoped_to_initial_metadata_request(monkeypatch):
    from io import BytesIO
    from urllib.request import HTTPRedirectHandler

    from openwrt_builder import github_assets

    requests = []

    def capture(request, timeout):
        requests.append(request)
        return BytesIO(b"fixture")

    monkeypatch.setattr(github_assets, "urlopen", capture)
    api = "https://api.github.com/repos/upx/upx/releases/tags/v1.2.3"
    asset = "https://github.com/upx/upx/releases/download/v1.2.3/tool"
    github_assets.read(api, token="test-only")
    github_assets.read(api)
    github_assets.read(asset, token="test-only")
    github_assets.read("https://api.github.com.example.org/repos/demo", token="test-only")
    first = requests[0]
    assert first.get_header("Authorization") == "Bearer test-only"
    redirect = HTTPRedirectHandler().redirect_request(first, None, 302, "", {}, asset)
    for request in [*requests[1:], redirect]:
        assert not request.has_header("Authorization")


@pytest.mark.parametrize(("status", "token"), [(403, None), (429, "test-only")])
def test_quota_diagnostics_exclude_credentials(root, catalog, monkeypatch, status, token):
    from urllib.error import HTTPError

    from openwrt_builder import external, github_assets
    from openwrt_builder.config import load
    from openwrt_builder.models import External

    pin = load(catalog / "upx.yaml", External).root
    error = HTTPError(
        "https://example.org",
        status,
        "denied",
        {
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": "12345",
            "Retry-After": "90",
            "X-RateLimit-Limit": "sensitive",
            "Other": "sensitive",
        },
        None,
    )

    def reject(url, **kwargs):
        assert kwargs["token"] == token
        raise error

    monkeypatch.setattr(github_assets, "read", reject)
    with pytest.raises(HTTPError) as caught:
        external.verified_asset(pin, token=token)
    assert caught.value is error
    assert error.__notes__ == [
        f"GitHub release metadata for {pin.repository} {pin.tag} "
        + ("(authenticated)." if token else "(anonymous)."),
        "X-RateLimit-Remaining: 0",
        "X-RateLimit-Reset: 12345",
        "Retry-After: 90",
    ]


@pytest.mark.parametrize(
    "problem",
    ["", "archive-digest", "executable-digest", "squashfs-digest", "mode", "dependency"],
)
def test_external_package_pipeline(tmp_path, monkeypatch, problem):
    import hashlib
    import json
    import struct
    import subprocess

    from openwrt_builder import argon, external, github_assets
    from openwrt_builder.models import Theme, Tool

    binary = bytearray(120)
    binary[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HH", binary, 16, 2, 183)
    struct.pack_into("<Q", binary, 32, 64)
    struct.pack_into("<HH", binary, 54, 56, 1)
    struct.pack_into("<I", binary, 64, 1)
    member = "upx-1.2.3-arm64_linux/upx"
    archive = archive_fixture(binary, "valid", member)
    apk = apk_fixture()
    theme = Theme(
        kind="apk",
        repository="jerrykuku/luci-theme-argon",
        tag="v1.2.3",
        asset="luci-theme-argon-1.2.3-r1.apk",
        version="1.2.3-r1",
        sha256=hashlib.sha256(apk).hexdigest(),
        architecture="noarch",
        destination="packages",
    )
    tool = Tool(
        kind="executable",
        repository="upx/upx",
        tag="v1.2.3",
        asset="upx-1.2.3-arm64_linux.tar.xz",
        sha256="0" * 64 if problem == "archive-digest" else hashlib.sha256(archive).hexdigest(),
        executable_sha256=(
            "0" * 64 if problem == "executable-digest" else hashlib.sha256(binary).hexdigest()
        ),
        architecture="aarch64",
        member=member,
        destination="/usr/bin/upx",
        mode="0755",
    )
    pins = {"luci-theme-argon": theme.model_dump(), "upx": tool.model_dump()}
    downloads = []

    def read(url, *, token=None):
        downloads.append((url, token))
        pin, payload = (tool, archive) if "/upx/upx/" in url else (theme, apk)
        if url.startswith("https://api.github.com/"):
            return json.dumps(
                {
                    "tag_name": pin.tag,
                    "draft": False,
                    "prerelease": False,
                    "assets": [
                        {
                            "name": pin.asset,
                            "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
                            "size": len(payload),
                        }
                    ],
                }
            ).encode()
        return payload

    monkeypatch.setattr(github_assets, "read", read)
    builder = tmp_path / "builder"
    builder.mkdir()
    (builder / ".config").write_text(
        'CONFIG_SIGNATURE_CHECK=y\nCONFIG_TARGET_ARCH_PACKAGES="aarch64_generic"\n'
    )
    root = tmp_path / "root"
    if problem in {"archive-digest", "executable-digest"}:
        with pytest.raises(ValueError, match="External pin differs"):
            external.stage_external(pins, builder, root, "aarch64_generic", token="test-only")
        assert not (root / "usr/bin/upx").exists()
        return
    assert external.stage_external(
        pins, builder, root, "aarch64_generic", token="test-only"
    ) == ["luci-theme-argon"]
    assert downloads == [
        (f"https://api.github.com/repos/{pin.repository}/releases/tags/{pin.tag}", "test-only")
        if metadata
        else (
            f"https://github.com/{pin.repository}/releases/download/{pin.tag}/{pin.asset}",
            None,
        )
        for pin in (theme, tool)
        for metadata in (True, False)
    ]
    assert (builder / "packages" / theme.asset).read_bytes() == apk
    assert (root / "etc/uci-defaults/09-argon-preserve").read_text() == argon.PRESERVE
    assert (root / "etc/uci-defaults/99-argon-default").read_text() == argon.DEFAULT
    (root / "etc/uci-defaults/30_luci-theme-argon").touch()
    (root / "www/luci-static/argon").mkdir(parents=True)
    installed = dict.fromkeys(argon.DEPENDENCIES, "1") | {"luci-theme-argon": "1.2.3-r1"}
    upx = root / "usr/bin/upx"
    assert upx.read_bytes() == binary and upx.stat().st_mode & 0o777 == 0o755
    image = builder / "build_dir/target-test/linux-test/root.squashfs"
    image.parent.mkdir(parents=True)
    image.touch()
    signature_checks = []

    def check_output(args):
        assert args == ["unsquashfs", "-cat", image, "usr/bin/upx"]
        return bytes(binary) if problem != "squashfs-digest" else b"corrupted"

    monkeypatch.setattr(
        subprocess, "run", lambda args, *, check: signature_checks.append((args, check))
    )
    monkeypatch.setattr(subprocess, "check_output", check_output)
    if problem == "mode":
        upx.chmod(0o644)
    if problem == "dependency":
        del installed["libc"]
    if problem:
        with pytest.raises(ValueError):
            external.check_external(pins, builder, root, installed, "squashfs")
    else:
        external.check_external(pins, builder, root, installed, "squashfs")
    assert signature_checks == [
        (
            [
                builder / "staging_dir/host/bin/apk",
                "verify",
                "--keys-dir",
                builder / "keys",
                builder / "packages/packages.adb",
            ],
            True,
        )
    ]
