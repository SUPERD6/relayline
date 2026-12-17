"""#917 PR F: every command and every TOML block of docs/pipeline.md (and the Chinese page) runs as written, with the
fake CLIs; the `-h` texts of `ccx way`, `ccx stop` and `ccx resume` say what the commands do with a pipeline id.

The page's placeholders are filled in from what ran before (`w-<id>`, `<run id>`, `<your test command>`); the only
lines added are the test's own: where to run (`--cwd`, `--from`), and a stage note that makes the fake wait so that
`ccx stop` has something to stop."""
import json
import re
import shlex
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_pipeline_resume_917 import StopResume  # noqa: E402

DOCS = Path(__file__).resolve().parent.parent / "docs"
PY_OK = f'"{sys.executable}" -c 0'


def fences(page: str) -> list[tuple[str, str]]:
    """Every fenced block of the page: (its language word, its text)."""
    text = (DOCS / page).read_text(encoding="utf-8")
    return re.findall(r"^```([^\n`]*)\n(.*?)^```", text, re.S | re.M)


def blocks(page: str, lang: str) -> list[str]:
    return [body for word, body in fences(page) if word.strip() == lang]


def commands(page: str) -> list[str]:
    return [ln.strip() for b in blocks(page, "sh") for ln in b.splitlines() if ln.strip()]


