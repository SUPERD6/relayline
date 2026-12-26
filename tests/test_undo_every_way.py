"""One piece of work accepted by each way into the project there is: its files are really there, and each can be undone whole while
the others, which changed other lines of the same file before and after it, stay. Fake AIs, real git, the real command line."""
import json
import subprocess

from ccx import projects, queue
from test_api_starts import LINE, ME
from test_api_writes import Writes, writes
from test_mcp_jobs import JobsEnv

LINES = [f"line {i}" for i in range(60)]


class TestEveryWay(Writes, JobsEnv):
    def setUp(self):
        super().setUp()
        self.work = self.repo                              # the folder that the MCP server knows
        projects.save(self.p, {**projects.load(self.p), "projects": []})
        self.pid = self.known(self.work)
        (self.work / "all.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
        (self.work / ".gitignore").write_text(".ccx/\n", encoding="utf-8")
        self.commit()
        subprocess.run(["git", "checkout", "-q", "-b", "work"], cwd=self.work, check=True, capture_output=True)
        self.ways = {}                                     # {way: (its lines, how to undo it)}

    def keep(self):
        """The person commits what is there; ccx did that itself for what it put into a branch or took out of it."""
        if subprocess.run(["git", "status", "--porcelain"], cwd=self.work, capture_output=True, check=True).stdout:
            self.commit()

    def text(self):
        return (self.work / "all.txt").read_text(encoding="utf-8").splitlines()

    def edits(self, way, n, part=""):
        """What the AI is to write: two lines of the file they share, and a file of its own."""
        rows, at = self.text(), 6 * n + 2 + bool(part)
        rows[at] = way + part
        return "all.txt=" + "\n".join(rows) + f"\n;{way}{part}.txt=made", at

    def cli(self, *args, code=0):
        r = self.ccx(*args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def line(self, *args, what):
        self.env["FAKE_WRITE"] = what
        return self.cli(*args)

    def by_line(self, run):
        self.assertTrue(self.cli("undo", run, "--apply")["applied"])

    def by_page(self, jid, caller=ME):
        row = self.ask("job", caller, id=jid)["job"]
        ask = self.ask("undo", caller, job=jid, seen=row["rev"], request_id="undo " + jid)["done"]
        self.assertTrue(self.ask("confirm", caller, token=ask["confirm"]["token"])["done"]["job"]["undone"])

    def accept(self, row, caller=ME):
        got = self.ask("accept", caller, job=row["id"], seen=row["rev"], ok=True, request_id="yes " + row["id"])["done"]["job"]
        self.assertEqual((got["taken"], got["in_folder"]), ("yes", "yes"))

    # ---- the ways in; each answers how it is undone ----

    def terminal(self, what):
        run = self.line("run", "--to", "codex", "--mode", "write", "--review", "off", "do it", what=what)["run_id"]
        self.cli("verify", run, "--ok", "1")
        return lambda: self.by_line(run)

    def own_copy(self, what):
        run = self.line("run", "--to", "claude", "--mode", "write", "--worktree", "--review", "off", "do it", what=what)["run_id"]
        self.assertNotEqual(self.text(), what[8:].split("\n;")[0].splitlines())
        self.assertEqual(self.cli("q", "accept", run)["accepted"][0]["run"], run)
        return lambda: self.by_line(run)

    def queued(self, what):
        for title in ("a piece", "beside it"):             # of two that write at once each gets a copy
            self.assertEqual(self.ccx("q", "add", "--to", "codex", "--mode", "write", title).returncode, 0)
        self.env["FAKE_WRITE"] = what
        said = self.ccx("q", "run", "--max", "2")
        piece = next((k for k, x in queue.load(self.work)["items"].items() if x["title"] == "a piece" and x.get("worktree")), None)
        self.assertTrue(piece, said.stdout + said.stderr)
        run = self.cli("q", "accept", piece)["accepted"][0]["run"]
        return lambda: self.by_line(run)

    def other_ai(self, what):
        """Another AI asked for it, through MCP."""
        self.assertEqual(self.ccx("autonomy", "set", "L2", "--project", self.work.name).returncode, 0)          # the person's word for it
        c = self.client("write", FAKE_WRITE=what)
        begun = c.call("run", task="add a line to all.txt and a file beside it, as the plan of this project says, and tell what you did", to="codex")
        self.assertIn("id", begun, begun)
        out = self.done(c, begun["id"])
        self.assertEqual(out["state"], "done", out)
        self.cli("verify", out["id"], "--ok", "1")
        return lambda: self.by_line(out["id"])

    def page(self, what, caller=ME):
        row = self.made(what, caller=caller)
        self.accept(row, caller)
        return lambda: self.by_page(row["id"], caller)

    def one_interface(self, what):
        return self.page(what, LINE)

    def page_copy(self, what):
        with writes(FAKE_STATUS="hang", FAKE_HANG_S="60"):
            first = self.begin()
        with writes(what):
            row = self.ended(self.begin("beside it"))
        self.ask("stop", job=first, request_id="free")
        self.ended(first)
        self.assertEqual(row["in_folder"], "no")
        self.accept(row)
        return lambda: self.by_page(row["id"])

    def test_each_is_in_the_project_and_goes_whole(self):
        begun = self.text()
        ways = ("terminal", "own_copy", "queued", "other_ai", "page", "one_interface", "page_copy")
        for n, way in enumerate(ways):
            what, at = self.edits(way, n)
            undo = getattr(self, way)(what)
            self.assertEqual((self.text()[at], (self.work / f"{way}.txt").read_text()), (way, "made"), way)          # really there
            self.ways[way] = (at, undo)
            self.keep()                                    # so that the next one finds nothing that is not committed
        for n in (3, 1, 5, 0, 6, 2, 4):
            way = ways[n]
            at, undo = self.ways.pop(way)
            want = self.text()
            want[at] = begun[at]
            undo()
            self.assertEqual((self.text(), (self.work / f"{way}.txt").exists()), (want, False), way)
            self.assertTrue(all((self.work / f"{x}.txt").exists() for x in self.ways), way)
            self.keep()
        self.assertEqual(self.text(), begun)
