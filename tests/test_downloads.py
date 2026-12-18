from concurrent.futures import ThreadPoolExecutor

import pytest

from openwrt_builder import upstream
from openwrt_builder.planning import plan


@pytest.mark.parametrize("migrated", [False, True])
def test_distinct_builders(root, migrated):
    from openwrt_builder.config import resolve

    snapshot = "bpi-r4-pro-4e"
    for path in (root / "config/devices").glob("*.yaml"):
        target = "rockchip/armv8" if path.stem == "rock-pi-e" else "mediatek/filogic"
        text = path.read_text().replace("test/target", target)
        if migrated:
            text = text.replace("channel: snapshot", "channel: stable")
        path.write_text(text)
    version = resolve(root).upstream.stable.version
    result = plan(root)

    def groups(result):
        return {row["device"]: row["builder"] for row in result["matrix"]["include"]}

    stable = groups(result)
    filogic = {"cudy-tr3000", "gl-mt6000"}
    if migrated:
        filogic.add(snapshot)
    assert set(stable) == filogic | {"rock-pi-e"}
    assert {stable[key] for key in filogic} == {f"{version}-mediatek-filogic"}
    assert stable["rock-pi-e"] == f"{version}-rockchip-armv8"
    assert len(result["builders"]["include"]) == 2
    assert {(b["target"], b["channel"]) for b in result["builders"]["include"]} == {
        ("rockchip/armv8", "stable"),
        ("mediatek/filogic", "stable"),
    }
    assert not plan(root, base=root)["builders"]["include"]
    manual = plan(root, device=snapshot, channel="snapshot" if migrated else None)
    assert groups(manual) == {snapshot: "snapshot-mediatek-filogic"}
    assert not manual["release"]["members"]


def test_signed_pin_consumption(root, monkeypatch):
    import base64
    import hashlib
    import json

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from openwrt_builder.config import resolve

    config = resolve(root)
    inputs = config.devices["gl-mt6000"]
    version = config.upstream.stable.version
    key = Ed25519PrivateKey.generate()
    header = b"Ed12345678"
    monkeypatch.setattr(upstream, "PUBLIC_KEY", header + key.public_key().public_bytes_raw())
    archive = f"openwrt-imagebuilder-{version}-test-target.Linux-x86_64.tar.zst"
    files = {
        archive: b"builder",
        "profiles.json": json.dumps(
            {
                "target": inputs["target"],
                "version_number": version,
                "version_code": "r1-ab",
                "profiles": {inputs["profile"]: {"image_prefix": "test"}},
            }
        ).encode(),
    }
    sums = "".join(
        f"{hashlib.sha256(data).hexdigest()} *{name}\n" for name, data in files.items()
    ).encode()
    files["sha256sums"] = sums
    files["sha256sums.sig"] = b"untrusted comment: test\n" + base64.b64encode(
        header + key.sign(sums)
    )
    monkeypatch.setattr(
        upstream, "download", lambda url, path: path.write_bytes(files[path.name])
    )
    from openwrt_builder.publication import verify_builder

    monkeypatch.chdir(root)
    pin = root / "pin"
    pin.mkdir()
    _, url, path, signed = upstream.target_index(
        pin, config.upstream, inputs["target"], stable=True
    )
    cached = root / "archive" / path.name
    expected = upstream.signed_digest(path, signed)
    assert upstream.ensure_archive(url, cached, signed) == expected
    from shutil import copytree

    saved = copytree(pin, root / f"work/pins/pin-{version}-test-target-1")
    record = {
        **inputs,
        "version": version,
        "channel": "stable",
        "revision": "r1-ab",
        "image_prefix": "test",
        "imagebuilder_sha256": expected,
    }
    verify_builder(record, config, "1")
    with pytest.raises(ValueError, match="Unexpected pin directory name"):
        verify_builder(record, config, "2")
    with pytest.raises(ValueError, match="signed builder"):
        verify_builder(record | {"imagebuilder_sha256": "b" * 64}, config, "1")
    (saved / "profiles.json").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="profile checksum"):
        verify_builder(record, config, "1")
    files[archive] = b"changed upstream"
    assert (
        upstream.fetch(root, config.upstream, config.resolved_devices["gl-mt6000"])[1][
            "imagebuilder_sha256"
        ]
        == expected
    )
    cached.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        upstream.fetch(root, config.upstream, config.resolved_devices["gl-mt6000"])
    (pin / "sha256sums").write_bytes(signed + b" ")
    with pytest.raises(ValueError, match="signature"):
        upstream.fetch(root, config.upstream, config.resolved_devices["gl-mt6000"])


def test_verified_downloads(tmp_path, monkeypatch):
    source = tmp_path / "builder"
    source.write_bytes(b"immutable archive")
    digest = upstream.digest(source)
    sums = f"{digest} *builder".encode()
    calls = []

    def download(url, path):
        calls.append(url)
        path.write_bytes(source.read_bytes())

    monkeypatch.setattr(upstream, "download", download)

    def consume(path):
        return upstream.ensure_archive("official", path, sums)

    cached = tmp_path / "prepare" / source.name
    assert consume(cached) == digest
    paths = [tmp_path / name / source.name for name in ("a", "b")]
    for path in paths:
        path.parent.mkdir()
        path.write_bytes(cached.read_bytes())
    with ThreadPoolExecutor() as pool:
        assert list(pool.map(consume, paths)) == [digest, digest]
    assert calls == ["official/builder"]
    paths[0].write_bytes(b"corrupt")
    assert consume(paths[0]) == digest
    source.write_bytes(b"rotated snapshot")
    paths[1].unlink()
    with pytest.raises(ValueError, match="Checksum"):
        consume(paths[1])
