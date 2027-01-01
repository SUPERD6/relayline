"""U6 `ccx demo` and U7 the switch-lead panel of `ccx ui`. The demo hub doubles as a headless smoke fixture: built
from ccx's own fake data in a temporary folder, served by the real server, every data endpoint read back. No agent
CLI is ever started (the one command run is `ccx handoff`, which only writes into the demo project)."""
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from contextlib import redirect_stderr
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import demo, pagebuttons, quotaview, ui  # noqa: E402
from ccx.config import Paths  # noqa: E402
from fakes.ccx_wait import joined_children  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HAS_GIT = shutil.which("git") is not None


def get(srv, path):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{srv.port}", "X-CCX-Token": srv.token})
    r = c.getresponse()
    body = r.read().decode("utf-8")
    return r.status, dict(r.getheaders()), body


def post(srv, path, body):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=120)
    c.request("POST", path, body=json.dumps(body).encode("utf-8"),
              headers={"Host": f"127.0.0.1:{srv.port}", "X-CCX-Token": srv.token, "Content-Type": "application/json",
                       "Origin": f"http://127.0.0.1:{srv.port}"})
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"{}")


HOMES = ("CCX_HUB", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "DSH_HOME")


def listing(env):
    return {k: sorted(str(f) for f in Path(env[k]).rglob("*")) for k in HOMES}


@pytest.fixture
def built(monkeypatch):
    """The demo in a new folder of the temporary folder (as `ccx demo` makes it: a short path, as Claude Code's own
    session folders need), built while this process still points at the test's own hub and tool homes (build()
    scopes its environment itself), then pointed at the demo. The own homes are kept to check nothing was written."""
    # whether this machine has these CLIs is no input: none here. The demo still offers its leads (Claude Code, Codex),
    # not dsh (#1199, #1227 review)
    monkeypatch.setattr(quotaview, "_lead_ready", lambda agent: False)
    own = {k: os.environ[k] for k in HOMES}
    before, env_before = listing(own), dict(os.environ)
    base = demo.new_base()
    try:
        p = demo.build(base)
        assert dict(os.environ) == env_before and listing(own) == before
        # server tears down before built: stop serving, then join the UI's
        # daemon readers/watchers and any commands before restoring their
        # environment or deleting their cwd. build() itself uses synchronous git.
        with mock.patch.dict(os.environ, demo.env(base)), joined_children(threads=True):
            yield base, p, own
    finally:
        errors = io.StringIO()
        with redirect_stderr(errors):
            removed = demo.remove(base)
        assert removed, errors.getvalue()
        assert not base.exists()


@pytest.fixture
def server(built):
    base, p, _ = built
    srv = ui.UI(p, idle_s=60)
    t = threading.Thread(target=srv.serve, daemon=True)
    t.start()
    yield srv, base, p
    srv.stop()
    t.join(5)


def walk(pieces):
    for pc in pieces:
        yield pc
        yield from walk(pc.get("children") or [])


def project(data, name):
    return next(pr for pr in data["projects"] if pr["name"] == name)


def test_demo_hub_is_marked_and_stays_in_its_folder(built):
    base, p, own = built
    assert demo.is_demo(p) and p.hub == base / "hub"
    assert list(Path(own["CCX_HUB"]).iterdir()) == []            # the hub the process had before: untouched
    assert sorted(x.name for x in base.iterdir()) == sorted(demo.DEMO_DIRS)
    assert "DEMO" in (p.hub / "README-DEMO.txt").read_text(encoding="utf-8")


def test_every_endpoint_returns_the_demo(server):
    srv, base, p = server
    stop = time.time() + 30
    while True:                                   # the month is read in the background: on a later poll
        code, headers, body = get(srv, "/api/data")
        d = json.loads(body)
        if d["month"] or time.time() > stop:
            break
        time.sleep(0.2)
    assert code == 200 and headers["X-Content-Type-Options"] == "nosniff"
    assert d["demo"] is True
    assert {pr["name"] for pr in d["projects"]} == {demo.SHOP, demo.DOCS}
    assert [o["name"] for o in d["others"]] == [demo.QUIET]
    assert len(d["running"]) == 1 and d["running"][0]["btn"]                 # the running strip, with its stop
    assert d["leads"] and d["leads"][0]["agent"] == "claude"                  # the fake lead conversation
    assert d["month"]["sub_usd"] > 0 and d["month"]["saving"] is not None     # a month of costs, and the estimate
    shop = project(d, demo.SHOP)
    whats = {pc["run_id"]: (pc["status"], (pc.get("act") or {}).get("what")) for t in shop["tasks"]
             for pc in walk(t["pieces"])}
    assert whats == {"demo-r-ok": ("done", None), "demo-r-review": ("decide", "a_review_failed"),
                     "demo-r-running": ("run", None), "demo-r-env": ("decide", "a_env")}
    docs = project(d, demo.DOCS)
    q = next(t for t in docs["tasks"] if t["kind"] == "queue")
    assert [pc["status"] for pc in q["pieces"]] == ["done", "review", "queued"]   # one piece not merged yet
    assert "ccx q done q2 --ok 1" in q["pieces"][1]["act"]["buttons"][0]["cmd"]
    conv = next(c for c in d["conversations"] if c["name"] == demo.SHOP)
    assert sorted(x["kind"] for x in conv["todos"]) == ["asks", "stuck"]
    # each page's own data endpoint
    code, _, body = get(srv, f"/api/conv/{conv['id']}")
    threads = json.loads(body)["threads"]
    assert code == 200 and {x["key"] for x in threads} == {"discount-errors", "release-0.4"}
    stuck = next(x for x in threads if x["key"] == "discount-errors")
    assert stuck["stuck"] and any("<OrderForm>" in m["text"] for m in stuck["messages"])   # data, the page escapes
    for rid in whats:
        code, _, body = get(srv, f"/api/run/{rid}")
        assert code == 200 and json.loads(body)["run_id"] == rid
    code, _, body = get(srv, "/api/judge/demo-r-review")
    j = json.loads(body)
    assert code == 200 and j["says"]["verification"] and j["ran"]["cmd"] == "pytest -q"
    if HAS_GIT:                                                   # the snapshots need git; the card's two columns
        assert {c["path"] for c in j["changed"]} == {"orders.py", "discounts.py", "checkout.py"}
        assert j["mismatch"] == {"said_not_changed": ["tests/test_discounts.py"], "changed_not_said": ["checkout.py"]}
        assert "+def is_expired" in j["diff"]
    for name in ("index.html", "app.js", "app.css", "strings.json"):
        assert get(srv, "/" + name)[0] == 200


def test_receipt_and_token_page_have_every_part(server):
    """P2-2: what the launch shows. One hand-off's receipt (what it cost, the check ccx ran, who reviewed, the change
    from ccx's own snapshots) and the token page (the published table, per-request numbers, a Codex helper session
    under its run; the review runs, ephemeral as ccx records them, are not listed there)."""
    srv, base, p = server
    code, _, body = get(srv, "/api/run/demo-r-ok")
    r = json.loads(body)
    assert code == 200 and r["check"]["passed"] and (r["review"]["verdict"], r["review"]["by"]) == ("pass", "claude:haiku:low")
    assert r["agent"] == "codex" and r["ok"] and r["tokens"]
    d = json.loads(get(srv, "/api/data")[2])
    pc = next(pc for pr in d["projects"] for t in pr["tasks"] for pc in walk(t["pieces"]) if pc["run_id"] == "demo-r-ok")
    assert pc["usd"] == 0.0051                                  # the receipt: the run ($0.0040) and its review ($0.0011)
    j = json.loads(get(srv, "/api/judge/demo-r-ok")[2])
    assert j["ran"]["cmd"] == "pytest -q" and j["ran"]["passed"]
    if HAS_GIT:                                   # the receipt's change comes from snapshots, not from what it said
        assert {c["path"] for c in j["changed"]} == {"health.py", "tests/test_health.py"} and not j["mismatch"]
    code, _, body = get(srv, "/api/tokens?period=7d")
    tok = json.loads(body)
    assert code == 200 and tok["measured"]["source"] == "docs/measured.md"
    runs = {r["run_id"]: (t, r) for t in tok["tasks"] for r in t["runs"]}
    assert runs["demo-r-ok"][1]["requests"] == 5
    assert not any(r.startswith("demo-rv-") for r in runs)                   # ephemeral, as real reviews are
    rv = json.loads((p.runs / "demo-rv-r-ok" / "run.json").read_text(encoding="utf-8"))
    assert rv["ephemeral"] and rv["caller"] == "ccx-review" and rv["label"] == "review:demo-r-ok"   # review.py's shape
    kids = runs["demo-q2"][1]["children"]
    assert len(kids) == 1 and kids[0]["vendor"] == "codex" and kids[0]["tokens"]["total"] > 0


