import hashlib

import pytest

from openwrt_builder.config import resolve


def test_resolution(root):
    path = root / "config/devices/gl-mt6000.yaml"
    with path.open("a") as stream:
        stream.write("packages: [htop, -ppp, luci, -ppp, on, yes]\n")
    result = resolve(root)
    assert result.devices["gl-mt6000"]["packages"] == ["-ppp", "htop", "luci", "on", "yes"]
    assert result.devices["cudy-tr3000"]["packages"] == ["luci"]


@pytest.mark.parametrize(
    "content,message",
    [
        ("packages: []\npackages: []", "duplicate key"),
        ("packages: []\nextra: true", "extra_forbidden"),
        ("packages: [true]", "string_type"),
        ("packages: htop", "list_type"),
        ("packages: ['-']", "string_pattern_mismatch"),
        ("packages: [luci, -luci]", "Conflicting package"),
        ("packages: [-htop]", "Conflicting package"),
        ("%YAML 1.1\n---\npackages: []", "Expected YAML 1.2"),
        ("packages: [", "expected"),
    ],
)
def test_invalid_common(root, content, message):
    (root / "config/common.yaml").write_text(content)
    with pytest.raises(ValueError, match=message):
        resolve(root)


@pytest.mark.parametrize(
    "edit,message",
    [
        ("missing", "Undefined features"),
        ("../private", "string_pattern_mismatch"),
    ],
)
def test_bad_feature(root, edit, message):
    path = root / "config/devices/gl-mt6000.yaml"
    path.write_text(path.read_text().replace("monitoring", edit))
    with pytest.raises(ValueError, match=message):
        resolve(root)


def overlay(root, path, data="test"):
    file = root / "overlays" / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(data)
    file.chmod(0o755)
    return file


def test_overlay_deduplication_and_mode(root):
    overlay(root, "common/etc/example")
    file = overlay(root, "features/monitoring/etc/example")
    assert resolve(root).devices["gl-mt6000"]["overlays"] == {
        "etc/example": {"sha256": hashlib.sha256(b"test").hexdigest(), "mode": 0o755}
    }
    file.chmod(0o644)
    with pytest.raises(ValueError, match="Conflicting overlay"):
        resolve(root)


@pytest.mark.parametrize("path", ["etc/example", "etc", "etc/example/child"])
def test_overlay_collision(root, path):
    overlay(root, "features/monitoring/etc/example")
    overlay(root, f"devices/gl-mt6000/{path}", "other")
    with pytest.raises(ValueError, match="overlay|Overlay"):
        resolve(root)


@pytest.mark.parametrize("name", ["overlays", "overlays/common", "overlays/common/etc/link"])
def test_overlay_symlinks(root, name):
    link = root / name
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(root / "config")
    with pytest.raises(ValueError, match="Unsafe overlay"):
        resolve(root)


def test_ambiguous_path(root):
    overlay(root, r"common/etc/..\escape")
    with pytest.raises(ValueError, match="Unsafe overlay"):
        resolve(root)


def test_removals_across_layers(root):
    (root / "config/common.yaml").write_text("packages: [-ppp, luci]")
    (root / "config/features/monitoring.yaml").write_text("packages: [-ppp, -dnsmasq]")
    path = root / "config/devices/gl-mt6000.yaml"
    original = path.read_text()
    path.write_text(original + "packages: [-dnsmasq, htop]\n")
    assert resolve(root).devices["gl-mt6000"]["packages"] == [
        "-dnsmasq",
        "-ppp",
        "htop",
        "luci",
    ]
    path.write_text(original + "packages: [ppp]\n")
    with pytest.raises(ValueError, match="Conflicting package changes: ppp"):
        resolve(root)
