"""#1235: `--to <agent> --b N` for an agent task-routing has no price rows for (antigravity today; dsh, whose models are
rated under another name; any later tool) used to stop with "no rungs available for agents ...". It is now run on the tier
the difficulty maps to ([cold_start] bands), with the model [tiers] gives that agent, and `route.unrated` says why;
`security.allowed_models` still limits the model. Agents with price rows (codex, claude, deepseek) are picked as before.
Fakes only; no CLI is started (tests/vendor_combo.py)."""
import json

import pytest

from vendor_combo import installed, pinned

AGY_MODEL = "some-model"            # one the fake says it offers


def _tiers(rows: dict[str, str], agent: str = "antigravity") -> None:
    """The person's tiers.toml: `agent` gets `rows` ({"T1": model, ...}); no row = no model for that tier."""
    from ccx.config import paths
    f = paths().state / "tiers.toml"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join(f'[tiers.{t}]\n{agent} = {{ model = "{m}", effort = "default" }}\n' for t, m in rows.items()),
                 encoding="utf-8")


def _allow(*entries: str) -> None:
    from ccx.config import paths
    from ccx.settings import set_setting
    set_setting(paths(), "security.allowed_models", ";".join(entries))


def _setup(monkeypatch, have, rows=None, agent="antigravity"):
    installed(monkeypatch, have)
    pinned(monkeypatch)
    _tiers({t: AGY_MODEL for t in ("T1", "T2", "T3", "T4")} if rows is None else rows, agent)


def _resolve(spec: dict, caller: str = "user"):
    from ccx.commands.common import resolve
    from ccx.config import load_config, paths
    p = paths()
    return resolve(spec, caller, p, load_config(p))


def _main(capsys, *argv: str) -> tuple[int, dict, str]:
    from ccx.cli import main
    capsys.readouterr()
    rc = main(list(argv))
    cap = capsys.readouterr()
    text = cap.out
    return rc, json.loads(text[text.index("{"):]) if "{" in text else {}, cap.err


HAVE = [("codex", "antigravity"), ("claude", "antigravity"), ("antigravity",)]


@pytest.mark.parametrize("have", HAVE)
@pytest.mark.parametrize("b,tier", [(2, "T1"), (4, "T2"), (6, "T3"), (9, "T4")])
def test_named_agent_without_price_rows_runs_on_the_tier_its_difficulty_maps_to(monkeypatch, have, b, tier):
    _setup(monkeypatch, have)
    kw, route = _resolve({"to": "antigravity", "brief": "implement parser", "b": b})
    assert kw["to"] == "antigravity" and kw["tier"] == tier, (kw, route)
    assert route["b"] == b and route["tier"] == tier and route["source"] == "tier"
    assert "antigravity" in route["unrated"] and "price rows" in route["unrated"] and tier in route["unrated"]
    assert "--to auto" not in route["unrated"]                   # this is the named path, said as it is


def test_a_read_task_is_one_band_cheaper(monkeypatch):
    _setup(monkeypatch, ("codex", "antigravity"))
    kw, _ = _resolve({"to": "antigravity", "brief": "read the parser", "b": 4, "kind": "read"})
    assert kw["tier"] == "T1"                                    # [cold_start] read: T1 up to 4.0, default: T2


def test_a_tier_the_agent_has_no_model_for_gives_the_nearest_one_it_has(monkeypatch):
    _setup(monkeypatch, ("antigravity",), {"T1": "agy-low", "T2": "agy-mid"})
    kw, route = _resolve({"to": "antigravity", "brief": "x", "b": 9})
    assert kw["tier"] == "T2", route                             # T4 wanted; T3 and T4 are not configured: the nearest
    assert "T4" in route["unrated"] and "T2" in route["unrated"]
    _setup(monkeypatch, ("antigravity",), {"T3": "agy-high", "T4": "agy-top"})
    kw, route = _resolve({"to": "antigravity", "brief": "x", "b": 2})
    assert kw["tier"] == "T3" and "T1" in route["unrated"]