def test_token_page_keeps_the_receipts_on_a_months_first_day(monkeypatch):
    """Built in the first hour of a month, the month's 36 ledger-only runs are the newest: they are one task on the
    token page (one label), so the hand-made runs stay on its list of 40 (a demo built on a 1st once lost demo-r-ok)."""
    monkeypatch.setattr(quotaview, "_lead_ready", lambda agent: agent != "dsh")
    t = time.localtime()
    now = time.mktime((t.tm_year, t.tm_mon, 1, 0, 30, 0, 0, 0, -1))
    base = demo.new_base()
    try:
        p = demo.build(base, now=now)
        with mock.patch.dict(os.environ, demo.env(base)), mock.patch("time.time", return_value=now):
            tok = ui.UI(p, idle_s=60).token_flow("7d")
        runs = {r["run_id"] for t in tok["tasks"] for r in t["runs"]}
        assert {"demo-r-ok", "demo-q2", "demo-m35"} <= runs
    finally:
        assert demo.remove(base)


def _browser() -> str | None:
    """A Chrome, Chromium or Edge to render the page headless; None skips. CCX_TEST_BROWSER names one."""
    for name in (os.environ.get("CCX_TEST_BROWSER"), "google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "chrome", "msedge"):
        if name and shutil.which(name):
            return shutil.which(name)
    for f in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if Path(f).is_file():
            return f
    return None


def _placeholder() -> str:
    """What <main> holds before the page's script has drawn anything, as index.html ships it (`…`)."""
    import re
    html = (REPO / "ccx" / "ui_static" / "index.html").read_text(encoding="utf-8")
    return re.search(r'<main id="main">(.*?)</main>', html, re.S).group(1).strip()


def render(srv, route, tmp_path, ready=(), deadline=120.0, browser=None):
    """The page as a headless browser leaves it after its scripts ran (--dump-dom), in English, as text.

    #500: one --dump-dom can come back before the script has drawn (only the `…` placeholder), so the page counts
    as rendered only on an explicit signal: <main> no longer holds index.html's placeholder and every string in
    `ready` shows. Until then it is dumped again, up to `deadline` seconds in all (each browser run still gets at
    least 10 s, so a slow start is not cut short); a page still not rendered by then fails as a render timeout,
    saying what was still missing. The retry is the fix; doubling --virtual-time-budget (virtual, not wall-clock
    time) on each try is only a cheap hedge."""
    import html
    import re
    # Linux runners (Ubuntu 24.04) refuse Chrome's own sandbox to an unprivileged user (the page is ours, on
    # 127.0.0.1) and have no keyring; macOS would ask the keychain for a new profile
    extra = (["--no-sandbox", "--password-store=basic"] if sys.platform.startswith("linux") else
             ["--use-mock-keychain"] if sys.platform == "darwin" else [])
    named = bool(os.environ.get("CCX_TEST_BROWSER"))      # a browser named for the test must work: no skip
    argv0 = list(browser) if browser else [_browser()]
    def bare(h):                                            # tags out, entities decoded, spaces folded
        return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))).strip()
    placeholder, start, budget, attempt = bare(_placeholder()), time.monotonic(), 10000, 0
    while True:
        attempt += 1
        left = deadline - (time.monotonic() - start)
        prof = tmp_path / f"profile-{abs(hash(route))}-{attempt}"   # a fresh profile: no lock left by the last try
        try:
            r = subprocess.run([*argv0, "--headless=new", "--disable-gpu", "--no-first-run",
                                "--no-default-browser-check", *extra, f"--user-data-dir={prof}", "--lang=en-US",
                                f"--virtual-time-budget={budget}", "--dump-dom",
                                f"http://127.0.0.1:{srv.port}/#k={srv.token}&{route}"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=max(10.0, min(90.0, left)))
        except subprocess.TimeoutExpired:
            if attempt > 1:                                 # it did start before: the page is what is slow
                pytest.fail(f"render timeout: {route} not rendered within {deadline:.0f} s "
                            f"({attempt} attempts; the last browser run was cut off)")
            if named:
                raise
            pytest.skip(f"headless browser did not finish in {max(10.0, min(90.0, left)):.0f} s")
        if r.returncode != 0 and "<main" not in r.stdout:  # the browser itself did not start: not the page's fault
            if named:
                pytest.fail(f"CCX_TEST_BROWSER did not start: {r.stderr[-300:]}")
            pytest.skip(f"headless browser did not start: {r.stderr[-300:]}")
        main = r.stdout[r.stdout.find("<main"):] if "<main" in r.stdout else ""
        inner = bare(re.sub(r"^<main[^>]*>|</main>.*$", "", main, flags=re.S))
        text = " " + bare(main) + " " if main else ""
        missing = (["(no <main> in the dump)"] if not main else
                   ["(the page still shows its placeholder)"] if inner == placeholder else [])
        missing += [w for w in ready if w not in text]
        if not missing:
            return text
        if time.monotonic() - start >= deadline:
            pytest.fail(f"render timeout: {route} not rendered within {deadline:.0f} s ({attempt} attempts, last "
                        f"--virtual-time-budget={budget}); still missing {missing[:5]}; page text: {text[:300]!r}")
        budget = min(budget * 2, 60000)


@pytest.mark.skipif(_browser() is None, reason="no Chrome / Chromium / Edge to render the page")
def test_headless_browser_renders_the_demo(server, tmp_path):
    """P2-2: the same seed, rendered for real (the page's own script against the real server): the overview, the
    token page and one receipt show their parts, and no placeholder or JS value leaks into the text."""
    import re
    srv, base, p = server
    en = json.loads((REPO / "ccx" / "ui_static" / "strings.json").read_text(encoding="utf-8"))["en"]
    hc1 = next(t for t in json.loads((REPO / "ccx" / "data" / "measured.json").read_text(encoding="utf-8"))["tables"]
               if t["id"] == "hc1")["rows"]                  # the published table, whatever its numbers are
    d = json.loads(get(srv, "/api/data")[2])
    shop = project(d, demo.SHOP)
    t = next(t for t in shop["tasks"] if any(pc["run_id"] == "demo-r-ok" for pc in walk(t["pieces"])))
    pc = next(pc for pc in walk(t["pieces"]) if pc["run_id"] == "demo-r-ok")
    pages = {
        # P2-10: the home page is one project's map (the one where most waits for the person); the overview moved
        "/": [en["demo_banner"][:40], "shop-api: one map", "Discount codes for the shop API", "docs-site",
              "This week's spend here", "codex:gpt-6-luna:low", "Receipts", "basis changed: the run edited",
              "tests/test_orders.py", "review by claude · haiku: pass", "Shared memory", "integer cents", "1 right",
              "discount-errors", "Where should discount codes be checked", "Who is good at what",
              en["map_skill_none"], *(f"${r['usd_per_success']}" for r in hc1)],
        "/all": [en["demo_banner"][:40], "Discount codes for the shop API", "docs-site", en["ov_title"]],
        "/map/" + project(d, demo.DOCS)["id"]: ["docs-site: one map", "which tests it ran is not known",
                                                "no external services"],
        "/tokens": [*(f"${r['usd_per_success']}" for r in hc1), *(r["right"] for r in hc1), "019a0d3m"],
        f"/{shop['id']}/{t['id']}?sel={pc['id']}": ["Add a /health endpoint", "pytest -q", "6 passed in 0.41s",
                                                   "health.py", "haiku", "$0.0051"],
    }
    for route, want in pages.items():
        text = render(srv, route, tmp_path, ready=want)
        for w in want:
            assert w in text, (route, w, text[:600])
        for bad in ("undefined", "NaN", "[object Object]"):
            assert bad not in text, (route, bad)
        assert not re.search(r"\{[a-z_]+\}", text), (route, re.search(r"\{[a-z_]+\}", text))


def _slow_browser(tmp_path, monkeypatch, slow):
    """#500: the fake browser whose first `slow` dumps come back before the page has drawn."""
    state = tmp_path / "fake-browser-500.jsonl"
    monkeypatch.setenv("FAKE_BROWSER_STATE", str(state))
    monkeypatch.setenv("FAKE_BROWSER_SLOW", str(slow))
    srv = mock.Mock(port=1, token="t")
    return srv, state, [sys.executable, str(REPO / "tests" / "fakes" / "fake_slow_browser.py")]


def test_render_waits_until_a_slow_page_has_drawn(tmp_path, monkeypatch):
    """#500: a dump that only holds the `…` placeholder is not taken as the page; it is dumped again, with a
    longer virtual-time budget, until the content shows."""
    srv, state, fake = _slow_browser(tmp_path, monkeypatch, slow=2)
    text = render(srv, "/", tmp_path, ready=["shop-api: one map"], browser=fake)
    assert "shop-api: one map" in text and "…" not in text
    calls = [json.loads(x) for x in state.read_text(encoding="utf-8").splitlines()]
    budgets = [next(a for a in c if a.startswith("--virtual-time-budget=")) for c in calls]
    assert budgets == ["--virtual-time-budget=10000", "--virtual-time-budget=20000", "--virtual-time-budget=40000"]
    assert len({next(a for a in c if a.startswith("--user-data-dir=")) for c in calls}) == 3


def test_render_waits_for_the_strings_it_was_told_to_wait_for(tmp_path, monkeypatch):
    srv, state, fake = _slow_browser(tmp_path, monkeypatch, slow=0)
    text = render(srv, "/", tmp_path, ready=["Receipts"], browser=fake)
    assert "Receipts" in text and len(state.read_text(encoding="utf-8").splitlines()) == 1


def test_render_that_never_draws_fails_as_a_render_timeout(tmp_path, monkeypatch):
    """#500: a page that never gets past its placeholder fails within the deadline, saying it is a render timeout
    (not a missing-string assertion on ' … ')."""
    srv, state, fake = _slow_browser(tmp_path, monkeypatch, slow=10 ** 6)
    t0 = time.monotonic()
    with pytest.raises(pytest.fail.Exception, match=r"render timeout: / not rendered within 2 s") as e:
        render(srv, "/", tmp_path, deadline=2, browser=fake)
    assert "placeholder" in str(e.value) and time.monotonic() - t0 < 30   # one run's 10 s floor, plus slack
    assert len(state.read_text(encoding="utf-8").splitlines()) >= 1


def test_snapshot_keeps_board_text_as_escaped_data(built, tmp_path):
    _, p, _ = built
    out = ui.export(p, tmp_path / "snap.html")
    html = out.read_text(encoding="utf-8")
    assert "\\u003cOrderForm\\u003e" in html and "<OrderForm>" not in html
    assert '"demo": true' in html


def test_env_moves_the_codex_database_into_the_demo(tmp_path, monkeypatch):
    """#1173: CODEX_SQLITE_HOME says where Codex keeps its databases, apart from CODEX_HOME: a person's own one
    must not stay in the demo's environment."""
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "own-codex"))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(tmp_path / "own-sqlite"))
    base = tmp_path.resolve() / "demo"
    with mock.patch.dict(os.environ, demo.env(base)):
        assert os.environ["CODEX_SQLITE_HOME"] == os.environ["CODEX_HOME"] == str(base / "homes" / "codex")