class TheGuideRuns(StopResume):
    def setUp(self):
        super().setUp()
        self.user = self.hub / "ccx" / "tiers.toml"      # where the page says presets go
        self.user.parent.mkdir(parents=True, exist_ok=True)
        self.presets = "\n".join(blocks("pipeline.md", "toml"))
        self.user.write_text(self.presets, encoding="utf-8")

    def run_doc(self, line: str, code=0, **fill) -> dict:
        """One command of the page, its placeholders filled in, run in the work folder; its JSON answer."""
        n = re.search(r'change x to (\d+)', line)
        if n:                               # the fake builder writes what the sentence asks for
            self.env["FAKE_WRITE_CODEX"] = f"{self.work / 'a.py'}=x = {n.group(1)}\n"
        for k, v in fill.items():
            line = line.replace(k, v)
        line = line.replace('"<your test command>"', shlex.quote(PY_OK))
        args = shlex.split(line)
        self.assertEqual(args[0], "ccx", line)
        r = self.ccx(*args[1:], env=self.env)
        self.assertEqual(r.returncode, code, f"{line}\n{r.stdout}\n{r.stderr}")
        self.assertNotIn("Traceback", r.stderr)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {"text": r.stdout}

    def test_no_command_hides_in_another_kind_of_block(self):
        for page in ("pipeline.md", "pipeline.zh.md"):
            for word, body in fences(page):
                self.assertIn(word.strip(), ("sh", "toml"), f"{page}: a ```{word} block is not run by this test")
            self.assertNotRegex((DOCS / page).read_text(encoding="utf-8"), r"(?m)^(?: {4}|\t)ccx ",
                                f"{page}: an indented command is not run by this test")

    def test_both_pages_show_the_same_commands_and_presets(self):
        self.assertEqual(commands("pipeline.md"), commands("pipeline.zh.md"))
        self.assertEqual(blocks("pipeline.md", "toml"), blocks("pipeline.zh.md", "toml"))
        for b in blocks("pipeline.md", "toml"):
            tomllib.loads(b)

    def test_every_command_of_the_page_runs(self):
        cmds = commands("pipeline.md")
        seen = set()

        def doc(start: str) -> str:
            line = start if start in cmds else next(c for c in cmds if c.startswith(start))
            seen.add(line)
            return line

        # look first: both lineups, nothing run
        for name in ("mine", "gpt-gemini"):
            out = self.run_doc(doc(f"ccx way --preset {name} --dry-run"))
            self.assertTrue(out["can_start"], out)
            self.assertEqual([s["from"] for s in out["stages"]], ["preset"] * 4)
            self.assertEqual(self.runs(), [])
        out = self.run_doc(doc("ccx way --preset gpt-gemini --dry-run"))
        self.assertEqual([s["who"].split(":")[0] for s in out["stages"]], ["codex", "codex", "gemini", "gemini"])
        self.assertIn("Gemini is experimental: never run on a real machine", out["notes"])     # as the page says

        # a cap, as the page says, then run both lineups for real (with the fake CLIs)
        self.run_doc(doc("ccx config set run.max_usd"))
        self.assertIn("max_usd", (self.hub / "ccx" / "settings.toml").read_text(encoding="utf-8"))
        out = self.run_doc(doc('ccx way --preset mine --yes --check "<your test command>" "change x to 2"'))
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual([s["stage"] for s in out["stages"]], ["plan", "build", "review", "docs"])
        subprocess.run(["git", "checkout", "-q", "--", "a.py"], cwd=self.work, check=True)
        # the cap of this one pipeline, as the page's example gives it: kept with where it came from (#1262)
        out = self.run_doc(doc('ccx way --preset mine --yes --max-usd 2 "change x to 2"'))
        self.assertEqual(out["state"], "done", out.get("why"))
        record = json.loads((self.hub / "ccx" / "ways" / out["pipeline"] / "pipeline.json").read_text(encoding="utf-8"))
        self.assertEqual((record["progress"]["max_usd"], record["progress"]["max_usd_from"]),
                         (2.0, "--max-usd on ccx way"))
        subprocess.run(["git", "checkout", "-q", "--", "a.py"], cwd=self.work, check=True)
        self.env["FAKE_READONLY_NOWRITE"] = "1"         # here Codex plans too: its read-only plan writes nothing
        out = self.run_doc(doc("ccx way --preset gpt-gemini --yes"))
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual([s["who"].split(":")[0] for s in out["stages"]], ["codex", "codex", "gemini", "gemini"])

        # one cap low enough to stop it, and going on with a higher one
        self.run_doc("ccx config set run.max_usd 0.001")
        out = self.run_doc("ccx way --preset mine --yes \"change x to 3\"", code=1)
        wid = out["pipeline"]
        self.assertEqual(out["state"], "stopped", out)
        self.assertIn("max_usd", out["why"])
        out = self.run_doc(doc("ccx resume w-<id> --max-usd"), **{"w-<id>": wid})
        self.assertEqual(out["state"], "done", out.get("why"))
        self.run_doc("ccx config set run.max_usd 0")

        # stop while a stage runs, go on, and go on with --yes after a change by hand
        self.user.write_text(self.presets.replace('{ kind = "build",  use = "codex:gpt-6.1-sol:medium" }',
                                                  '{ kind = "build",  use = "codex:gpt-6.1-sol:medium", '
                                                  'note = "HANGONCE[g1]" }'), encoding="utf-8")
        before = {p.name for p in (self.hub / "ccx" / "ways").iterdir()}
        self.env["FAKE_WRITE_CODEX"] = f"{self.work / 'a.py'}=x = 4\n"
        proc = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "way", "--preset", "mine", "--yes",
                                 "change x to 4"], cwd=self.work, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.procs.append(proc)
        self.hanging("g1")
        wid = next(p.name for p in (self.hub / "ccx" / "ways").iterdir() if p.name not in before)
        res = self.run_doc(doc("ccx stop w-<id>"), **{"w-<id>": wid})
        self.assertEqual((res["stopped"], res["stage"]), (True, "build"), res)
        self.assertEqual(self.ended(proc)["state"], "stopped")
        (self.work / "notes.txt").write_text("by hand", encoding="utf-8")
        ask = self.run_doc(doc("ccx resume w-<id>"), code=1, **{"w-<id>": wid})    # it asks: exit 1, nothing ran
        self.assertTrue(ask.get("needs_yes"), ask)
        out = self.run_doc(doc("ccx resume w-<id> --yes"), **{"w-<id>": wid})
        self.assertEqual(out["state"], "done", out.get("why"))

        # put it back, in the receipt's order: look, then apply
        first = out["undo"][0]
        rid = re.search(r"ccx undo (\S+)", first).group(1)
        look = self.run_doc(doc("ccx undo <run id>"), **{"<run id>": rid})
        self.assertNotIn("error", look)
        self.run_doc(doc("ccx undo <run id> --apply"), **{"<run id>": rid})

        self.assertEqual(seen, set(cmds), "a command of the page was not run")


class HelpSaysWhatItDoes(StopResume):
    def help(self, *cmd) -> str:
        r = self.ccx(*cmd, "-h", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return " ".join(r.stdout.split())

    def test_stop_resume_and_way(self):
        stop, resume, way = self.help("stop"), self.help("resume"), self.help("way")
        self.assertIn("pipeline id (w-...", stop)
        self.assertIn("starts no further stage", stop)
        for words in ("pipeline id (w-...", "stages that passed not run again", "only --yes and --max-usd",
                      "HEAD or the branch", "kind env", "the cap it was started with"):
            self.assertIn(words, resume)
        for words in ("experimental, effect Unknown", "[run] max_usd", "--max-usd USD", "ccx stop w-<id>",
                      "ccx resume w-<id>"):
            self.assertIn(words, way)


if __name__ == "__main__":
    unittest.main()
