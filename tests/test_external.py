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