def test_same_records_every_time(tmp_path):
    now = time.time()

    def shape(base):
        with mock.patch.dict(os.environ, demo.env(base)):
            p = demo.build(base, now=now)
            d = ui.collect(p, now=now)
        rows = [{k: v for k, v in r.items() if k != "cwd"} for r in
                (json.loads(x) for x in p.ledger.read_text(encoding="utf-8").splitlines())]
        pieces = sorted((pc["title"], pc["status"]) for pr in d["projects"] for t in pr["tasks"] for pc in walk(t["pieces"]))
        return rows, pieces, d["month"]["sub_usd"]

    assert shape(tmp_path / "a") == shape(tmp_path / "b")


def test_rebuild_in_the_same_folder_starts_again(built):
    base, p, _ = built
    with mock.patch.dict(os.environ, demo.env(base)):
        demo.build(base)                                         # no doubled queue or board (it would hit the cap)
        d = ui.collect(Paths(base / "hub"))
    q = next(t for t in project(d, demo.DOCS)["tasks"] if t["kind"] == "queue")
    assert len(q["pieces"]) == 3


def test_not_a_demo_hub_is_refused(tmp_path):
    (tmp_path / "x" / "hub").mkdir(parents=True)
    with pytest.raises(ValueError):
        demo.build(tmp_path / "x")


def test_a_folder_with_other_files_is_refused_and_kept(tmp_path):
    mine = tmp_path / "x" / "projects" / "mine" / "keep.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine", encoding="utf-8")
    for _ in range(2):                                           # a first build and a "rebuild" both refuse
        with pytest.raises(ValueError):
            demo.build(tmp_path / "x")
    assert mine.read_text(encoding="utf-8") == "mine" and not (tmp_path / "x" / "hub").exists()
    assert not demo.remove(tmp_path / "x") and mine.exists()    # not a demo: remove() leaves it
    (tmp_path / "empty").mkdir()
    with mock.patch.dict(os.environ, demo.env(tmp_path / "empty")):
        assert demo.is_demo(demo.build(tmp_path / "empty"))      # an empty folder is fine


@pytest.mark.skipif(os.name != "nt", reason="the 260-character limit is Windows'")
def test_remove_deletes_a_demo_past_260_characters(tmp_path):
    base = tmp_path / ("d" * max(10, 140 - len(str(tmp_path))))
    with mock.patch.dict(os.environ, demo.env(base)):
        demo.build(base)
    assert demo.remove(base) and not base.exists()


def test_remove_reports_the_path_that_cannot_be_deleted(tmp_path, capsys):
    base = tmp_path / "demo"
    hub = base / "hub"
    hub.mkdir(parents=True)
    (hub / demo.DEMO_MARK).write_text("{}", encoding="utf-8")
    blocked = hub / "busy.json"
    blocked.write_text("{}", encoding="utf-8")

    def denied(path):
        raise PermissionError("file is in use")

    def cannot_remove(path, **kwargs):
        callback = kwargs.get("onexc") or kwargs["onerror"]
        error = PermissionError("file is in use")
        callback(denied, str(blocked), error if "onexc" in kwargs else (PermissionError, error, None))

    with mock.patch.object(shutil, "rmtree", side_effect=cannot_remove):
        assert demo.remove(base) is False
    err = capsys.readouterr().err
    assert str(blocked) in err and "file is in use" in err
    assert demo.remove(base) is True
    assert capsys.readouterr().err == ""


def test_remove_refuses_an_unmarked_folder_without_stderr(tmp_path, capsys):
    mine = tmp_path / "keep.txt"
    mine.write_text("keep", encoding="utf-8")
    with mock.patch.object(demo, "_rmtree") as delete:
        assert demo.remove(tmp_path) is False
    delete.assert_not_called()
    assert mine.read_text(encoding="utf-8") == "keep"
    assert capsys.readouterr().err == ""


def test_remove_displays_paths_without_windows_long_path_prefixes(tmp_path, capsys):
    failures = [r"\\?\C:\demo\busy.json: file is in use", r"\\?\UNC\server\demo\busy.json: file is in use"]
    with mock.patch.object(demo, "_rmtree", return_value=failures):
        assert demo.remove(tmp_path, owned=True) is False
    err = capsys.readouterr().err
    assert "ccx demo: these paths could not be deleted:" in err
    assert r"C:\demo\busy.json" in err and r"\\server\demo\busy.json" in err
    assert "\\\\?\\" not in err


def test_demo_cleanup_joins_a_reader_and_its_child():
    """A reader still running at scope exit can launch work that must also be joined."""
    release = threading.Event()
    started = threading.Event()
    child = mock.Mock()

    def read():
        started.set()
        release.wait(30)
        subprocess.Popen(["fake-demo-reader"])

    reader = threading.Thread(target=read, daemon=True)
    join = reader.join

    def finish_reader(*args, **kwargs):
        release.set()
        return join(*args, **kwargs)

    try:
        with mock.patch.object(subprocess, "Popen", return_value=child), \
             mock.patch.object(reader, "join", side_effect=finish_reader) as joined:
            with joined_children(threads=True):
                reader.start()
                assert started.wait(5)
                assert not release.is_set()
            joined.assert_called_once_with(timeout=30)
            assert not reader.is_alive()
            child.wait.assert_called_once_with(timeout=30)
    finally:
        release.set()
        join(30)


