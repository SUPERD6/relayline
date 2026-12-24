"""#1880: on codex-cli 0.177.3 the model catalog, not --disable multi_agent(_v2), turns Codex's own sub-agent tools on.
A run that must not start agents of its own (--no-subagents, a provider run) gets a catalog without those keys where
ccx can read Codex's; where it cannot, run.json and the receipt say it was only told (fake CLIs only)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx.agents import codex as cx  # noqa: E402
from test_ccx import Env  # noqa: E402

CACHE = {"fetched_at": "x", "etag": "1", "client_version": "0.163.0", "models": [
    {"slug": "gpt-6.3-astra", "tool_mode": "code_mode_only", "multi_agent_version": "v2",
     "multi_agent_reasoning_effort": "xhigh", "context_window": 1},
    {"slug": "gpt-6-luna", "multi_agent_version": "v2"}]}


def _home(tmp_path, monkeypatch, cache):
    monkeypatch.setattr(cx, "cli_version", lambda agent: "codex-cli 0.163.0 (fake)")
    home = tmp_path / "codex-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(home))
    if cache is not None:
        (home / "models_cache.json").write_text(cache if isinstance(cache, str) else json.dumps(cache), encoding="utf-8")
    return home


def test_the_catalog_keeps_every_model_and_drops_only_the_sub_agent_keys(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch, CACHE)
    folder = tmp_path / "catalogs"
    args = cx.no_subagent_catalog("gpt-6.3-astra", folder)
    assert args[0] == "-c" and args[1].startswith("model_catalog_json=")
    (f,) = folder.iterdir()
    got = json.loads(f.read_text(encoding="utf-8"))
    assert [m["slug"] for m in got["models"]] == ["gpt-6.3-astra", "gpt-6-luna"]
    assert got["models"][0] == {"slug": "gpt-6.3-astra", "tool_mode": "code_mode_only", "context_window": 1}
    assert json.loads(args[1].split("=", 1)[1]) == str(f.resolve())                     # a TOML string
    assert cx.no_subagent_catalog("gpt-6.3-astra", folder) == args and len(list(folder.iterdir())) == 1  # reused
    _home(tmp_path, monkeypatch, {**CACHE, "fetched_at": "y"})                           # a refresh, same models
    assert cx.no_subagent_catalog("gpt-6.3-astra", folder) == args
    _home(tmp_path, monkeypatch, {**CACHE, "models": CACHE["models"][:1]})              # Codex's catalog changed
    assert cx.no_subagent_catalog("gpt-6.3-astra", folder) != args and len(list(folder.iterdir())) == 2


def test_nothing_where_the_catalog_cannot_be_used(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch, CACHE)
    assert cx.no_subagent_catalog("deepseek-v9", tmp_path) == []          # a provider's model: its catalog stays
    _home(tmp_path, monkeypatch, None)
    (tmp_path / "codex-home" / "models_cache.json").unlink(missing_ok=True)
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []        # no cache
    _home(tmp_path, monkeypatch, "{not json")
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []
    _home(tmp_path, monkeypatch, {"client_version": "0.163.0", "models": "x"})
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []       # another shape
    _home(tmp_path, monkeypatch, {**CACHE, "client_version": "0.162.0"})
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []       # written by another Codex
    _home(tmp_path, monkeypatch, {k: v for k, v in CACHE.items() if k != "client_version"})
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []
    _home(tmp_path, monkeypatch, CACHE)
    monkeypatch.setattr(cx, "cli_version", lambda agent: "")            # the version is unknown
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []
    monkeypatch.setenv("CODEX_HOME", "relative")                         # the child would read it elsewhere
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "sqlite"))
    assert cx.no_subagent_catalog("gpt-6.3-astra", tmp_path) == []
    assert not list(tmp_path.glob("model_catalog-*"))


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
            {"client_version": "0.163.0", "models": [{"slug": model, "multi_agent_version": "v2"}]}), encoding="utf-8")
        out, argv, rec = self._run("--no-subagents")
        cat = [a for a in argv if a.startswith("model_catalog_json=")]
        self.assertEqual(len(cat), 1)
        self.assertEqual(rec["subagent_tools"], "removed")
        self.assertNotIn("subagent_tools", out)

    def test_a_cache_of_another_codex_version_is_not_used(self):
        out, argv, rec = self._run("--no-subagents")
        model = argv[argv.index("-m") + 1]
        (self.home_codex / "models_cache.json").write_text(json.dumps(
            {"client_version": "0.150.0", "models": [{"slug": model, "multi_agent_version": "v2"}]}), encoding="utf-8")
        out, argv, rec = self._run("--no-subagents")
        self.assertFalse([a for a in argv if a.startswith("model_catalog_json=")])
        self.assertEqual(out["subagent_tools"], "told only")

    def test_told_only_is_said_in_the_receipt(self):
        (self.home_codex / "models_cache.json").unlink(missing_ok=True)
        out, argv, rec = self._run("--no-subagents")
        self.assertFalse([a for a in argv if a.startswith("model_catalog_json=")])
        self.assertEqual(rec["subagent_tools"], "told only")
        self.assertEqual(out["subagent_tools"], "told only")
        self.assertIn("only told not to start any", self.ccx("show", out["run_id"]).stdout)

    def _cache_for(self, model):
        (self.home_codex / "models_cache.json").write_text(json.dumps(
            {"client_version": "0.163.0", "models": [{"slug": model, "multi_agent_version": "v2"}]}), encoding="utf-8")

    def _provider(self, *extra, env_table=""):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(env_table, encoding="utf-8")
        r = self.ccx("run", "--from", "claude", "--provider", "deepseek-codex", "--model", "deepseek-flash",
                     "--mode", "read", *extra, "x", env={"DEEPSEEK_API_KEY": "test-key"})
        out = json.loads(r.stdout)
        self.assertTrue(out.get("ok"), r.stdout + r.stderr)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        return out, [a for a in self.calls()[-1]["argv"] if a.startswith("model_catalog_json=")], rec

    def test_a_child_with_another_home_is_only_told(self):
        self._cache_for("deepseek-flash")                                  # a catalog that lists the model
        out, cat, rec = self._provider("--no-subagents")
        self.assertEqual((len(cat), rec["subagent_tools"]), (1, "removed"))
        other = (self.hub / "other-codex").as_posix()
        out, cat, rec = self._provider("--no-subagents", env_table=(
            '[providers.deepseek-codex.env]\nDEEPSEEK_API_KEY = "$DEEPSEEK_API_KEY"\n'
            f'CODEX_HOME = "{other}"\nCODEX_SQLITE_HOME = "{other}"\n'))      # the child reads another catalog
        self.assertEqual((cat, rec["subagent_tools"]), ([], "told only"))

    def test_a_provider_run_that_may_start_agents_is_not_said_to_be_told(self):
        self._cache_for("gpt-6.3-astra")
        out, cat, rec = self._provider()
        self.assertEqual(rec["subagent_tools"], "flags only")       # its model is not in Codex's catalog
        self.assertNotIn("subagent_tools", out)
        self.assertNotIn("only told not to start any", self.ccx("show", out["run_id"]).stdout)

    def test_allowed_runs_are_left_alone(self):
        out, argv, rec = self._run()
        self.assertFalse([a for a in argv if a.startswith("model_catalog_json=")])
        self.assertNotIn("subagent_tools", rec)
