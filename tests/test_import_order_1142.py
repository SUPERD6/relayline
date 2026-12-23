"""#1142: every adapter module can be the first thing imported in a fresh process. The adapters and ccx.runners
imported each other once, so this only worked when runners came first."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = sorted(f.stem for f in (ROOT / "ccx" / "agents").glob("*.py") if f.stem != "__init__")

REPAIR = ("import ccx.ledger_repair, ccx.config; r = ccx.ledger_repair.repair(ccx.config.paths()); "
          "assert isinstance(r, dict), r")


def fresh(code: str, hub: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "CCX_CONFIG")}
    env["CCX_HUB"] = hub
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


class TestImportOrder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = tmp.name

    def check(self, code: str):
        r = fresh(code, self.hub)
        self.assertEqual(r.returncode, 0, f"{code}\n{r.stderr[-600:]}")

    def test_each_adapter_imports_first(self):
        self.assertIn("codex", ADAPTERS)
        for name in ADAPTERS:
            with self.subTest(adapter=name):
                self.check(f"import ccx.agents.{name}")

    def test_runners_first_still_works_for_every_adapter(self):
        # one process: runners, then every adapter, so this stays one subprocess however many adapters there are
        self.check("import ccx.runners\n" + "\n".join(f"import ccx.agents.{n}" for n in ADAPTERS))

    def test_ledger_repair_in_a_fresh_process(self):
        # repair() imports ccx.agents.codex inside the function; that must work with nothing imported before it
        self.check(REPAIR)

    def test_the_queue_loads_under_the_name_of_the_standard_one(self):
        # a worker started by filename (archive_worker.py) has ccx/ first on its path: `import queue` there is this file
        self.check("import sys\nsys.path.insert(0, 'ccx')\nimport queue\nassert hasattr(queue, 'MAX_DEPTH')")


if __name__ == "__main__":
    unittest.main()