def test_demo_fixture_joins_reader_before_removal(built, monkeypatch):
    # check_remove's assertion runs later, during the built fixture's teardown.
    release = threading.Event()
    started = threading.Event()

    def read():
        started.set()
        release.wait(30)

    reader = threading.Thread(target=read, daemon=True)
    join = reader.join
    remove = demo.remove

    def finish_reader(*args, **kwargs):
        assert os.environ["CCX_HUB"] == str(built[1].hub)
        release.set()
        return join(*args, **kwargs)

    def check_remove(base):
        try:
            assert not reader.is_alive(), "demo reader must finish before directory removal"
        finally:
            # Release even on a regression so the test itself leaves no work.
            release.set()
            join(30)
            removed = remove(base)
        return removed

    monkeypatch.setattr(reader, "join", finish_reader)
    monkeypatch.setattr(demo, "remove", check_remove)
    reader.start()
    assert started.wait(5)
    assert not release.is_set()


def test_switch_lead_panel_and_timeline(server):
    srv, base, p = server
    d = json.loads(get(srv, "/api/data")[2])
    shop = project(d, demo.SHOP)
    sw = shop["lead_switch"]
    assert sw["current"] == "claude"
    assert [x["agent"] for x in sw["periods"]] == ["codex", "claude"]           # from the handoff record
    assert [b["label"] for b in sw["ctl"]] == ["b_cont_codex"]                   # dsh: patched as not installed
    assert "handoff --to codex --by claude --cwd" in sw["ctl"][0]["cmd"] and sw["ctl"][0]["run"]
    lead_task = next(t for t in shop["tasks"] if t["kind"] == "lead")
    assert any(h["k"] == "h_lead_at" and h["p"]["w"] == "claude" for h in lead_task["hist"])
    assert project(d, demo.DOCS)["lead_switch"]["current"] == "codex"            # the queue's lead


def test_hand_over_from_the_page(server):
    srv, base, p = server
    d = json.loads(get(srv, "/api/data")[2])
    shop = project(d, demo.SHOP)
    code, prep = post(srv, "/api/act/prepare", {"project": shop["id"], "task": "_lead", "piece": None, "btn": "c0"})
    assert code == 200 and prep["nonce"] and not prep["spends"]
    assert "--from-transcript claude --no-model --cwd" in prep["cmd"]          # the Claude conversation file is there
    assert prep["transcript"].endswith(f"{demo.LEAD_SESSION}.jsonl")
    code, out = post(srv, "/api/act/run", {"nonce": prep["nonce"]})
    assert code == 200 and out["ok"], out
    h = out["handoff"]
    f = Path(h["file"])
    assert f.is_file() and base.resolve() in f.resolve().parents and h["to"] == "codex"
    assert h["paste"].startswith("Continue the work described in the handoff at .ccx/handoffs/")
    assert h["blank"] is False and h["shown_at_start"] is True
    assert "from=claude to=codex" in f.read_text(encoding="utf-8")
    assert post(srv, "/api/act/run", {"nonce": prep["nonce"]})[0] == 409          # once
    d = json.loads(get(srv, "/api/data")[2])
    sw = project(d, demo.SHOP)["lead_switch"]
    assert sw["current"] == "codex" and [b["label"] for b in sw["ctl"]] == ["b_cont_claude"]
    lead_task = next(t for t in project(d, demo.SHOP)["tasks"] if t["kind"] == "lead")
    assert any(x["k"] == "h_lead_switch" and (x["p"]["w"], x["p"]["w2"]) == ("claude", "codex") for x in lead_task["hist"])


def test_demo_shows_but_never_runs_a_command_that_starts_an_agent(server):
    srv, base, p = server
    d = json.loads(get(srv, "/api/data")[2])
    shop = project(d, demo.SHOP)
    t = next(t for t in shop["tasks"] if any(pc["run_id"] == "demo-r-review" for pc in walk(t["pieces"])))
    pc = next(pc for pc in walk(t["pieces"]) if pc["run_id"] == "demo-r-review")
    i = next(i for i, b in enumerate(pc["act"]["buttons"]) if b["label"] == "b_one_more")   # one more round starts an agent
    code, prep = post(srv, "/api/act/prepare", {"project": shop["id"], "task": t["id"], "piece": pc["id"], "btn": f"a{i}"})
    assert code == 200 and prep["demo"] and prep["nonce"] is None and "ccx resume demo-r-review" in prep["cmd"]
    assert len(list(p.runs.iterdir())) == 8                                       # nothing was started (6 + 2 reviews)


def test_demo_server_refuses_a_spending_job_even_if_prepared(server):
    srv, base, p = server
    srv.pending["forged"] = {"argv": ["ccx", "resume", "demo-r-env"], "spends": True, "until": time.time() + 60}
    code, out = post(srv, "/api/act/run", {"nonce": "forged"})
    assert code == 409 and "demo" in json.dumps(out)
    assert len(list(p.runs.iterdir())) == 8


def test_handoff_without_a_conversation_file_says_it_is_blank(server):
    """docs-site is led by Codex and the demo seeds no Codex session file: the handoff is the blank template, and the
    page is told so before (no transcript) and after (blank)."""
    srv, base, p = server
    d = json.loads(get(srv, "/api/data")[2])
    docs = project(d, demo.DOCS)
    i = next(i for i, b in enumerate(docs["lead_switch"]["ctl"]) if b["label"] == "b_cont_claude")
    code, prep = post(srv, "/api/act/prepare", {"project": docs["id"], "task": "_lead", "piece": None, "btn": f"c{i}"})
    assert code == 200 and "transcript" in prep and prep["transcript"] is None
    code, out = post(srv, "/api/act/run", {"nonce": prep["nonce"]})
    assert code == 200 and out["ok"], out
    assert out["handoff"]["blank"] is True


@pytest.mark.parametrize("to,shown", [("claude", True), ("codex", True), ("any", True), ("dsh", False),
                                      ("gemini", False)])
def test_paste_line_matches_what_the_tool_reads_at_start(to, shown):
    from ccx.handoff_files import paste_line
    line = paste_line(to, ".ccx/handoffs/x.md")
    assert ".ccx/handoffs/x.md" in line and ("shown at start-up" in line) is shown
    r = ui.handoff_result(["ccx", "handoff", "--to", to, "--by", "claude", "--cwd", "."],
                          json.dumps({"handoff": "x.md", "paste": line}))
    assert r["shown_at_start"] is shown and r["blank"] is False


def test_lead_periods_follow_a_task_led_after_the_last_handoff(tmp_path):
    rd = ui.Reader(Paths(tmp_path / "hub"))
    from ccx import project as proj
    proj.handoff(tmp_path, "claude", "codex", "done: x")
    t_handoff = ui.handoff_history(rd, tmp_path)[-1]["ts"]
    sw = ui.lead_switch(rd, tmp_path, [{"last": t_handoff + 3600, "lead": {"agent": "claude"}}])
    assert sw["current"] == "claude"
    assert [(x["agent"], x["until"] is None) for x in sw["periods"]] == [("claude", False), ("codex", False),
                                                                         ("claude", True)]


def test_lead_switch_without_a_known_lead_offers_nothing(tmp_path):
    rd = ui.Reader(Paths(tmp_path / "hub"))
    sw = ui.lead_switch(rd, tmp_path, [])
    assert sw == {"current": None, "ctl": [], "periods": [], "switches": []}


def test_deepseek_is_offered_when_dsh_is_installed(tmp_path, monkeypatch):
    for tool in ("dsh", "codex"):
        (tmp_path / f"{tool}.py").touch()       # a path with no program there is not installed (#1586)
    monkeypatch.setenv("CCX_DSH_BIN", str(tmp_path / "dsh.py"))
    monkeypatch.setenv("CCX_CODEX_BIN", str(tmp_path / "codex.py"))     # each lead's button needs it installed (#1199)
    rd = ui.Reader(Paths(tmp_path / "hub"))
    sw = ui.lead_switch(rd, tmp_path, [{"last": time.time(), "lead": {"agent": "claude"}}])
    assert [b["label"] for b in sw["ctl"]] == ["b_cont_codex", "b_cont_dsh"]
    assert sw["ctl"][1]["argv"][:4] == ["ccx", "handoff", "--to", "dsh"]


def test_cli_demo_export_writes_only_the_demo(tmp_path):
    own_hub = Path(os.environ["CCX_HUB"])
    out = tmp_path / "demo.html"
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "demo", "--dir", str(tmp_path / "d"), "--export", str(out)],
                       capture_output=True, text=True, encoding="utf-8", timeout=180, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert '"demo": true' in out.read_text(encoding="utf-8")
    assert demo.is_demo(Paths(tmp_path / "d" / "hub"))
    assert list(own_hub.iterdir()) == []
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "handoff", "-h"], capture_output=True, text=True,
                       encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)
    assert "--cwd" in r.stdout


