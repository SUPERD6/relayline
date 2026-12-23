"""#919: a `ccx config set` key is declared in one place. One entry in ccx/settings.py SETTINGS, with its check, is all
that set / get / list, the parser's choices and the error messages need. The fake keys exist only inside the test."""
import copy
import json
import pickle
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import cli, config, settings  # noqa: E402


def test_one_entry_is_all_a_new_key_needs(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.setenv("CCX_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setitem(settings.SETTINGS, "lead.fake_919",
                        settings.Setting(str, "only this test has it", choices=("a", "b", "c")))
    monkeypatch.setitem(settings.SETTINGS, "lead.plain_919", (int, "a plain pair needs no check"))

    def run(*argv):
        code = cli.main(["config", *argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    assert run("set", "lead.fake_919", "b")[0] == 0
    assert run("set", "lead.plain_919", "7")[0] == 0
    assert json.loads(run("get", "lead.fake_919")[1]) == {"lead.fake_919": "b"}
    listed = json.loads(run("list")[1])
    assert listed["lead.fake_919"] == {"value": "b", "help": "only this test has it"}
    assert listed["lead.plain_919"]["value"] == 7
    code, out, err = run("set", "lead.fake_919", "d")
    assert code != 0 and "lead.fake_919 must be a, b or c" in out + err
    assert config.load_config(config.paths())["lead"]["fake_919"] == "b"


@pytest.mark.parametrize("rebuild", [copy.deepcopy, lambda s: pickle.loads(pickle.dumps(s))], ids=["copy", "pickle"])
def test_a_copy_of_settings_keeps_the_checks(rebuild, tmp_path, monkeypatch):
    again = rebuild(settings.SETTINGS)
    assert again == settings.SETTINGS
    monkeypatch.setattr(settings, "SETTINGS", again)
    for key, raw, message in (
            ("ui.lang", "x", "ui.lang must be zh or en"),                                              # choices
            ("run.max_usd", "-1", "run.max_usd must be 0 (no limit) or a positive amount"),            # before
            ("memory.suggest_expire_days", "-1",                                                       # after
             "memory.suggest_expire_days must be a non-negative integer (0 = never expire)")):
        with pytest.raises(ValueError, match=re.escape(message)):
            settings.set_setting(config.Paths(tmp_path), key, raw)