def test_nothing_configured_runs_on_the_accounts_own_model(monkeypatch, capsys):
    _setup(monkeypatch, ("antigravity",), {})
    rc, out, err = _main(capsys, "run", "--dry-run", "--to", "antigravity", "--b", "4", "--no-ab", "implement parser")
    assert rc == 0, out                                          # #1539; before: refused, "add a row to tiers.toml"
    assert "account's own model" in json.dumps(out) and "no tier to run it on" not in json.dumps(out), out
    assert "antigravity:default:default" in json.dumps(out)
    assert "Traceback" not in err and "no rungs available" not in json.dumps(out)
    rc, out, _ = _main(capsys, "route", "--to", "antigravity", "--b", "4", "implement parser")
    assert rc == 0 and "no rungs available" not in json.dumps(out)       # advice only: as without --b


def test_a_roles_effort_is_kept_on_the_accounts_own_model(monkeypatch, capsys):
    _setup(monkeypatch, ("antigravity",), {})
    from ccx.config import paths
    with (paths().state / "tiers.toml").open("a", encoding="utf-8") as f:
        f.write('[roles]\nbuild = "antigravity:auto:high"\n')
    rc, out, _ = _main(capsys, "run", "--dry-run", "--role", "build", "--tier", "T2", "--no-ab", "implement parser")
    assert rc == 0 and '"antigravity:default:high"' in json.dumps(out), out


def test_the_allowed_models_list_still_limits_the_model(monkeypatch, capsys):
    _setup(monkeypatch, ("codex", "antigravity"), {"T1": "agy-low", "T2": "agy-mid", "T3": "agy-high", "T4": "agy-top"})
    _allow("antigravity:agy-high")
    kw, route = _resolve({"to": "antigravity", "brief": "x", "b": 4})
    assert kw["tier"] == "T3", route                              # T2 (agy-mid) is not listed: the listed model's tier
    assert "security.allowed_models" in route["unrated"]
    _allow("antigravity:something-else")                          # nothing configured is listed
    from ccx.allowlist import ModelNotAllowed
    with pytest.raises(ModelNotAllowed) as e:
        _resolve({"to": "antigravity", "brief": "x", "b": 4})
    assert "security.allowed_models" in str(e.value)
    rc, out, _ = _main(capsys, "run", "--dry-run", "--to", "antigravity", "--b", "4", "--no-ab", "implement parser")
    assert rc == 3 and "security.allowed_models" in out["error"]
    rc, out, _ = _main(capsys, "route", "--to", "antigravity", "--b", "4", "implement parser")
    assert rc == 0 and out["refused"] == "security.allowed_models"      # `route` only advises, as for the rated ones


def test_ccx_route_and_run_say_why(monkeypatch, capsys):
    _setup(monkeypatch, ("codex", "antigravity"))
    rc, out, _ = _main(capsys, "route", "--to", "antigravity", "--b", "4", "implement parser")
    assert rc == 0 and out["tier"] == "T2" and "price rows" in out["unrated"]
    from ccx.commands.delegation import _route_summary
    assert any("price rows" in line for line in _route_summary(out))      # the plain lines for a person at a terminal
    rc, out, _ = _main(capsys, "run", "--dry-run", "--to", "antigravity", "--b", "4", "--no-ab", "implement parser")
    assert rc == 0, out
    assert out["route"]["unrated"] and out["route"]["tier"] == "T2"
    assert out["rungs"][0].startswith(f"antigravity:{AGY_MODEL}:")


def test_any_agent_without_price_rows_takes_the_same_path(monkeypatch):
    """dsh is rated under `deepseek` (not under its own name), so it had the same error with --b."""
    installed(monkeypatch, ("codex", "dsh"))
    pinned(monkeypatch)
    kw, route = _resolve({"to": "dsh", "brief": "x", "b": 4})
    assert kw["to"] == "dsh" and kw["tier"] == "T2" and "dsh" in route["unrated"]


@pytest.mark.parametrize("to", ["codex", "claude", "deepseek"])
def test_agents_with_price_rows_are_picked_by_task_routing_as_before(monkeypatch, to):
    _setup(monkeypatch, ("codex", "claude", "antigravity"))
    kw, route = _resolve({"to": to, "brief": "implement parser", "b": 4})
    assert route["source"] == "task-routing" and "unrated" not in route
    assert kw["to"] == to