def test_cli_demo_uses_inside_worktree_layout(tmp_path):
    from ccx import queue as wq
    from ccx.config import load_config, paths
    from ccx.workspace import canonical

    tmp_path = canonical(tmp_path)
    base = tmp_path / "demo"
    out = tmp_path / "demo.html"
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "demo", "--dir", str(base), "--export", str(out)],
                       cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=180,
                       stdin=subprocess.DEVNULL, env={**os.environ, "CCX_DEMO_WORKTREE_LOCATION": "inside"})
    assert r.returncode == 0, r.stdout + r.stderr
    p = Paths(base / "hub")
    root = base / "projects" / demo.DOCS
    wt = root / ".ccx" / "worktrees" / "demo-q2"
    rec = json.loads((p.runs / "demo-q2" / "run.json").read_text(encoding="utf-8"))
    assert Path(rec["worktree"]) == wt
    assert wq.load(root)["items"]["q2"]["worktree"] == str(wt)
    assert ui.project_root(str(wt)) == root
    assert out.is_file()
    assert load_config(p)["worktree"]["location"] == "inside"
    assert list(paths().hub.iterdir()) == []


def test_cli_demo_export_without_dir_leaves_no_folder(tmp_path):
    tmp = tmp_path / "t"
    tmp.mkdir()
    env = {**os.environ, "TEMP": str(tmp), "TMP": str(tmp), "TMPDIR": str(tmp)}
    out = tmp_path / "demo.html"
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "demo", "--export", str(out)], capture_output=True,
                       text=True, encoding="utf-8", timeout=180, stdin=subprocess.DEVNULL, env=env)
    assert r.returncode == 0, r.stderr
    assert '"demo": true' in out.read_text(encoding="utf-8")
    assert not list(tmp.glob("ccx-demo-*"))                      # the export needs no folder afterwards


# ---- PM review, part B: undo and "the review is wrong" on the card, the queue's order, small text bugs
def _review_piece(d):
    shop = project(d, demo.SHOP)
    t = next(t for t in shop["tasks"] if any(pc["run_id"] == "demo-r-review" for pc in walk(t["pieces"])))
    return shop, t, next(pc for pc in walk(t["pieces"]) if pc["run_id"] == "demo-r-review")


@pytest.mark.skipif(not HAS_GIT, reason="the undo snapshot needs git")
def test_undo_this_run_from_the_page_puts_the_files_back(server):
    """A finished write run with ccx's snapshot offers "Undo this run": prepare shows `ccx undo <id> --apply`
    (records, starts nothing, so a demo hub runs it), the second click puts the files back once; afterwards the
    piece says it was undone and offers no undo."""
    srv, base, p = server
    shop, t, pc = _review_piece(json.loads(get(srv, "/api/data")[2]))
    i = next(i for i, b in enumerate(pc["ctl"]) if b["label"] == "b_undo")
    b = pc["ctl"][i]
    assert b["run"] and not b["spends"] and b["argv"] == ["ccx", "undo", "demo-r-review", "--apply"]
    assert b["note"] == "act_undo_note"
    root = Path(shop["path"])
    assert "apply" in (root / "orders.py").read_text(encoding="utf-8")
    code, prep = post(srv, "/api/act/prepare", {"project": shop["id"], "task": t["id"], "piece": pc["id"], "btn": f"c{i}"})
    assert code == 200 and prep["nonce"] and not prep.get("demo") and prep["cmd"] == "ccx undo demo-r-review --apply"
    # the confirm box lists what `ccx undo`'s own dry run would do: exactly the run's files
    assert prep["undo"] == {"restore": ["orders.py"], "move_aside": ["checkout.py", "discounts.py"], "chain_from": None}
    code, out = post(srv, "/api/act/run", {"nonce": prep["nonce"]})
    assert code == 200 and out["ok"], out
    assert (root / "orders.py").read_text(encoding="utf-8").startswith("def total(items):")
    assert not (root / "discounts.py").exists() and (root / ".ccx" / "undo" / "demo-r-review" / "discounts.py").exists()
    _, _, pc = _review_piece(json.loads(get(srv, "/api/data")[2]))
    assert pc.get("undone") and not any(b["label"] == "b_undo" for b in pc["ctl"])
    assert pc["act"] and pc["act"]["what"] == "a_review_failed"       # undo is not a verdict: it still waits for yours


@pytest.mark.skipif(not HAS_GIT, reason="the undo snapshot needs git")
def test_undo_from_the_page_refuses_when_it_would_put_back_a_file_the_run_did_not_change(server):
    """A tracked file deleted after the run is still put back by `ccx undo` (nothing is lost), but it is not the
    run's change: the page refuses and names it."""
    srv, base, p = server
    shop, t, pc = _review_piece(json.loads(get(srv, "/api/data")[2]))
    i = next(i for i, b in enumerate(pc["ctl"]) if b["label"] == "b_undo")
    (Path(shop["path"]) / "README.md").unlink()
    code, out = post(srv, "/api/act/prepare", {"project": shop["id"], "task": t["id"], "piece": pc["id"], "btn": f"c{i}"})
    assert code != 200 and "did not leave changed" in json.dumps(out) and "README.md" in json.dumps(out), out
    assert not (p.runs / "demo-r-review" / "undone.json").exists()


@pytest.mark.skipif(not HAS_GIT, reason="the undo snapshot needs git")
def test_undo_from_the_page_refuses_when_it_would_revert_other_work(server):
    """A later edit in a file that the run changed: the page refuses, at prepare and again at run (an edit made between the
    two clicks), and touches nothing. One in a file that the run never touched is in nobody's way."""
    srv, base, p = server
    shop, t, pc = _review_piece(json.loads(get(srv, "/api/data")[2]))
    i = next(i for i, b in enumerate(pc["ctl"]) if b["label"] == "b_undo")
    root = Path(shop["path"])
    want = {"project": shop["id"], "task": t["id"], "piece": pc["id"], "btn": f"c{i}"}
    code, prep = post(srv, "/api/act/prepare", want)
    assert code == 200 and prep["nonce"]
    for name in ("README.md", "orders.py"):
        f = root / name
        f.write_text(f.read_text(encoding="utf-8") + "\n# an edit of the person's own\n", encoding="utf-8")
        if name == "README.md":
            code, prep = post(srv, "/api/act/prepare", want)
            assert code == 200 and "README.md" not in json.dumps(prep["undo"]), prep
    code, out = post(srv, "/api/act/run", {"nonce": prep["nonce"]})          # checked again before it runs
    assert code != 200 and "orders.py" in json.dumps(out), out
    code, out = post(srv, "/api/act/prepare", want)
    assert code != 200 and "orders.py" in json.dumps(out) and "nothing is touched" in json.dumps(out), out
    assert "apply" in (root / "orders.py").read_text(encoding="utf-8")        # nothing was put back
    assert all("an edit of the person's own" in (root / n).read_text(encoding="utf-8") for n in ("README.md", "orders.py"))
    assert not (p.runs / "demo-r-review" / "undone.json").exists()


