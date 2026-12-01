"""Dirty-file fingerprint: an in-repo directory junction is treated like an in-repo directory symlink (#723).

Real junctions are made on Windows only (no admin rights needed); nothing global is patched.
"""
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from ccx import relay_state

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="directory junctions exist on Windows only")


def _junction(link: Path, target: Path) -> None:
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    if done.returncode != 0:
        pytest.skip(f"cannot create a junction: {done.stdout}{done.stderr}")


def _fp(repo: Path, name: str = "lnk") -> str:
    with patch("ccx.relay_state.Path.open", side_effect=AssertionError("must not read through the link")):
        return relay_state.fingerprint(repo, [name], float("inf"))


@windows_only
def test_in_repo_junction_is_not_unknown_and_repoint_changes_it(tmp_path):
    repo = tmp_path / "repo"
    (repo / "a").mkdir(parents=True)
    (repo / "b").mkdir()
    (repo / "a" / "f.txt").write_text("a", encoding="utf-8")
    _junction(repo / "lnk", repo / "a")
    first = _fp(repo)
    assert first != "Unknown"
    assert _fp(repo) == first
    # Edits inside the target are not followed (same as a symlink): the link itself is what is hashed.
    (repo / "a" / "f.txt").write_text("changed", encoding="utf-8")
    assert _fp(repo) == first
    # Re-pointing the junction is seen.
    subprocess.run(["cmd", "/c", "rmdir", str(repo / "lnk")], check=True, capture_output=True)
    _junction(repo / "lnk", repo / "b")
    assert _fp(repo) not in ("Unknown", first)


@windows_only
def test_in_repo_junction_and_symlink_both_hash_the_link(tmp_path):
    repo = tmp_path / "repo"
    (repo / "a").mkdir(parents=True)
    (repo / "b").mkdir()
    _junction(repo / "jn", repo / "a")
    try:
        (repo / "sl").symlink_to(repo / "a", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    # Both are usable and both react to re-pointing.
    jn, sl = _fp(repo, "jn"), _fp(repo, "sl")
    assert "Unknown" not in (jn, sl)
    subprocess.run(["cmd", "/c", "rmdir", str(repo / "jn")], check=True, capture_output=True)
    (repo / "sl").unlink()
    _junction(repo / "jn", repo / "b")
    (repo / "sl").symlink_to(repo / "b", target_is_directory=True)
    assert _fp(repo, "jn") not in ("Unknown", jn)
    assert _fp(repo, "sl") not in ("Unknown", sl)


def test_plain_directory_still_unknown(tmp_path):
    """Conservative: a real directory (not a link) is not hashed, so it stays Unknown, as before."""
    (tmp_path / "d").mkdir()
    assert relay_state.fingerprint(tmp_path, ["d"], float("inf")) == "Unknown"


def test_existing_non_file_with_a_readable_link_target_is_hashed_by_target(tmp_path):
    """Platform-neutral: only `ccx.relay_state.link_target` is replaced (no global os.* patching)."""
    (tmp_path / "d").mkdir()

    def fp(target):
        with patch("ccx.relay_state.link_target", return_value=target):
            return relay_state.fingerprint(tmp_path, ["d"], float("inf"))

    one = fp("J:\\one")
    assert one != "Unknown"
    assert fp("J:\\one") == one
    assert fp("J:\\two") != one
    assert fp(None) == "Unknown"
