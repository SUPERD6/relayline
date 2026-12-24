"""Keep projects show exact even when a sentence would resolve to a live project."""
import json

from ccx import cli, projects
from ccx.config import paths
from test_resolve_gone_name_1400 import _catalog_with_gone_name


def test_show_does_not_fall_back_to_sentence_search(tmp_path, capsys):
    _, catalog = _catalog_with_gone_name(tmp_path)
    projects.save(paths(), catalog)
    words = "fix the live-one project"
    assert projects.resolve(catalog, words)["name"] == "live-one"
    assert cli.main(["projects", "show", words]) == 3
    assert "no project named" in json.loads(capsys.readouterr().out)["error"]
