"""L0 ("propose only") also holds for a plain `ccx run` and `ccx q run`: no --project, no --autonomy. At L1 and L2
a plain run goes on as before. Real CLI in a subprocess, fake agents."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_projects import run_ccx, run_env  # noqa: E402

from ccx.config import paths, set_setting  # noqa: E402

RUN = ("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off")


def calls(tmp_path):
    f = tmp_path / "calls.jsonl"
    return f.read_text(encoding="utf-8").splitlines() if f.exists() else []


def work(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    return d


def queue_one(env, d):
    code, out = run_ccx(env, "q", "add", "rename foo", "--brief", "rename foo to bar in a.py", "--to", "codex",
                        "--mode", "read", "--minutes", "5", "--cwd", str(d))
    assert code == 0, out


def level(tmp_path, value):
    set_setting(paths(), "autonomy.level", value)


def test_l0_plain_run_dispatches_nothing_in_write_and_read_mode(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    for mode in ("write", "read"):
        code, out = run_ccx(env, *RUN, "--mode", mode, "--cwd", str(d), "rename foo to bar in a.py")
        assert code == 0 and out["delegated"] is False and "L0" in out["why"], out
        assert out["autonomy"]["level"] == "L0" and "--approved" in out["next"]
    assert not calls(tmp_path)


def test_l0_plain_run_goes_with_approved(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "read", "--approved", "--cwd", str(d), "explain a.py")
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out


def test_l0_dry_run_still_shows_the_plan(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    code, out = run_ccx(env, *RUN, "--mode", "write", "--dry-run", "--cwd", str(d), "rename foo to bar in a.py")
    assert code == 0 and "autonomy" not in out and not calls(tmp_path), out


def test_l0_q_run_starts_no_item_and_says_why(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--cwd", str(d))
    assert code == 0 and out["delegated"] is False and "L0" in out["why"] and "--approved" in out["next"], out
    assert out["autonomy"]["source"] == "config"
    assert not calls(tmp_path)


def test_l0_q_run_goes_with_approved(tmp_path):
    level(tmp_path, "L0")
    env, d = run_env(tmp_path), work(tmp_path)
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--approved", "--cwd", str(d))
    assert code == 0 and out.get("delegated") is not False and len(calls(tmp_path)) == 1, out


def test_default_l1_plain_write_run_still_goes(tmp_path):
    env, d = run_env(tmp_path), work(tmp_path)
    env["FAKE_TOUCH"] = "1"
    code, out = run_ccx(env, *RUN, "--mode", "write", "--cwd", str(d), "rename foo to bar in a.py")
    assert code == 0 and "autonomy" not in out and len(calls(tmp_path)) == 1, out


def test_project_file_l0_stops_a_plain_run_and_q_run_when_config_is_l2(tmp_path):
    level(tmp_path, "L2")
    env, d = run_env(tmp_path), work(tmp_path)
    (d / ".ccx").mkdir()
    (d / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
    code, out = run_ccx(env, *RUN, "--mode", "read", "--cwd", str(d), "explain a.py")
    assert code == 0 and out["delegated"] is False and out["autonomy"]["source"] == "project .ccx/autonomy.toml", out
    queue_one(env, d)
    code, out = run_ccx(env, "q", "run", "--max", "1", "--from", "claude", "--cwd", str(d))
    assert code == 0 and out["delegated"] is False and out["autonomy"]["level"] == "L0", out
    assert not calls(tmp_path)
