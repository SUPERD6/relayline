"""#1314: a role that names the model and leaves only the effort to difficulty (`codex:<model>:auto`) with
security.allowed_models listing just that model was refused as a whole ("none of the models task-routing can rank ...
is in security.allowed_models"). The model is fixed by the role, so the list is checked for that model only; the
sizing lookup that estimates the effort is not limited by it. A fixed model the list does not name is still refused
before anything starts. Fakes only; no CLI is started (tests/vendor_combo.py)."""
import json

from vendor_combo import installed, pinned

MODEL = "gpt-6.3-astra"


def _main(capsys, *argv):
    from ccx.cli import main
    capsys.readouterr()
    rc = main(list(argv))
    text = capsys.readouterr().out
    return rc, json.loads(text[text.index("{"):]) if "{" in text else {}


def _setup(monkeypatch, allow: str):
    installed(monkeypatch, ("codex",))
    pinned(monkeypatch)
    from ccx.config import paths
    from ccx.settings import set_setting
    set_setting(paths(), "security.allowed_models", allow)


def _run(capsys, role_value: str, *extra):
    from ccx.config import paths
    from ccx.roles import set_role
    from pathlib import Path
    set_role(paths(), Path.cwd(), "build", role_value)
    return _main(capsys, "run", "--role", "build", "--dry-run", "--no-ab", "--files", "1", "--coupling", "one",
                 "--minutes", "5", *extra, "implement parser")


def test_fixed_model_with_auto_effort_is_not_refused_when_listed(monkeypatch, capsys):
    _setup(monkeypatch, f"codex:{MODEL}")
    rc, out = _run(capsys, f"codex:{MODEL}:auto")
    assert rc == 0 and out.get("ok", True) is not False, out
    assert "security.allowed_models" not in json.dumps(out), out
    assert MODEL in json.dumps(out)


def test_fixed_model_not_on_the_list_is_still_refused(monkeypatch, capsys):
    _setup(monkeypatch, "codex:some-other-model")
    rc, out = _run(capsys, f"codex:{MODEL}:auto")
    # the refusal must name the role's fixed model: only the check on the first attempt says that (the ranking pick's
    # own refusal does not), so this fails if that check is lost
    assert rc != 0 and "security.allowed_models" in json.dumps(out) and MODEL in json.dumps(out), (rc, out)
