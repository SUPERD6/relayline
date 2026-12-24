"""#1880: on codex-cli 0.177.3 the model catalog, not --disable multi_agent(_v2), turns Codex's own sub-agent tools on.
A run that must not start agents of its own (--no-subagents, a provider run) gets a catalog without those keys where
ccx can read Codex's; where it cannot, run.json and the receipt say it was only told (fake CLIs only)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx.agents import codex as cx  # noqa: E402
from test_ccx import Env  # noqa: E402

CACHE = {"fetched_at": "x", "etag": "1", "models": [
    {"slug": "gpt-6.3-astra", "tool_mode": "code_mode_only", "multi_agent_version": "v2",
     "multi_agent_reasoning_effort": "xhigh", "context_window": 1},
    {"slug": "gpt-6-luna", "multi_agent_version": "v2"}]}


def _home(tmp_path, monkeypatch, cache):
    home = tmp_path / "codex-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(home))
    if cache is not None:
        (home / "models_cache.json").write_text(cache if isinstance(cache, str) else json.dumps(cache), encoding="utf-8")
    return home


def test_the_catalog_keeps_every_model_and_drops_only_the_sub_agent_keys(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch, CACHE)
    args = cx.no_subagent_catalog("gpt-6.3-astra", tmp_path)
    assert args[0] == "-c" and args[1].startswith("model_catalog_json=")
    got = json.loads((tmp_path / cx.SUBAGENT_CATALOG_FILE).read_text(encoding="utf-8"))
    assert [m["slug"] for m in got["models"]] == ["gpt-6.3-astra", "gpt-6-luna"]
    assert got["models"][0] == {"slug": "gpt-6.3-astra", "tool_mode": "code_mode_only", "context_window": 1}
    assert json.loads(args[1].split("=", 1)[1]) == str(tmp_path / cx.SUBAGENT_CATALOG_FILE)   # a TOML string


def test_nothing_where_the_catalog_cannot_be_used(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch, CACHE)
    assert cx.no_subagent_catalog("deepseek-v9", tmp_path) == []          # a provider's model: its catalog stays
    _home(tmp_path, monkeypatch, None)
    (tmp_path / "codex-home" / "models_cache.json").unlink(missing_ok=True)
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []        # no cache
    _home(tmp_path, monkeypatch, "{not json")
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []
    _home(tmp_path, monkeypatch, {"models": "x"})
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []
    monkeypatch.setenv("CODEX_HOME", "relative")                         # the child would read it elsewhere
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "sqlite"))
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []
    assert not (tmp_path / cx.SUBAGENT_CATALOG_FILE).exists()


class TestNoSubagentsRun(Env):
    def _run(self, *extra):
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--new", *extra, "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        return out, self.calls()[-1]["argv"], rec

    def test_removed_when_the_catalog_lists_the_model(self):
        out, argv, rec = self._run("--no-subagents")
        model = argv[argv.index("-m") + 1]
        (self.home_codex / "models_cache.json").write_text(json.dumps(
            {"models": [{"slug": model, "multi_agent_version": "v2"}]}), encoding="utf-8")
        out, argv, rec = self._run("--no-subagents")
        cat = [a for a in argv if a.startswith("model_catalog_json=")]
        self.assertEqual(len(cat), 1)
        self.assertEqual(rec["subagent_tools"], "removed")
        self.assertNotIn("subagent_tools", out)

    def test_told_only_is_said_in_the_receipt(self):
        (self.home_codex / "models_cache.json").unlink(missing_ok=True)
        out, argv, rec = self._run("--no-subagents")
        self.assertFalse([a for a in argv if a.startswith("model_catalog_json=")])
        self.assertEqual(rec["subagent_tools"], "told only")
        self.assertEqual(out["subagent_tools"], "told only")
        self.assertIn("only told not to start any", self.ccx("show", out["run_id"]).stdout)

    def test_allowed_runs_are_left_alone(self):
        out, argv, rec = self._run()
        self.assertFalse([a for a in argv if a.startswith("model_catalog_json=")])
        self.assertNotIn("subagent_tools", rec)