def test_undo_preview_refuses_while_a_run_goes_on_from_it(tmp_path):
    """A resume or review fix round of the run that is running: undo would change files under a working agent."""
    p = Paths(tmp_path / "hub")
    for rid, rec in (("r1", {"run_id": "r1", "state": "done", "mode": "write"}),
                     ("r2", {"run_id": "r2", "state": "running", "mode": "write", "resumed_from": "r1"})):
        (p.runs / rid).mkdir(parents=True)
        (p.runs / rid / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(LookupError, match="r2"):
        ui.undo_preview(p, "r1")
    (p.runs / "r2" / "run.json").write_text(json.dumps({"run_id": "r2", "state": "running", "mode": "write"}),
                                             encoding="utf-8")
    (p.runs / "r2" / "undo.json").write_text(json.dumps({"chain_from": "r1"}), encoding="utf-8")
    with pytest.raises(LookupError, match="r2"):
        ui.undo_preview(p, "r1")
    (p.runs / "r1" / "undone.json").write_text("{}", encoding="utf-8")
    with pytest.raises(LookupError, match="undone already"):
        ui.undo_preview(p, "r1")


def test_review_is_wrong_on_a_queue_piece_is_a_queue_verdict(tmp_path):
    """On a queue piece whose run failed its review, overruling the review (or handling it by hand) is `ccx q done`,
    which records the run's verdict too: a run verdict alone would leave the piece failed, hidden and unmergeable."""
    wt = tmp_path / "wt"
    wt.mkdir()
    rec = {"run_id": "r1", "state": "done", "mode": "write", "kind": "review_failed", "to": "codex", "attempts": [],
           "result": {"status": "done"}, "review": {"verdict": "issues", "issues": ["[must] x"], "by": "claude:sonnet"}}
    q = {"items": {"q1": {"id": "q1", "title": "x", "status": "failed", "run": "r1", "worktree": str(wt),
                          "agent": "codex"}}, "order": ["q1"]}
    rd = ui.Reader(Paths(tmp_path / "hub"))
    pc = ui._queue_pieces(rd, tmp_path, q, {"r1": rec}, {}, time.time())[0]
    assert pc["status"] == "decide" and pc["act"]["what"] == "a_review_failed"
    bs = {b["label"]: b for b in pc["act"]["buttons"]}
    assert bs["b_accept_anyway"]["argv"][:6] == ["ccx", "q", "done", "q1", "--ok", "1"]
    assert bs["b_myself"]["argv"][:6] == ["ccx", "q", "done", "q1", "--ok", "0"]
    assert "--cwd" in bs["b_accept_anyway"]["argv"] and pagebuttons._op(bs["b_accept_anyway"]["argv"]) == "record"
    assert pc["act"]["then"] == "ccx q accept q1"
    q["items"]["q1"].update(status="done", verdict=True)            # what `ccx q done q1 --ok 1` writes
    rec["verdict"] = {"ok": True}
    pc = ui._queue_pieces(rd, tmp_path, q, {"r1": rec}, {}, time.time())[0]
    assert pc["act"] is None and pc["ctl"][0]["label"] == "b_q_merge"   # the merge comes next


def test_merge_button_refusal_comes_back_when_prepared(server):
    """`ccx q accept` runs in the background, so prepare runs its --dry-run first: a refusal (a protected branch,
    uncommitted changes, a missing worktree...) is said on the page at once, not only in the job's log."""
    srv, base, p = server
    docs = project(json.loads(get(srv, "/api/data")[2]), demo.DOCS)
    with pytest.raises(LookupError, match="q2"):
        ui.merge_preview(p, ["ccx", "q", "accept", "q2", "--cwd", docs["path"]])


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_overview_distinguishes_overrides_from_verified_work(server, tmp_path):
    from test_ui_runs import HeadlessBrowser

    srv, base, p = server
    demo.seed_workbench(p)
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    try:
        b.call("Page.navigate", {"url": srv.url})
        b.wait_for("!!document.querySelector('#nav a')")
        b.evaluate("document.documentElement.lang.startsWith('en') || document.querySelector('[data-do=lang]').click()")
        for title, rid, action, label in (("Apply a discount", "demo-r-review", "a3", "Accept anyway"),
                                          ("List the words", "demo-wb-terms", "a0", "✓ Looks right"),
                                          ("Check every link", "demo-wb-links", "a0", "✓ Looks right")):
            b.evaluate("location.hash='#/all'")
            link = f"[...document.querySelectorAll('.todo a')].find(a=>a.innerText.includes('{title}'))"
            b.wait_for(f"!!{link}")
            b.evaluate(f"{link}.click()")
            b.wait_for(f"document.querySelector('#drawer .what')?.innerText.includes('{title}')")
            button = f"document.querySelector('#drawer [data-btn={action}]')"
            assert b.evaluate(button + ".innerText") == label
            if label == "Accept anyway":
                assert not b.evaluate(button + ".matches('.primary,.good')")
                assert b.evaluate("document.querySelector('#drawer .primary[data-btn]').dataset.btn") == "a1"
                b.evaluate(button + ".click()")
                b.wait_for("!!document.querySelector('[data-do=act-run]')")
                assert b.evaluate("document.querySelector('[data-do=act-run]').innerText") == label
                assert f"verify {rid} --ok 1" in b.evaluate("document.getElementById('cmdtext').innerText")
                b.evaluate("document.querySelector('[data-do=act-cancel]').click()")
            else:
                assert b.evaluate(button + ".matches('.good')")
    finally:
        b.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_same_write_evidence_in_all_three_pages(built, tmp_path, monkeypatch):
    """The page API calls both an implicit and an explicit skip 'skipped'. Under `auto` a small change whose own check
    passed gets no review and no record of one: an ordinary result. Where a review was asked for, that is a gap."""
    from ccx import apijobs
    from ccx.assessment import NO_REVIEWER
    from ccx.commands.ui import _chat
    from test_ui_runs import HeadlessBrowser

    base, p, _ = built
    root = base / "projects" / demo.SHOP
    passed = {"cmd": "fixture", "passed": True, "exit": 0}
    review = {"by": "claude:sonnet:medium", "verdict": "pass"}
    skipped = {"verdict": "skipped", "skipped": "clean"}
    unknown = {**passed, "covers": {"unknown": "not python"}}
    detail = apijobs.Facts.detail

    def older_response(facts):
        data = detail(facts)
        if facts.work.get("run_id") == "demo-legacy":
            data.pop("review_gap", None)
            data.pop("acceptance_hint", None)
        return data

    monkeypatch.setattr(apijobs.Facts, "detail", older_response)
    cases = [("implicit", passed, None), ("asked", passed, None), ("off", passed, None),
             ("nobody", passed, {"verdict": "not-run", "reason": "100 lines", "error": NO_REVIEWER}),
             ("answer", None, None),
             ("weak", {**passed, "unchanged_tree": True}, None), ("explicit", passed, skipped), ("legacy", passed, skipped),
             ("uncovered", unknown, skipped), ("independent", unknown, review),
             ("edited", {**passed, "covers": {"files": ["tests/test_other.py"], "n_files": 1}}, review),
             ("verified", passed, review), ("unstarted", {**passed, "started": False}, review),
             ("nonzero", {**passed, "exit": 1}, review),
             ("unseen", {**passed, "unconfirmed": "nothing shows that a test ran"}, review)]      # #2314
    for i, (name, check, rv) in enumerate(cases):
        demo._run(p, "demo-" + name, root, "Delivery " + name, time.time() - 300 - i, check=check,
                  review_mode={"asked": "on", "off": "off"}.get(name, "auto"), mode="read" if name == "answer" else "write", **({"review": rv} if rv else {}),
                  **({"edited_tests": ["tests/test_old.py"]} if name == "edited" else {}))

    for page in ("chat", "workbench", "overview"):
        chat = page == "chat"
        srv = ui.UI(p, chat=chat, workbench=page == "workbench", idle_s=90,
                    api=(lambda: _chat(p, False, None, root)) if chat else None)
        thread = threading.Thread(target=srv.serve, daemon=True)
        thread.start()
        b = None
        try:
            b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / page)
            b.call("Page.navigate", {"url": srv.url})
            language = {"chat": "#lang", "workbench": "#language", "overview": "[data-do=lang]"}[page]
            for name, _, _ in cases:
                ready = name in ("verified", "implicit", "off", "answer", "explicit", "independent") or (name == "legacy" and not chat)
                if chat:
                    selector, title = "#jobs .item", "#jobTop h2"
                elif page == "workbench":
                    selector, title = "#tasks .task", "#detail h1"
                else:
                    b.wait_for("!!document.querySelector('#nav a')")
                    b.evaluate("location.hash='#/all'")
                    selector, title = ".todo a", "#drawer .what"
                target = f"[...document.querySelectorAll('{selector}')].find(n=>n.innerText.includes('Delivery {name}'))"
                b.wait_for(f"!!{target}")
                b.evaluate(f"{target}.click()")
                b.wait_for(f"document.querySelector('{title}')?.innerText.includes('Delivery {name}')")
                for lang in ("en", "zh"):
                    b.evaluate(f"document.documentElement.lang.startsWith('{lang}') || document.querySelector('{language}').click()")
                    b.wait_for(f"document.documentElement.lang.startsWith('{lang}')")
                    override = "Accept anyway" if lang == "en" else "仍要收下（例外）"
                    if name in ("uncovered", "edited"):
                        messages = {"uncovered": ("coverage is unknown", "覆盖范围未知"),
                                    "edited": ("Existing tests changed", "已有测试被修改")}
                        area = {"chat": "#jobTop", "workbench": "#decision", "overview": "#drawer"}[page]
                        message = messages[name][lang == "zh"]
                        assert message in b.evaluate(f"document.querySelector('{area}').innerText"), (name, page, lang)
                    if name == "unseen":            # it ended well, and that is all that is known: never "passed"
                        area, words = {"chat": ("#jobTop [data-f=tests]", ("Nothing shows that the tests passed", "看不出测试都过了")),
                                       "workbench": ("#detail", ("nothing shows that the tests passed", "看不出测试都过了")),
                                       "overview": ("#drawer .judge", ("not confirmed", "没核实"))}[page]
                        assert words[lang == "zh"] in b.evaluate(f"document.querySelector('{area}').innerText"), (page, lang)
                    if chat and name == "answer":              # nothing to take: no advice to go back, no exception
                        said = b.evaluate("document.querySelector('#jobTop').innerText")
                        assert override not in said and not b.evaluate("!!document.querySelector('#jobTop .acts .primary[data-f=more]')")
                    elif chat:
                        primary = b.evaluate("document.querySelector('#jobTop .acts .primary')?.dataset.f")
                        assert primary == ("accept" if ready else "more"), (name, lang, primary)
                        accept = b.evaluate("document.querySelector('#jobTop [data-f=accept]').innerText")
                        if name in ("asked", "nobody", "off"):          # the page has its own words for this one
                            assert accept == ("Accept without a review" if lang == "en" else "没审也收下")
                        else:
                            assert (accept == override) == (not ready), (name, lang, accept)
                        if name == "legacy":
                            uncertain = "cannot confirm" if lang == "en" else "无法确认"
                            assert uncertain in b.evaluate("document.querySelector('#jobTop').innerText")
                        if name in ("implicit", "weak", "explicit"):
                            missing, small = (("No review or policy skip", "A small change: no separate review") if lang == "en" else
                                              ("没有复核或按规则跳过", "改动小，没另请人审"))
                            said = b.evaluate("document.querySelector('#jobTop').innerText")
                            assert (missing in said, small in said) == (name == "weak", name != "weak"), (name, lang)
                    elif page == "workbench":
                        primary = b.evaluate("document.querySelector('#decision .primary')?.dataset.verb")
                        assert primary == ("accept" if ready else "reject"), (name, lang, primary)
                        assert b.evaluate("!!document.querySelector('[data-verb=accept]')") == (name not in ("unstarted", "nonzero"))
                        if name == "asked":
                            reason = "no review or policy skip" if lang == "en" else "没有复核或按规则跳过"
                            assert reason in b.evaluate("document.querySelector('#decision').innerText")
                    else:
                        assert b.evaluate("document.querySelector('#drawer [data-btn=a0]').matches('.good')") == ready, (name, lang)
                        if not ready:
                            assert b.evaluate("document.querySelector('#drawer [data-btn=a0]').innerText") == override
                        if name in ("unstarted", "nonzero", "unseen"):
                            wanted = "fail" if name == "nonzero" else "cost"
                            assert b.evaluate("document.querySelector('#drawer .judge .jcol:last-child .says span').className") == wanted
                            assert not b.evaluate("!!document.querySelector('#drawer .dl .pass + .mono')")
        finally:
            if b:
                b.close()
            srv.stop()
            thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_chat_says_what_is_open_when_only_a_question_is(built, tmp_path):
    """The change passed its check, and a later round only asks: nobody is told to add checks to it, nor that it was reviewed."""
    from ccx.commands.ui import _chat
    from test_ui_runs import HeadlessBrowser

    base, p, _ = built
    root, now = base / "projects" / demo.SHOP, time.time()
    passed = {"check": {"cmd": "fixture", "passed": True, "exit": 0}, "review": {"by": "claude:sonnet:medium", "verdict": "pass"}, "review_mode": "auto"}
    asks = {"ok": False, "result": {"status": "blocked", "summary": "Which zone?", "open_questions": ["Which zone?"], "files_changed": [], "verification": ""}}
    demo._run(p, "demo-w1", root, "Delivery later", now - 300, **passed)
    demo._run(p, "demo-w2", root, "And the zone?", now - 200, mode="read", resumed_from="demo-w1", resume_chain=1, **asks)
    demo._run(p, "demo-u1", root, "Delivery unseen", now - 280, check=passed["check"], review_mode="off")
    demo._run(p, "demo-u2", root, "And the zone?", now - 180, mode="read", resumed_from="demo-u1", resume_chain=1, **asks)
    demo._run(p, "demo-w3", root, "Delivery itself", now - 100, **passed, **asks)          # here the change is what is not finished
    srv = ui.UI(p, chat=True, idle_s=90, api=lambda: _chat(p, False, None, root))
    thread = threading.Thread(target=srv.serve, daemon=True)
    thread.start()
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "chat")
    try:
        b.call("Page.navigate", {"url": srv.url})
        for name, only_asks in (("later", True), ("unseen", True), ("itself", False)):
            target = f"[...document.querySelectorAll('#jobs .item')].find(n=>n.innerText.includes('Delivery {name}'))"
            b.wait_for(f"!!{target}")
            b.evaluate(f"{target}.click()")
            b.wait_for(f"document.querySelector('#jobTop h2')?.innerText.includes('Delivery {name}')")
            for lang, override, open_, add in (("en", ("Accept anyway", "Accept without a review"), "The change itself passed its check", "Ask for fixes or missing checks"),
                                               ("zh", ("仍要收下（例外）", "没审也收下"), "改动本身通过了检查", "补齐检查")):
                b.evaluate(f"document.documentElement.lang.startsWith('{lang}') || document.querySelector('#lang').click()")
                b.wait_for(f"document.documentElement.lang.startsWith('{lang}')")
                said = b.evaluate("document.querySelector('#jobTop').innerText")
                assert (open_ in said, add in said) == (only_asks, not only_asks), (name, lang, said)
                assert b.evaluate("document.querySelector('#jobTop [data-f=accept]').innerText") == override[name == "unseen"]
    finally:
        b.close()
        srv.stop()
        thread.join(5)


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
@pytest.mark.skipif(not HAS_GIT, reason="the file comparison needs git")
@pytest.mark.parametrize("draft", [False, True, "ime", "ime-poll", "ime-refresh"])
def test_late_mismatch_retires_an_open_accept_even_with_focus(server, tmp_path, monkeypatch, draft):
    from ccx import ledger
    from test_ui_runs import HeadlessBrowser

    srv, _, p = server
    rid = "demo-r-review"
    rec = ledger.load_run(p, rid)
    rec.update(kind="ok", check={"cmd": "fixture", "exit": 0, "passed": True},
               review={"verdict": "pass", "by": "claude:sonnet:medium"})
    ledger.write_record(p.runs / rid, rec)
    real, release = srv.judge, threading.Event()

    def delayed(run):
        result = real(run)
        if run == rid:
            assert result["mismatch"]
            release.wait(20)
        return result

    monkeypatch.setattr(srv, "judge", delayed)
    b = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "late")
    try:
        b.call("Page.navigate", {"url": srv.url})
        b.wait_for("!!document.querySelector('#nav a')")
        b.evaluate("location.hash='#/all'")
        link = "[...document.querySelectorAll('.todo a')].find(n=>n.innerText.includes('Apply a discount'))"
        b.wait_for(f"!!{link}")
        b.evaluate(f"{link}.click()")
        b.wait_for("!!document.querySelector('#drawer .good[data-btn=a0]')")
        if draft:
            b.evaluate("document.querySelector('#drawer [data-btn=a1]').click()")
            b.wait_for("!!document.querySelector('#rnote')")
            b.evaluate("document.querySelector('#rnote').value='check prices'; document.querySelector('#rnote').focus()")
        else:
            b.evaluate("document.querySelector('#drawer [data-btn=a0]').click()")
            b.wait_for("!!document.querySelector('#drawer .primary[data-do=act-run]')")
            b.evaluate("document.querySelector('#drawer [data-do=act-run]').focus()")
        composing = isinstance(draft, str)
        if composing:
            # A preview may still be open when the person goes back to typing a return reason.
            b.evaluate("document.querySelector('#drawer [data-btn=a0]').click()")
            b.wait_for("!!document.querySelector('#drawer .primary[data-do=act-run]')")
            b.evaluate("""(() => {
                const note = document.querySelector('#rnote'), reasons = note.closest('#reasons');
                note.value = '';
                note.focus();
                window.ime = {note, started:false, ended:false, detached:false};
                note.addEventListener('compositionstart', () => ime.started = true);
                note.addEventListener('compositionend', () => ime.ended = true);
                new MutationObserver(changes => {
                    if (changes.some(c => [...c.removedNodes].some(n => n === reasons || n.contains(note))))
                        ime.detached = true;
                }).observe(document.body, {childList:true, subtree:true});
                const json = Response.prototype.json;
                Response.prototype.json = async function() {
                    const data = await json.call(this);
                    if (data.mismatch) ime.received = true;
                    if (ime.poll && data.projects) {
                        const piece = data.projects.flatMap(p => p.tasks).flatMap(t => t.pieces)
                            .find(p => p.run_id === "demo-r-review");
                        if (piece) {
                            if (ime.poll === "ime-poll") piece.acceptance_hint = "verify";
                            else data.poll_s = 4.5;  // unrelated change that also schedules a redraw
                            ime.updated = true;
                        }
                    }
                    return data;
                };
            })()""")
            b.call("Input.imeSetComposition", {"text": "hedui", "selectionStart": 5, "selectionEnd": 5})
            b.wait_for("ime.started")
            if draft != "ime":
                b.evaluate(f"ime.poll = {json.dumps(draft)}")
                b.wait_for("ime.updated")
                # A refresh can invalidate the preview before the diff request comes back.
                if draft == "ime-poll":
                    assert not b.evaluate("!!document.querySelector('#drawer [data-do=act-run]')")
                else:
                    assert b.evaluate("!!document.querySelector('#drawer [data-do=act-run]')")
                assert b.evaluate("!ime.detached && !ime.ended && document.activeElement === ime.note")
        release.set()
        if composing:
            b.wait_for("ime.received && !document.querySelector('#drawer [data-do=act-run]')")
            assert b.evaluate("!ime.detached && !ime.ended && ime.note.isConnected && document.activeElement === ime.note")
            b.call("Input.insertText", {"text": "核对价格"})
            b.wait_for("ime.ended")
        b.wait_for("!!document.querySelector('#drawer .mismatch')")
        assert not b.evaluate("!!document.querySelector('#drawer [data-do=act-run]')")
        assert not b.evaluate("document.querySelector('#drawer [data-btn=a0]').matches('.good,.primary')")
        if composing:
            assert b.evaluate("document.activeElement === ime.note && ime.note.value === '核对价格'")
            return
        if draft:
            assert b.evaluate("document.activeElement.id === 'rnote' && document.activeElement.value === 'check prices'")
            return
        b.evaluate("document.querySelector('#drawer [data-btn=a0]').click()")
        b.wait_for("!!document.querySelector('#drawer [data-do=act-run]')")
        assert not b.evaluate("!!document.querySelector('#drawer .primary[data-do=act-run]')")
    finally:
        release.set()
        b.close()


