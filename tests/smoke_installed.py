"""Smoke test for an INSTALLED ccx (wheel / pipx), run by CI outside the source tree:

    python tests/smoke_installed.py <path-to-installed-ccx-executable>

Uses the fake CLIs in tests/fakes and temporary homes; never calls real CLIs."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

FAKES = Path(__file__).resolve().parent / "fakes"


def panels(cwd, env):
    from ccx.console.panels import quota
    assert Path(quota.__file__).is_relative_to(sys.prefix), quota.__file__
    for mode in (["--overview"], ["--workbench"]):
        overview = mode == ["--overview"]
        # Run the installed interpreter directly so stopping it also stops the server on Windows.
        with subprocess.Popen([sys.executable, "-I", "-m", "ccx", "ui", "--no-open", *mode],
                              cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as proc:
            try:
                url = urlsplit(proc.stdout.readline().strip().removeprefix("ccx ui: "))
                assert url.hostname == "127.0.0.1" and url.port and url.fragment.startswith("k=")
                token = {"X-CCX-Token": url.fragment[2:]}

                def get(path, headers):
                    conn = http.client.HTTPConnection(url.hostname, url.port, timeout=15)
                    try:
                        conn.request("GET", path, headers=headers)
                        resp = conn.getresponse()
                        return resp.status, resp.headers.get_content_type(), resp.read()
                    finally:
                        conn.close()

                api = "/api/panel/quota"
                for name in ("shell", "quota"):
                    status, mime, body = get(f"/panels/{name}.js", {})
                    assert status == (200 if overview else 404)
                    if overview:
                        assert mime == "text/javascript" and body
                assert get(api, {})[0] == get(api, {"X-CCX-Token": "wrong"})[0] == 403
                assert get(api, {**token, "Host": "wrong.invalid"})[0] == 403
                status, _, body = get(api, token)
                assert status == (200 if overview else 404)
                if overview:
                    assert json.loads(body)["panel"] == "quota"
            finally:
                proc.terminate()
                proc.wait(timeout=15)


def main(ccx: str) -> int:
    from ccx import firstchange
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        for sub in ("hub", "codex", "claude", "work"):
            (t / sub).mkdir()
        env = {**os.environ, "CCX_HUB": str(t / "hub"), "CODEX_HOME": str(t / "codex"),
               "CODEX_SQLITE_HOME": str(t / "codex"), "CLAUDE_CONFIG_DIR": str(t / "claude"), "CCX_CODEX_BIN": str(FAKES / "fake_codex.py"),
               "CCX_CLAUDE_BIN": str(FAKES / "fake_claude.py"), "CCX_AB_RATE": "0", "PYTHONUTF8": "1",
               # as tests/conftest.py: nothing goes on in the background when this folder is removed, no real service is asked
               "CCX_NO_SELF_CHECK": "1", "CCX_NO_NET_LOOK": "1"}
        for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CCX_DEPTH"):
            env.pop(k, None)

        def run(*args: str) -> str:
            r = subprocess.run([ccx, *args], cwd=t / "work", env=env, capture_output=True, text=True,
                               encoding="utf-8")
            if r.returncode != 0:
                raise SystemExit(f"ccx {' '.join(args)} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
            return r.stdout

        print(run("--version").strip())
        run("init")
        panels(t / "work", env)
        snapshot = t / "work" / "offline.html"
        run("ui", "--export", str(snapshot))
        page = snapshot.read_text(encoding="utf-8")
        assert "ccx-snapshot" in page and "/panels/" not in page and "/api/panel/" not in page
        firstchange.agree(t / "work", "made by this script", t / "hub")        # nobody sits here who could be asked
        out = json.loads(run("run", "--from", "claude", "--to", "codex", "--tier", "T2", "implement thing"))
        assert out["status"] == "done", out
        assert not list((t / "hub").rglob("cli-check*")), "the self-check ran"      # it would still write there afterwards
        route = json.loads(run("route", "--to", "codex", "--b", "3"))
        assert route["source"] == "task-routing", route           # the skill script shipped as package data
        skills = json.loads(run("skills", "install"))["skills"]
        assert {s["skill"] for s in skills} >= {"agent-delegate", "task-routing"}, skills
        print("installed ccx: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
