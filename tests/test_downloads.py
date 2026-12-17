from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from openwrt_builder import upstream
from openwrt_builder.planning import plan


def test_distinct_builders():
    root = Path.cwd()
    result = plan(root)
    assert len(result["builders"]["include"]) == 2
    a, b, c = result["matrix"]["include"]
    assert a["builder"] == b["builder"] != c["builder"]
    assert plan(root, base=root)["builders"]["include"] == []
    snapshot = plan(root, device="bpi-r4-pro-4e")
    assert snapshot["matrix"]["include"][0]["builder"] != a["builder"]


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