def test_review_is_wrong_accept_records_an_ok_verdict(server):
    srv, base, p = server
    shop, t, pc = _review_piece(json.loads(get(srv, "/api/data")[2]))
    labels = [b["label"] for b in pc["act"]["buttons"]]
    assert labels == ["b_see", "b_lead_fixes", "b_one_more", "b_accept_anyway", "b_myself"]
    lead = pc["act"]["buttons"][1]
    assert lead.get("prose") and not lead["run"]                   # a message for the lead, labelled so on the page
    i = labels.index("b_accept_anyway")
    b = pc["act"]["buttons"][i]
    assert b["run"] and not b["spends"] and b["argv"][:5] == ["ccx", "verify", "demo-r-review", "--ok", "1"]
    code, prep = post(srv, "/api/act/prepare", {"project": shop["id"], "task": t["id"], "piece": pc["id"], "btn": f"a{i}"})
    assert code == 200 and prep["nonce"]
    code, out = post(srv, "/api/act/run", {"nonce": prep["nonce"]})
    assert code == 200 and out["ok"], out
    _, _, pc = _review_piece(json.loads(get(srv, "/api/data")[2]))
    assert pc["act"] is None and pc["verdict"]["ok"] is True


def test_queue_piece_says_the_merge_comes_after_the_verdict(server):
    srv, base, p = server
    docs = project(json.loads(get(srv, "/api/data")[2]), demo.DOCS)
    q2 = next(pc for t in docs["tasks"] for pc in walk(t["pieces"]) if pc.get("qid") == "q2")
    assert q2["act"]["buttons"][0]["argv"][:4] == ["ccx", "q", "done", "q2"]     # its worktree is not there (a demo)
    assert q2["act"]["then"] == "ccx q accept q2"
    queue = next(t for t in docs["tasks"] if t["kind"] == "queue")
    assert queue["budget"]                                          # the page's top box: "Work queue: 3 pieces (budget $0.05)"


