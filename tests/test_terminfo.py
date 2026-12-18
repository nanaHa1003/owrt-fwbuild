import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest


def test_ghostty_terminfo_matches_reviewed_source(tmp_path):
    if not shutil.which("tic") or not shutil.which("infocmp"):
        pytest.skip("Requires ncurses tic and infocmp")

    repo = Path(__file__).resolve().parents[1]
    database = repo / "overlays/common/usr/share/terminfo"
    entry = database / "x/xterm-ghostty"
    assert entry.is_file() and not entry.is_symlink()
    assert stat.S_IMODE(entry.stat().st_mode) == 0o644
    assert sorted(p.relative_to(database).as_posix() for p in database.rglob("*")) == [
        "x",
        "x/xterm-ghostty",
    ]
    source = repo / "docs/terminfo/xterm-ghostty.terminfo"
    subprocess.run(["tic", "-x", "-e", "xterm-ghostty", "-o", tmp_path, source], check=True)
    if sys.platform == "darwin":
        # Apple's ncurses reads a hexadecimal directory for the first byte.
        database = tmp_path / "installed"
        (database / "78").mkdir(parents=True)
        shutil.copyfile(entry, database / "78/xterm-ghostty")

    def capabilities(directory):
        result = subprocess.run(
            ["infocmp", "-x", "-1", "-A", directory, "xterm-ghostty"],
            check=True,
            capture_output=True,
            text=True,
        )
        return [line for line in result.stdout.splitlines() if not line.startswith("#")]

    assert capabilities(database) == capabilities(tmp_path)