def test_a_tier_or_a_model_given_with_the_difficulty_is_not_touched(monkeypatch):
    _setup(monkeypatch, ("codex", "antigravity"))
    kw, route = _resolve({"to": "antigravity", "brief": "x", "b": 4, "tier": "T3"})
    assert kw["tier"] == "T3" and "unrated" not in route and route["source"] == "tier"
    kw, route = _resolve({"to": "antigravity", "brief": "x", "b": 4, "model": "some-model"})
    assert kw["model"] == "some-model" and "unrated" not in route


def test_to_auto_with_only_antigravity_still_picks_by_keywords(monkeypatch):
    """What #1227 did for `--to auto` is not changed: the tier comes from the words of the task there."""
    _setup(monkeypatch, ("antigravity",))
    kw, route = _resolve({"to": "auto", "brief": "implement parser", "b": 9})
    assert kw["to"] == "antigravity" and route["source"] == "keywords" and "--to auto" in route["unrated"]


def test_ccx_batch_and_the_queue_go_through_the_same_resolver(monkeypatch, capsys, tmp_path):
    """`ccx batch` (and the queue: workqueue calls the same `resolve`) gives a task `minutes`, which makes a difficulty;
    a task naming antigravity ran into the error as well."""
    _setup(monkeypatch, ("codex", "antigravity"))
    work = tmp_path / "work"
    work.mkdir()
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tasks": [{"id": "a", "brief": "read the parser and list its entry points",
                                           "to": "antigravity", "minutes": 20, "mode": "read", "cwd": str(work)}]}),
                    encoding="utf-8")
    rc, out, err = _main(capsys, "batch", str(plan))
    assert rc == 0, (out, err)
    text = json.dumps(out)
    assert "no rungs available" not in text and '"tier": "T2"' in text and AGY_MODEL in text
    assert "price rows" in text                                  # rung_why names the tier's source


def test_a_tie_in_distance_takes_the_higher_tier(monkeypatch):
    _setup(monkeypatch, ("antigravity",), {"T1": "agy-low", "T3": "agy-high"})
    kw, route = _resolve({"to": "antigravity", "brief": "x", "b": 4})       # T2 wanted: T1 and T3 are one step away
    assert kw["tier"] == "T3", route


def test_without_a_cold_start_table_the_tier_comes_from_the_words(monkeypatch):
    _setup(monkeypatch, ("antigravity",))
    monkeypatch.setattr("ccx.plan.tier_for_difficulty", lambda cfg, kind, b: None)
    kw, route = _resolve({"to": "antigravity", "brief": "implement parser", "b": 9})
    assert kw["to"] == "antigravity" and route["source"] == "keywords" and "no [cold_start] table" in route["unrated"]


def test_nothing_configured_does_not_claim_a_tier(monkeypatch):
    _setup(monkeypatch, ("antigravity",), {})
    _, route = _resolve({"to": "antigravity", "brief": "x", "b": 4})
    assert "runs on the tier" not in route["unrated"] and "no model in any tier" in route["unrated"]


def test_the_line_for_to_auto_is_not_shown_where_it_was_not(monkeypatch, capsys):
    """The `unrated` key and its plain line are shown for the named path only; `--to auto` (#1227) prints as before."""
    from ccx.commands.delegation import ROUTE_KEYS, _route_summary, _shown_route
    _setup(monkeypatch, ("antigravity",))
    _, route = _resolve({"to": "auto", "brief": "implement parser", "b": 4})
    assert "unrated" in route and "unrated" not in _shown_route(route) and "unrated" not in ROUTE_KEYS
    rc, out, _ = _main(capsys, "route", "--b", "4", "implement parser")
    assert rc == 0 and out["unrated"] and not any("price rows" in line for line in _route_summary(out))
    _, named = _resolve({"to": "antigravity", "brief": "x", "b": 4})
    assert "unrated" in _shown_route(named)
