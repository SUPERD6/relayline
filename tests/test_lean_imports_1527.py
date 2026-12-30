"""#1527: the ledger, the ability table and the locks they share do not import the web UI (ccx/ui.py, with
http.server, email and ssl). ability used to import ui for one constant, and every ledger row took ability's lock."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from test_queue_pipeline import QEnv, checked_output

ROOT = Path(__file__).resolve().parents[1]

CODE = """
import sys
from pathlib import Path
import ccx.ledger
from ccx.config import Paths
p = Paths(Path(sys.argv[1]))
ccx.ledger._append_row(p, {"run_id": "r1"})             # takes ledger.lock
assert ccx.ledger.append_once(p, {"run_id": "r2"}) is True
assert 'ccx.ui' not in sys.modules, 'a ledger row loaded the UI'
import ccx.ability, ccx.sessionguard
assert 'ccx.ui' not in sys.modules, 'importing ability loaded the UI'
with ccx.ability._lock(p):
    pass
with ccx.sessionguard._lock(p, name="archive.lock", timeout=1):
    pass
import ccx.runroot
ccx.runroot.project_root(sys.argv[1])
assert 'ccx.ui' not in sys.modules, 'a lock or project_root loaded the UI'
import ccx.now                                          # #1379: with what `ccx now` reads, none of what stops or queues work
assert not {'ccx.stop', 'ccx.nod', 'ccx.modes'} & set(sys.modules), 'the card loaded what only acting needs'
import ccx.console, ccx.desk_events, ccx.notify, ccx.now, ccx.workbench_actions     # the page's reader is in viewreader
assert 'ccx.ui' not in sys.modules, 'reading for a page loaded the page'
print("ok")
"""


class TestQueueImports(QEnv):
    def test_resume_does_not_load_task_inference_for_done_items(self):
        self.q("add", "fix the parser", "--to", "codex", "--minutes", "5", "--check", checked_output(self.env))
        first = self.q("resume")["results"][0]
        self.assertEqual(first["status"], "done")
        self.assertEqual(self.rec(first["run"])["mode"], "write")
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from ccx.cli import main
rc = main(["q", "resume"])
assert 'ccx.modes' not in sys.modules, 'resuming a finished queue loaded task inference'
sys.exit(rc)
"""
        r = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(ROOT)], cwd=self.work, env=self.env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["results"], [])


class TestLeanImports(unittest.TestCase):
    def test_queue_waits_to_load_task_inference_until_it_has_a_task(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from ccx import listwake, queuerules
assert 'ccx.modes' not in sys.modules
mode = queuerules.mode_of
assert mode({'mode': 'read', 'brief': 'fix a bug'})['mode'] == 'read'
assert mode({'mode_from': 'fix a bug', 'brief': 'read only'})['mode'] == 'write'
assert mode({'brief': 'read only'})['mode'] == 'read'
"""
        with tempfile.TemporaryDirectory() as hub:
            env = dict(os.environ, CCX_HUB=hub)
            r = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(ROOT)], cwd=hub, env=env,
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_ledger_and_ability_never_load_the_ui(self):
        with tempfile.TemporaryDirectory() as hub:
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "CCX_CONFIG")}
            env["CCX_HUB"] = hub
            r = subprocess.run([sys.executable, "-c", CODE, hub], cwd=ROOT, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr[-800:])

    def test_moved_names_stay_where_callers_look(self):
        from ccx import ability, oslock, runroot, stopreasons, ui
        self.assertIs(ui.NOT_WRONG, stopreasons.NOT_WRONG)
        self.assertIs(ability.NOT_WRONG, stopreasons.NOT_WRONG)
        self.assertIs(ability._lock, oslock.wait_lock)
        self.assertIs(ui.project_root, runroot.project_root)

    def test_the_lock_still_waits_then_says_busy(self):
        from ccx import oslock
        from ccx.config import Paths
        with tempfile.TemporaryDirectory() as hub:
            p = Paths(Path(hub))
            code = ("import sys, time\nfrom pathlib import Path\nfrom ccx import oslock\nfrom ccx.config import Paths\n"
                    "with oslock.wait_lock(Paths(Path(sys.argv[1])), name='ledger.lock'):\n"
                    "    print('held', flush=True)\n    time.sleep(30)\n")
            holder = subprocess.Popen([sys.executable, "-c", code, hub], cwd=ROOT, stdout=subprocess.PIPE, text=True,
                                      encoding="utf-8", errors="replace")
            try:
                got = []
                reader = threading.Thread(target=lambda: got.append(holder.stdout.readline()), daemon=True)
                reader.start()
                reader.join(60)                       # a holder that never says "held" fails here, not at CI's timeout
                self.assertEqual(got[:1] and got[0].strip(), "held", "the lock holder did not start")
                with self.assertRaisesRegex(TimeoutError, "ability table is busy"):
                    with oslock.wait_lock(p, name="ledger.lock", timeout=0.2):
                        pass
                self.assertTrue((p.state / "ledger.lock").exists())
            finally:
                holder.kill()
                holder.wait(30)
                holder.stdout.close()


    def test_a_session_lock_that_cannot_be_opened_is_not_a_held_session(self):
        # a real failure, no fake open: the lock path is a folder. Resume's archive lock (oslock.wait_lock) is taken
        # as before, and the session lock (oslock.take) says "not held", never SessionHeld.
        from ccx import archive, sessionguard
        from ccx.config import Paths
        with tempfile.TemporaryDirectory() as hub:
            p = Paths(Path(hub))
            (p.state / sessionguard._session_name("s1")).mkdir(parents=True)
            record, held = {"session_id": "s1", "agent": "codex"}, []

            def publish():                            # resume's order: inside start's archive lock, then the session
                held.append(sessionguard._held.paths)
                held.append(sessionguard.hold_session(p, "s1", "test"))
            archive.start_resumed(p, record, publish)
            self.assertTrue((p.state / "archive.lock").is_file(), "start took no archive lock")
            self.assertNotIn("archive_restore_lock_timeout", record)
            self.assertIn(p.state.resolve(), held[0])  # publish ran holding the archive lock
            release = held[1]
            self.assertTrue(release.not_held, "an unopenable session lock must be said, not taken for held")
            release()
            self.assertEqual(sessionguard._sessions, {})


if __name__ == "__main__":
    unittest.main()
