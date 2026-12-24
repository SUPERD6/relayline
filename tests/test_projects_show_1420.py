"""A missing exact match in the catalog must not be confused with another project's alias."""
import json

from ccx import cli, projects
from ccx.config import paths
from test_resolve_gone_name_1400 import _catalog_with_gone_name


def test_show_explains_the_missing_match_and_names_the_competitor(tmp_path, capsys):
    _, catalog = _catalog_with_gone_name(tmp_path)
    projects.save(paths(), catalog)
    assert cli.main(["projects", "show", "old-name"]) == 3
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False
    message = result["error"]
    assert "old-name" in message and "live-one" in message
    assert "gone" in message and "gone/old-name" in message.replace("\\", "/")
