"""Exercise the independent unittest subprocess with a local stand-in reviewer."""
import json
import subprocess
from textwrap import indent

from ccx import review_tests
from ccx.config import Paths
from ccx.delegate import Request


def _review(tmp_path, method):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    case = {"file": "test_check.py", "task_quote": "check the result"}

    def reviewer(req, paths):
        if req.mode == "write":
            source = "import unittest\nclass Check(unittest.TestCase):\n" + indent(method, "    ")
            (req.cwd / "checks" / case["file"]).write_text(source, encoding="utf-8", newline="")
            (req.cwd / "manifest.json").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
        return {"ok": True, "agent": req.to, "result": {"status": "done", "open_questions": []}}

    record = {"run_id": "synthetic"}
    review_tests.run_review(Request(to="codex", brief=case["task_quote"]), Paths(tmp_path), {},
                            record, tmp_path, tmp_path / "run", [("claude", "haiku", "low")],
                            "asked", run_agent=reviewer)
    result = record["review"]
    assert result["tests_run"] == 1, result
    return result


def test_subtest_value_error_fails(tmp_path):
    result = _review(tmp_path, """def test_check(self):
    with self.subTest(value=1):
        raise ValueError("bad value")
""")
    assert result["verdict"] != "pass"
    assert result["tests_failed"] == 1


def test_subtest_import_error_is_a_loading_error(tmp_path):
    result = _review(tmp_path, """def test_check(self):
    with self.subTest(value=1):
        import a_module_that_is_not_installed
""")
    assert result["verdict"] == "unknown"
    assert result["tests_failed"] == 0


def test_unexpected_success_fails(tmp_path):
    result = _review(tmp_path, """@unittest.expectedFailure
def test_check(self):
    self.assertEqual(1, 1)
""")
    assert result["verdict"] != "pass"
    assert result["tests_failed"] == 1


def test_normal_success_passes(tmp_path):
    result = _review(tmp_path, """def test_check(self):
    self.assertEqual(1, 1)
""")
    assert result["verdict"] == "pass"
    assert result["tests_failed"] == 0


def test_an_expected_failure_is_no_pass(tmp_path):
    """#1433: the test did fail; that it was marked beforehand says nothing for the change."""
    result = _review(tmp_path, """@unittest.expectedFailure
def test_check(self):
    self.assertEqual(1, 2)
""")
    assert result["verdict"] != "pass"
    assert result["tests_failed"] == 1


def test_module_fixtures_run(tmp_path):
    """#1433: unittest looks them up in sys.modules."""
    tree, evidence = tmp_path / "tree", tmp_path / "evidence"
    (tree / "checks").mkdir(parents=True)
    (tree / "manifest.json").write_text(json.dumps({"cases": [{"file": "test_fix.py", "task_quote": "x to 2"}]}),
                                        encoding="utf-8")
    source = ("import unittest\nready = []\ndef setUpModule():\n    ready.append(1)\n"
              "def tearDownModule():\n    print('torn down')\n"
              "class Check(unittest.TestCase):\n    def test_ready(self):\n        self.assertEqual(ready, [1])\n")
    (tree / "checks" / "test_fix.py").write_text(source, encoding="utf-8")
    result = review_tests.execute(tree, evidence, "x to 2")
    assert (result["tests_run"], result["tests_failed"], result["unknown_reasons"]) == (1, 0, [])
    assert "torn down" in (evidence / "test_fix.py.txt").read_text(encoding="utf-8")


def test_the_confirming_reviewer_is_told_what_an_expected_failure_prints():
    assert "unittest prints OK for one that failed" in " ".join(review_tests.CONFIRM.split())
