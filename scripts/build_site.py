"""Build the static website into _site/ (what the Pages workflow publishes).

    python scripts/build_site.py [--out _site]

Copies site/ and the images in docs/assets/, and makes the sample dashboard (_site/demo/) with the real
`ccx report`, run on a throwaway hub filled by a few tasks against the stand-in CLIs in tests/fakes — no tokens,
no personal data.

It is built beside `--out` and put there when it is whole. A folder that holds anything this script did not write as it is
now is left alone: the build stops before it starts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKES = ROOT / "tests" / "fakes"
MADE = ".built-by-ccx.json"
sys.path.insert(0, str(ROOT))
from ccx import firstchange  # noqa: E402

# (from, to, extra args, fake status, verdict) — a small, varied week of work
SAMPLE = [
    ("claude", "codex", ["--tier", "T1"], "done", 1),
    ("claude", "codex", ["--tier", "T2"], "done", 1),
    ("codex", "claude", ["--tier", "T2"], "done", 1),
    ("claude", "codex", ["--tier", "T2"], "blocked_then_done", 1),
    ("codex", "claude", ["--tier", "T1"], "done", 0),
    ("claude", "codex", ["--tier", "T3"], "done", 1),
    ("claude", "codex", ["--tier", "T2", "--no-fallback"], "quota", None),
    ("codex", "claude", ["--tier", "T2"], "done", 1),
]


def sample_dashboard(out: Path) -> None:
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        for sub in ("hub", "codex", "claude", "work"):
            (t / sub).mkdir()
        env = {**os.environ, "CCX_HUB": str(t / "hub"), "CODEX_HOME": str(t / "codex"),
               "CODEX_SQLITE_HOME": str(t / "codex"), "CLAUDE_CONFIG_DIR": str(t / "claude"), "CCX_CONFIG": str(t / "cfg.toml"),
               "CCX_CODEX_BIN": str(FAKES / "fake_codex.py"), "CCX_CLAUDE_BIN": str(FAKES / "fake_claude.py"),
               "CCX_AB_RATE": "0", "CCX_NO_SELF_CHECK": "1", "PYTHONUTF8": "1"}
        for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CCX_DEPTH"):
            env.pop(k, None)

        def ccx(*args: str, status: str = "done") -> dict:
            r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), *args], cwd=t / "work",
                               env={**env, "FAKE_STATUS": status}, capture_output=True, text=True, encoding="utf-8")
            try:
                return json.loads(r.stdout)
            except json.JSONDecodeError:
                raise SystemExit(f"ccx {' '.join(args)} failed:\n{r.stdout}\n{r.stderr}")

        ccx("init")
        firstchange.agree(t / "work", "made by this script", t / "hub")
        for i, (frm, to, extra, status, verdict) in enumerate(SAMPLE):
            out_run = ccx("run", "--from", frm, "--to", to, "--new", *extra, f"sample task {i + 1}", status=status)
            if not out_run.get("run_id"):
                raise SystemExit(f"sample task {i + 1} did not start:\n{json.dumps(out_run, indent=1)}")
            if verdict is not None:
                ccx("verify", out_run["run_id"], "--ok", str(verdict))
        out.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "report", "--no-lead", "--out", str(out)],
                           cwd=t / "work", env=env, capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0 or not out.exists():
            raise SystemExit(f"ccx report failed:\n{r.stdout}\n{r.stderr}")
    # the numbers come from stand-in CLIs: say so on the page, so nobody reads them as results
    html = out.read_text(encoding="utf-8")
    note = ('<div style="margin:0;padding:10px 16px;background:#fff4d6;color:#4a3b00;font:14px/1.5 system-ui,sans-serif;'
            'border-bottom:1px solid #e6d28a">Sample dashboard built from <b>stand-in CLIs</b> (tests/fakes) by '
            'scripts/build_site.py. It shows the layout; the numbers are not results. '
            '<a href="../" style="color:#0b5c60">Back to ccx</a></div>')
    out.write_text(html.replace("<body>", "<body>" + note, 1) if "<body>" in html else note + html, encoding="utf-8")


def _is_link(path: Path) -> bool:
    """Or a Windows junction, which Python 3.11 does not call one. Not every such mark is a link: OneDrive's folders have one."""
    if path.is_symlink():
        return True
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == 0xA0000003         # stat.IO_REPARSE_TAG_MOUNT_POINT, on Windows only
    except OSError:
        return False


def _sums(folder: Path) -> dict[str, str]:
    """What is in it: each file by its content, a link by being one; folders only when they are empty."""
    out = {}
    for f in folder.rglob("*"):
        name = f.relative_to(folder).as_posix()
        if (link := _is_link(f)) or not f.is_dir():
            out[name] = "link" if link else hashlib.sha256(f.read_bytes()).hexdigest()
        elif not any(f.iterdir()):
            out[name] = "folder"
    return out


def not_ours(out: Path) -> str:
    """What is at `out` that this script did not write, '' when it may be replaced."""
    if _is_link(out) or out.exists() and not out.is_dir():
        return "it is a link or a file"
    if not out.exists() or not any(out.iterdir()):
        return ""
    try:
        wrote = json.loads((out / MADE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        wrote = None
    if not isinstance(wrote, dict):
        return f"it has no {MADE}, the list this script leaves of what it wrote"
    other = sorted(k for k, v in _sums(out).items() if k != MADE and wrote.get(k) != v)
    return f"added or changed since: {', '.join(other[:5])}{' ...' if len(other) > 5 else ''}" if other else ""


def look(out: Path) -> None:
    if why := not_ours(out):
        raise SystemExit(f"{out} is not only what this script built ({why}). Nothing was built or removed: give --out a new or "
                         "an empty folder, or move this one away yourself")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "_site"))
    given = Path(ap.parse_args().out)
    out = given.parent.resolve() / given.name if given.name not in ("", "..") else given.resolve()    # a link stays one
    look(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ccx-site-", dir=out.parent) as d:
        new = Path(d) / "new"
        shutil.copytree(ROOT / "site", new)
        shutil.copytree(ROOT / "docs" / "assets", new / "assets")
        sample_dashboard(new / "demo" / "index.html")
        (new / ".nojekyll").write_text("", encoding="utf-8")       # serve files as they are
        (new / MADE).write_text(json.dumps(_sums(new), indent=1, sort_keys=True), encoding="utf-8", newline="\n")
        look(out)                                                  # again: the build took a while
        old = Path(d + "-old")                                     # not in `d`, which goes away whatever happens
        if out.exists():
            out.rename(old)
        try:
            new.rename(out)
        except OSError as e:
            if old.exists():
                try:
                    old.rename(out)
                except OSError:
                    raise SystemExit(f"could not put the new site at {out} ({e}), nor the old one back: it is at {old}") from e
            raise
        shutil.rmtree(old, ignore_errors=True)
        if old.exists():
            print(f"the new site is in place; what is left of the old one can be removed: {old}", file=sys.stderr)
    print("built", out, "->", sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