def test_env_failure_without_a_reason_has_no_empty_brackets(server):
    srv, base, p = server
    shop = project(json.loads(get(srv, "/api/data")[2]), demo.SHOP)
    pc = next(pc for t in shop["tasks"] for pc in walk(t["pieces"]) if pc["run_id"] == "demo-r-env")
    key, params = pc["act"]["why"]
    strings = json.loads((REPO / "ccx" / "ui_static" / "strings.json").read_text(encoding="utf-8"))
    if params["err"]:
        assert key in ("w_env", "w_env_codex")
    else:
        assert key in ("w_env_noerr", "w_env_codex_noerr")
        for lg in ("zh", "en"):
            assert "{err}" not in strings[lg][key] and "（）" not in strings[lg][key] and "()" not in strings[lg][key]


def test_the_merge_is_asked_for_once_the_run_was_judged(tmp_path):
    """#1219: the verdict is on the piece's run (which the queue then knows); the merge settles the piece."""
    wt = tmp_path / "wt"
    wt.mkdir()
    rec = {"run_id": "r1", "state": "finished", "mode": "write", "ok": True, "to": "codex", "attempts": [],
           "result": {"status": "done"}, "check": {"cmd": "x", "passed": True, "exit": 0}}
    rd = ui.Reader(Paths(tmp_path / "hub"))

    def first(**said):
        it = {"id": "q1", "title": "x", "status": "done", "run": "r1", "worktree": str(wt), "agent": "codex", **said}
        pc = ui._queue_pieces(rd, tmp_path, {"items": {"q1": it}, "order": ["q1"]}, {"r1": rec}, {}, time.time())[0]
        return pc["status"], pc["act"] and pc["act"]["buttons"][0]["argv"][:5]
    # not `ccx q done`: what waits on q1 would start before the merge
    assert first() == ("review", ["ccx", "verify", "r1", "--ok", "1"])
    rec["verdict"] = {"ok": True}
    assert first(verdict=True, verified_run="r1") == ("review", ["ccx", "q", "accept", "q1", "--cwd"])
    rec["verdict"] = {"ok": False}
    assert first(verdict=False, verified_run="r1") == ("fail", None)


def test_merge_button_after_the_verdict_runs_q_accept_in_the_background(tmp_path):
    from ccx import queue as wq
    wt = tmp_path / "wt"
    wt.mkdir()
    q = {"items": {"q1": {"id": "q1", "title": "x", "status": "done", "verdict": True, "worktree": str(wt),
                          "agent": "codex"}}, "order": ["q1"]}
    rd = ui.Reader(Paths(tmp_path / "hub"))
    pc = ui._queue_pieces(rd, tmp_path, q, {}, {}, time.time())[0]
    b = pc["ctl"][0]
    assert b["label"] == "b_q_merge" and b["argv"][:4] == ["ccx", "q", "accept", "q1"] and b["style"] == "primary"
    assert b["run"] and not b["spends"] and b["bg"] and pagebuttons._op(b["argv"]) == "long"
    q["items"]["q1"]["merged"] = "abc"                               # merged: nothing more to press
    assert not ui._queue_pieces(rd, tmp_path, q, {}, {}, time.time())[0]["ctl"]
    q["items"]["q1"].pop("merged")
    wt.rmdir()                                                       # worktree gone: no button that can only fail
    assert not ui._queue_pieces(rd, tmp_path, q, {}, {}, time.time())[0]["ctl"]
    assert wq.children(q, "q1") == []


def test_cli_demo_says_what_to_open_next(tmp_path):
    out = tmp_path / "demo.html"
    r = subprocess.run([sys.executable, str(REPO / "ccx.py"), "demo", "--dir", str(tmp_path / "d"), "--export", str(out)],
                       capture_output=True, text=True, encoding="utf-8", timeout=180, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert f"next: open {out}" in r.stderr
    assert json.loads(r.stdout)["snapshot"] == str(out)              # stdout stays the JSON


def test_demo_receipts_stay_visible_at_the_start_of_a_month(tmp_path, monkeypatch):
    from ccx import ledger
    from ccx.tokenflow import Flow

    now = time.mktime((2026, 11, 1, 0, 30, 0, 0, 0, -1))
    base = tmp_path / "demo"
    p = demo.build(base, now=now)
    for key, value in demo.env(base).items():
        monkeypatch.setenv(key, value)
    rows = ledger.rows(p)
    data = Flow(p).tokens(rows, now=now)
    runs = {r["run_id"]: r for task in data["tasks"] for r in task["runs"]}
    assert runs["demo-r-ok"]["requests"] == 5
    assert runs["demo-q2"]["children"]
    assert sum(not r.get("type") and r.get("run_id", "").startswith("demo-m") for r in rows) == 36
