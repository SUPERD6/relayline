"""#1423: the panel area of `ccx ui` starts, reads and says "still open" by itself. The real shell.js and quota.js run
in node with a small stand-in for the page and a clock the test turns; the last tests use a real browser."""
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from ccx import config, ui
from test_ui_runs import HeadlessBrowser

STATIC = Path(ui.__file__).resolve().parent / "ui_static"

PAGE = r"""
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
class El {
  constructor(tag) {
    Object.assign(this, {tagName:tag.toUpperCase(), kids:[], dataset:{}, style:{}, hidden:false, on:{}, up:null});
  }
  get childNodes() { return this.kids; }
  get textContent() { return this.kids.map(k => !(k instanceof El) ? String(k) : k.hidden ? "" : k.textContent).join(""); }
  set textContent(v) { this.kids = String(v) ? [String(v)] : []; }
  append(...k) { for (const x of k) { if (x instanceof El) x.up = this; this.kids.push(x); } }
  replaceChildren(...k) { this.kids = []; this.append(...k); }
  replaceWith(x) { x.up = this.up; this.up.kids[this.up.kids.indexOf(this)] = x; }
  remove() { if (this.up) this.up.kids = this.up.kids.filter(x => x !== this); }
  addEventListener(n, f) { this.on[n] = f; }
  setAttribute(n, v) { this[n] = v; }
  focus() { document.activeElement = this; }
  *all() { yield this; for (const k of this.kids) if (k instanceof El) yield* k.all(); }
}
const area = new El("section"), box = new El("div"), body = new El("body"), html = new El("html");
box.dataset.panel = "quota"; area.append(box);
let now = 1e12, seq = 0; const timers = new Map(), asked = [], on = {}, watch = [];
const setTimeout_ = (f, ms) => { timers.set(++seq, {at:now + (ms || 0), f}); return seq; };
const settle = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };
async function pass(ms) {
  const end = now + ms;
  for (;;) {
    await settle();
    const next = [...timers].filter(([, x]) => x.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
    if (!next) break;
    timers.delete(next[0]); now = Math.max(now, next[1].at); next[1].f();
  }
  now = end; await settle();
}
const page = {answers:{}};
const good = (data, more) => ({ok:true, panel:"quota", schema:1, state:"ok", stale:false, as_of:now / 1000, data, ...more});
const row = {vendor:"codex", window:"primary", minutes:10080, resets_at:null, read_at:null, skipped:0};
const rows = used => ({rows:[{...row, used}], sources:{codex:"ok"}});
function fetch(path, opts = {}) {
  asked.push({path, at:now, method:opts.method || "GET"});
  const a = page.answers[path.split("?")[0]];
  const v = typeof a === "function" ? a() : a;
  return new Promise((ok, no) => {
    if (v === "hang") {
      opts.signal?.addEventListener("abort", () => no(Object.assign(new Error("x"), {name:"AbortError"}))); return;
    }
    if (v === undefined) { no(new Error("down")); return; }
    const status = page.status || 200;
    ok({ok:status === 200, status, json:async () => JSON.parse(JSON.stringify(v))});
  });
}
const document = {documentElement:html, body, hidden:false, createElement:t => new El(t),
  getElementById:id => id === "panels" ? area : null, addEventListener:(n, f) => { on[n] = f; },
  querySelectorAll:() => [box], querySelector:q => q.startsWith('#panels') && q.includes('"quota"') ? box : null};
const location = {hash:"#k=tok", pathname:"/"}, store = {"ccx-lang":"en"};
class FakeDate extends Date { static now() { return now; } }
const sandbox = {document, location, navigator:{language:"en"}, fetch, AbortController, Promise, console,
  setTimeout:setTimeout_, clearTimeout:id => timers.delete(id), Date:FakeDate,
  localStorage:{getItem:k => store[k] ?? null}, sessionStorage:{getItem:() => null},
  addEventListener:(n, f) => { on[n] = f; },
  MutationObserver:class { constructor(f) { watch.push(f); } observe() {} }};
sandbox.window = sandbox; vm.createContext(sandbox);
page.answers["/strings.json"] = input.strings; page.answers["/api/alive"] = {ok:true};
const load = name => vm.runInContext(input.files[name], sandbox);
const text = () => box.textContent, count = p => asked.filter(x => x.path.startsWith(p)).length;
const button = () => [...box.all()].find(x => x.tagName === "BUTTON"), window = sandbox;
const out = {};
(async () => { STEPS; process.stdout.write(JSON.stringify(out)); })().catch(e => { console.error(e); process.exit(1); });
"""


def run(steps: str) -> dict:
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing: the page's tests must run in CI")
        pytest.skip("needs node")
    given = {"strings": json.loads((STATIC / "strings.json").read_text(encoding="utf-8")),
             "files": {f.stem: f.read_text(encoding="utf-8") for f in (STATIC / "panels").glob("*.js")}}
    r = subprocess.run([node, "-e", PAGE.replace("STEPS", steps)], input=json.dumps(given), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_panel_and_the_heartbeat_go_on_without_the_old_request():
    """Nothing here answers /api/data: the shell never asks for it."""
    out = run("""
      page.answers["/api/panel/quota"] = () => good(rows(0.42));
      load("shell"); load("quota"); await pass(65000); out.text = text();
      out.beats = count("/api/alive"); out.reads = count("/api/panel/quota"); out.old = count("/api/data");""")
    assert "Codex · 7 days" in out["text"] and "42%" in out["text"] and "updated just now" in out["text"]
    assert out["beats"] >= 6 and out["reads"] == 3 and out["old"] == 0


def test_a_failure_keeps_what_was_shown_says_why_and_recovers():
    out = run("""
      page.answers["/api/panel/quota"] = () => good(rows(0.42));
      load("shell"); load("quota"); await pass(1000);
      const failed = {ok:false, panel:"quota", schema:1, state:"read_error", why_code:"read_error"};
      page.answers["/api/panel/quota"] = failed;
      await pass(120000); out.failed = text();
      page.answers["/api/panel/quota"] = "hang"; button().on.click(); await pass(15000); out.hangs = text();
      page.answers["/api/panel/quota"] = undefined; button().on.click(); await pass(1000); out.down = text();
      page.answers["/api/panel/quota"] = {panel:"other"}; button().on.click(); await pass(1000); out.shape = text();
      page.answers["/api/panel/quota"] = () => good(rows(0.5)); button().on.click(); await pass(1000); out.back = text();""")
    for key, why in (("failed", "an error while reading the files"), ("hangs", "reading takes too long"),
                     ("down", "ccx does not answer"), ("shape", "wrong shape")):
        assert "42%" in out[key] and why in out[key] and "Retry" in out[key], (key, out[key])
    assert "2 min ago" in out["failed"]
    assert "50%" in out["back"] and "Retry" not in out["back"]


def test_failures_are_asked_about_less_and_less_often():
    out = run("""
      page.answers["/api/panel/quota"] = undefined; load("shell"); load("quota"); await pass(3600000);
      const at = asked.filter(x => x.path.startsWith("/api/panel")).map(x => x.at);
      out.gaps = at.slice(1).map((x, i) => Math.round((x - at[i]) / 1000));""")
    assert out["gaps"][:5] == [30, 60, 120, 240, 300] and set(out["gaps"][5:]) == {300}


def test_http_errors_older_snapshots_and_invalid_data_never_replace_a_reading():
    out = run("""
      const path = "/api/panel/quota"; page.answers[path] = good(rows(.42));
      load("shell"); load("quota"); await pass(1000);
      out.bad = [];
      for (const [status, reply] of [
        [500, good(rows(.97))], [200, good(rows(.21), {as_of:now / 1000 - 7200})],
        [200, good(rows(.97), {schema:99})], [200, good(rows(.97), {state:"read_error", ok:false})],
        [200, good({rows:[], sources:{codex:"ok"}})], [200, good(rows("wrong"))],
        [200, good(rows(.97), {as_of:"x"})], [200, good(rows(.97), {state:"unknown"})],
        [200, good({rows:[{...row, used:.97, window:"/fake/private"}], sources:{codex:"ok"}})]
      ]) {
        page.status=status; page.answers[path]=reply; button().on.click(); await pass(1000); out.bad.push(text());
      }
      page.answers[path]=good(rows(.78)); button().on.click(); await pass(1000); out.fixed=text();""")
    for bad in out["bad"]:
        assert "42%" in bad and "Retry" in bad and "private" not in bad, bad
    assert "78%" in out["fixed"] and "Retry" not in out["fixed"]


def test_untrusted_error_codes_are_not_status_text():
    out = run("""
      page.answers["/api/panel/quota"] = good(null, {ok:false, state:"read_error", why_code:"/fake/private"});
      load("shell"); load("quota"); await pass(1000); out.en = text();
      html.lang = "zh-CN"; watch[0](); out.zh = text();""")
    assert "private" not in str(out) and "Retry" in out["en"] and "重试" in out["zh"]


def test_reused_snapshot_keeps_the_values_but_reports_new_source_health():
    out = run("""
      const path="/api/panel/quota", initial=good(rows(.42));
      page.answers[path]=initial; load("shell"); load("quota"); await pass(1000);
      page.answers[path]={...initial, state:"read_error", ok:false, why_code:"read_error", stale:true,
        data:{...rows(.97), sources:{codex:"unreadable"}}};
      await pass(30000); out.stale=text();
      page.answers[path]=good(rows(null),{state:"unknown"}); button().on.click(); await pass(1000); out.now=text();""")
    assert "42%" in out["stale"] and "97%" not in out["stale"] and "could not be read" in out["stale"]
    assert "42%" not in out["now"] and "no reading" in out["now"] and "Retry" not in out["now"]


def test_repeated_failures_before_the_first_snapshot_show_the_current_source():
    out = run("""
      const path = "/api/panel/quota";
      const failed = (codex, claude) => good({rows:["codex", "claude"].map(vendor =>
        ({...row, vendor, window:null, used:null, minutes:null})), sources:{codex,claude}},
        {ok:false, state:"read_error", why_code:"read_error", as_of:null});
      page.answers[path]=failed("unreadable","empty"); load("shell"); load("quota"); await pass(1000);
      out.first=text(); page.answers[path]=failed("empty","unreadable"); await pass(30000);
      out.second=text(); html.lang="zh-CN"; watch[0](); out.zh=text();""")
    assert "Codex: its quota files could not be read" in out["first"]
    assert "Claude: its quota files could not be read" in out["second"]
    assert "Codex: its quota files could not be read" not in out["second"]
    assert "Claude：额度文件读不了" in out["zh"] and "Codex：额度文件读不了" not in out["zh"]


def test_first_read_eventually_reports_a_timeout_and_slows_down():
    out = run("""
      const path = "/api/panel/quota";
      page.answers[path] = good(null, {ok:false, state:"loading", why_code:"timeout", as_of:null});
      load("shell"); load("quota"); await pass(600000); out.busy=text(); out.reads=count(path);
      page.answers[path]=good(rows(.37)); button().on.click(); await pass(1000); out.back=text();""")
    assert "reading takes too long" in out["busy"] and "Retry" in out["busy"] and out["reads"] < 20
    assert "37%" in out["back"] and "Retry" not in out["back"]


def test_unanswered_panel_script_has_a_deadline_and_retries_release_scripts():
    out = run("""
      load("shell"); await pass(15000); out.busy=text();
      for(let i=0;i<20;i++) {
        button().on.click(); const s=body.kids.at(-1); on.error({target:s});
      }
      out.left=body.kids.length; page.answers["/api/panel/quota"]=good(rows(.31));
      button().on.click(); load("quota"); await pass(1000); out.back=text();""")
    assert "script did not load" in out["busy"] and "Retry" in out["busy"] and out["left"] == 0
    assert "31%" in out["back"] and "Retry" not in out["back"]


def test_panel_may_arrive_before_the_nonblocking_shell():
    out = run("""
      page.answers["/api/panel/quota"]=good(rows(.31)); store["ccx-lang"]="zh";
      load("quota"); load("shell"); await pass(1000); out.text=text(); out.lang=html.lang;""")
    assert "31%" in out["text"] and out["lang"] == "zh-CN"


def test_source_and_config_warnings_reach_status_in_both_languages():
    out = run("""
      page.answers["/api/panel/quota"]=good({rows:[{...row, vendor:"claude", window:"constructor",
        used:.31, minutes:null}], sources:{claude:"partial"}}, {config_stale:true});
      load("shell"); load("quota"); await pass(1000);
      const spoken = () => [...box.all()].filter(x => x.role === "status").map(x=>x.textContent).join(" ");
      out.en=spoken(); out.text=text(); html.lang="zh-CN"; watch[0](); out.zh=spoken();""")
    assert "constructor" in out["text"] and "function " not in out["text"]
    assert "config file cannot be read" in out["en"] and "some files could not be read" in out["en"]
    assert "配置文件读不了" in out["zh"] and "有些文件读不了" in out["zh"]


def test_old_data_and_a_broken_config_are_said():
    out = run("""
      const old = {stale:true, as_of:now / 1000 - 7200, config_stale:true};
      page.answers["/api/panel/quota"] = () => good(rows(0.42), old);
      load("shell"); load("quota"); await pass(1000); out.text = text();""")
    assert "no newer data, shown as of 2 h ago" in out["text"] and "config file cannot be read" in out["text"]


def test_the_first_read_is_asked_for_again_soon():
    out = run("""
      const loading = {ok:false, panel:"quota", schema:1, state:"loading", why_code:"timeout", as_of:null, data:null};
      let n = 0; page.answers["/api/panel/quota"] = () => ++n < 3 ? loading : good(rows(0.1));
      load("shell"); load("quota"); await pass(1000); out.first = text(); await pass(4000); out.then = text();""")
    assert "reading…" in out["first"] and "Retry" not in out["first"] and "10%" in out["then"]


def test_a_panel_script_that_is_missing_takes_only_its_cell_and_can_be_retried():
    out = run("""
      page.answers["/api/panel/quota"] = () => good(rows(0.42)); load("shell");
      const s = new El("script"); s.dataset.panel = "quota"; on.error({target:s}); out.missing = text();
      button().on.click(); out.again = body.kids[0].src; load("quota"); on.load({target:body.kids[0]});
      await pass(20000); out.text = text(); out.beats = count("/api/alive");""")
    assert "script did not load" in out["missing"] and out["again"] == "/panels/quota.js"
    assert "42%" in out["text"] and "Retry" not in out["text"] and out["beats"] >= 2


def test_a_panel_that_cannot_draw_keeps_its_last_picture():
    out = run("""
      page.answers["/api/panel/quota"] = () => good(rows(0.42)); load("shell"); load("quota"); await pass(1000);
      const create = document.createElement;
      document.createElement = tag => { if(tag==="i") throw Error("broken renderer"); return create(tag); };
      page.answers["/api/panel/quota"] = () => good(rows(.97)); await pass(31000); out.text = text();
      out.beats = count("/api/alive");""")
    assert "42%" in out["text"] and "could not be drawn" in out["text"] and out["beats"] >= 3


def test_what_cannot_be_drawn_neither_renews_the_age_nor_blocks_the_language():
    out = run("""
      const read = {rows:[{...row, used:0.42, read_at:now / 1000 - 120}], sources:{codex:"ok"}};
      page.answers["/api/panel/quota"] = () => good(read); load("shell"); load("quota"); await pass(1000);
      page.answers["/api/panel/quota"] = () => good({rows:null}); await pass(400000); out.text = text();
      html.lang = "zh-CN"; watch[0](); out.zh = text();
      page.answers["/api/panel/quota"] = () => good(rows(0.5)); await pass(300000); out.back = text();""")
    assert "shown as of 6 min ago" in out["text"] and "42%" in out["text"] and "read 8 min ago" in out["text"]
    assert "Codex · 7 天42%" in out["zh"] and "50%" in out["back"]


def test_an_odd_time_in_the_answer_does_not_end_the_reading():
    out = run("""
      page.answers["/api/panel/quota"] = () => good(rows(.42));
      load("shell"); load("quota"); await pass(1000);
      for (const odd of [{toString:null}, "x", true]) {
        page.answers["/api/panel/quota"] = () => good(rows(0.89), {as_of:odd});
        button().on.click(); await pass(1000); out.odd = text();
      }
      page.answers["/api/panel/quota"] = () => good(rows(0.5)); button().on.click(); await pass(1000); out.back = text();""")
    assert "42%" in out["odd"] and "50%" in out["back"] and "updated just now" in out["back"]


def test_the_retry_button_keeps_the_focus_and_only_failures_are_announced():
    out = run("""
      page.answers["/api/panel/quota"] = undefined; load("shell"); load("quota"); await pass(1000);
      const b = button(); b.focus(); b.on.click(); await pass(70000);
      out.same = button() === b && document.activeElement === b;
      const said = [...box.all()].find(x => x.role === "status"); out.said = said.textContent;
      page.answers["/api/panel/quota"] = () => good(rows(0.5)); b.on.click(); await pass(1000);
      out.then = document.activeElement.textContent; out.quiet = said.textContent; out.hidden = b.hidden;
      out.named = box.role === "region" && [...box.all()].find(x => x.id && x.id === box["aria-labelledby"])?.textContent;""")
    assert out["same"] and "ccx does not answer" in out["said"]
    assert out["then"] == "Quota" and out["quiet"] == "" and out["hidden"] and out["named"] == "Quota"


def test_only_a_shown_home_page_reads():
    out = run("""
      page.answers["/api/panel/quota"] = () => good(rows(0.42)); load("shell"); load("quota"); await pass(1000);
      document.hidden = true; await pass(300000); out.hidden = count("/api/panel"); out.beat = asked.at(-1).path;
      document.hidden = false; on.visibilitychange(); await pass(1000); out.shown = count("/api/panel");
      location.hash = "#/runs"; on.hashchange(); await pass(300000);
      out.runs = count("/api/panel"); out.area = area.hidden;
      location.hash = "#/"; on.hashchange(); await pass(1000); out.home = count("/api/panel"); out.back = area.hidden;""")
    assert out["hidden"] <= 2 and out["beat"] == "/api/alive?hidden=1"
    assert out["shown"] == out["hidden"] + 1 and out["runs"] == out["shown"] and out["area"] is True
    assert out["home"] == out["runs"] + 1 and out["back"] is False


def test_both_languages_and_the_few_words_without_the_strings_file():
    out = run("""
      page.answers["/api/panel/quota"] = () => good({rows:[
        {...row, minutes:300, used:0.42, resets_at:now / 1000 + 3600, read_at:now / 1000 - 600, skipped:2},
        {...row, vendor:"claude", window:"seven_day", minutes:null, used:null}],
        sources:{codex:"partial", claude:"unreadable", gemini:"empty"}});
      load("shell"); load("quota"); await pass(1000); out.en = text();
      html.lang = "zh-CN"; watch[0](); out.zh = text();""")
    assert "Codex · 5 hours42%" in out["en"] and "read 10 min ago" in out["en"] and "2 bad records skipped" in out["en"]
    assert "Claude · 7 daysno reading" in out["en"] and "Claude: its quota files could not be read" in out["en"]
    assert "Codex: some files could not be read" in out["en"] and "Gemini: no usable reading yet" in out["en"]
    assert "Codex · 5 小时42%" in out["zh"] and "10 分钟前的读数" in out["zh"] and "跳过了 2 条坏记录" in out["zh"]
    for text in out.values():
        assert "[" not in text and "{" not in text, text
    few = run("""
      delete page.answers["/strings.json"]; store["ccx-lang"] = "zh";
      load("shell"); load("quota"); await pass(1000); out.text = text();""")
    assert "这一块暂时读不到：连不上 ccx" in few["text"] and "重试" in few["text"]


def test_a_reading_that_comes_before_the_words_waits_for_them():
    """#2245: the first drawing showed [panel_quota] and [w_7d] until strings.json had come."""
    out = run("""
      let come; const words = new Promise(ok => { come = ok; }), get = sandbox.fetch;
      sandbox.fetch = (path, opts) => path === "/strings.json" ? words.then(() => get(path, opts)) : get(path, opts);
      page.answers["/api/panel/quota"] = () => good(rows(0.42));
      load("shell"); load("quota"); await pass(5000);
      out.early = text(); out.read = count("/api/panel/quota"); out.beats = count("/api/alive");
      come(); await pass(0); out.then = text();""")
    assert out["early"] == "reading…" and out["read"] == 1 and out["beats"] == 1
    assert "Codex · 7 days42%" in out["then"] and "updated just now" in out["then"] and "[" not in out["then"]


def test_words_that_are_very_late_do_not_keep_a_reading_away_and_are_still_used():
    out = run("""
      let come; const words = new Promise(ok => { come = ok; }), get = sandbox.fetch;
      sandbox.fetch = (path, opts) => path === "/strings.json" ? words.then(() => get(path, opts)) : get(path, opts);
      page.answers["/api/panel/quota"] = () => good(rows(0.42));
      load("shell"); load("quota"); await pass(9000); out.early = text(); await pass(2000); out.late = text();
      come(); await pass(0); out.then = text();""")
    assert out["early"] == "reading…" and "42%" in out["late"]
    assert "Codex · 7 days42%" in out["then"] and "[" not in out["then"]


@pytest.fixture
def server():
    srv = ui.UI(config.paths())
    thread = threading.Thread(target=srv.serve)
    thread.start()
    yield srv
    srv.stop()
    thread.join()


def open_page(tmp_path, srv, hash_="", *, storage="writable"):
    browser = HeadlessBrowser(os.environ["CCX_UI_BROWSER"], tmp_path / "profile")
    browser.call("Page.enable")
    if storage == "blocked":
        browser.call("Page.addScriptToEvaluateOnNewDocument", {"source": """
          Object.defineProperty(window, 'sessionStorage', {get() { throw new Error('blocked'); }});
        """})
    if storage in ("read-only", "stale"):
        browser.call("Page.addScriptToEvaluateOnNewDocument", {"source": """
          Object.defineProperty(window, 'sessionStorage', {value:{
            getItem(key) { return key === "ccx-token" ? "obsolete" : null; },
            setItem() { if (READ_ONLY) throw new Error("read only"); }
          }});
        """.replace("READ_ONLY", json.dumps(storage == "read-only"))})
    browser.call("Page.addScriptToEvaluateOnNewDocument", {"source": "localStorage.setItem('ccx-lang', 'en')"})
    browser.call("Page.addScriptToEvaluateOnNewDocument", {"source": """
        window.beats = []; const real = window.fetch;
        window.fetch = (url, opts) => {
          if (opts?.headers?.["X-CCX-Token"] === "obsolete") window.usedOldSession = true;
          if (String(url).includes('/api/alive')) {
            const from = [...new Error().stack.matchAll(/\\/([\\w-]+\\.js)/g)].map(m => m[1]);
            beats.push({who: (opts || {}).method + ' ' + [...new Set(from)].join(), at: performance.now()});
          }
          return real(url, opts);
        };"""})
    browser.call("Page.navigate", {"url": f"http://127.0.0.1:{srv.port}/#k={srv.token}{hash_}"})
    return browser


CELL = "document.querySelector('#panels [data-panel=quota]')"


@pytest.mark.CCX_UI_BROWSER(reason="the current connection must survive either script order and read-only storage")
@pytest.mark.parametrize("storage", ["blocked", "read-only", "stale", "writable"])
@pytest.mark.parametrize("delayed", ["app.js", "panels/shell.js"])
def test_storage_keeps_panel_and_heartbeat_in_either_order(tmp_path, server, monkeypatch, delayed, storage):
    real, release = ui._static, threading.Event()

    def serve(name):
        if name == delayed:
            release.wait(45)
        return real(name)

    monkeypatch.setattr(ui, "_static", serve)
    browser = open_page(tmp_path, server, storage=storage)
    try:
        main = "!!document.querySelector('#main .ui-chat') && !location.hash.includes('k=')"
        panel = CELL + ".textContent.includes('no usable reading yet') && !document.getElementById('panels').hidden"
        browser.wait_for(main if delayed == "panels/shell.js" else panel)
        release.set()
        browser.wait_for(main)
        browser.wait_for("document.readyState === 'complete'")
        browser.wait_for(panel)
        assert browser.evaluate("!window.usedOldSession")
        assert browser.evaluate("!localStorage.getItem('ccx-token')")
        browser.wait_for("beats.some(b => b.who.includes('shell.js'))")
        # A successful panel read alone does not keep this page alive. A later heartbeat must arrive too.
        if delayed == "panels/shell.js":
            first = server.last_beat
            end = time.monotonic() + 45
            while (not first or server.last_beat == first) and time.monotonic() < end:
                first = first or server.last_beat
                time.sleep(0.2)
            assert first and server.last_beat > first
        assert server.last_beat
    finally:
        release.set()
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="check the main page when shell.js is stalled")
def test_main_page_loads_and_heartbeat_continues_while_shell_is_stuck(tmp_path, server, monkeypatch):
    real, release = ui._static, threading.Event()

    def delayed(name):
        if name == "panels/shell.js":
            release.wait(45)
        return real(name)

    monkeypatch.setattr(ui, "_static", delayed)
    browser = open_page(tmp_path, server)
    try:
        browser.wait_for("!!document.querySelector('#main .ui-chat')")
        browser.wait_for(CELL + ".textContent.includes('script did not load')")
        browser.wait_for("beats.length > 0")
        browser.evaluate("location.hash='#/runs/detail'")
        browser.wait_for("document.getElementById('panels').hidden")
        browser.evaluate("location.hash='#/'")
        browser.wait_for("!document.getElementById('panels').hidden")
        release.set()
        browser.wait_for(CELL + ".textContent.includes('no usable reading yet')")
        assert server.last_beat
    finally:
        release.set()
        browser.close()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_in_a_browser_the_panel_shows_while_the_old_request_hangs(tmp_path, server, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(ui, "collect", lambda *a, **k: release.wait(60) and {})
    server.p.state.mkdir(parents=True, exist_ok=True)
    (server.p.state / "quota.jsonl").write_text("{bad\n" + json.dumps(
        {"ts": time.time() - 120, "window": "seven_day", "used": 0.42}) + "\n", encoding="utf-8")
    browser = open_page(tmp_path, server)
    try:
        browser.wait_for(CELL + ".textContent.includes('42%')")
        text = browser.evaluate(CELL + ".textContent")
        assert "Claude · 7 days" in text and "1 bad record skipped" in text and "Codex: no usable reading yet" in text
        assert browser.evaluate("document.getElementById('main').textContent") == "…"       # still waiting
        end = time.monotonic() + 45                         # the timer too, while the old request still hangs
        apart = "beats.length ? beats.at(-1).at - beats[0].at : 0"
        while browser.evaluate(apart) < 8000 and time.monotonic() < end:        # a focus event would come at once
            time.sleep(0.2)
        assert browser.evaluate(apart) >= 8000
        assert browser.evaluate("[...new Set(beats.map(b => b.who))]") == ["POST shell.js"]     # app.js leaves it
        assert server.last_beat
    finally:
        browser.close()
        release.set()


@pytest.mark.CCX_UI_BROWSER(reason="set CCX_UI_BROWSER to a Chromium executable")
def test_in_a_browser_a_broken_panel_script_leaves_the_page_alone(tmp_path, server, monkeypatch):
    real = ui._static
    monkeypatch.setattr(ui, "_static", lambda name: b"this is ( not a script" if name == "panels/quota.js" else real(name))
    browser = open_page(tmp_path, server)
    try:
        browser.wait_for(CELL + ".textContent.includes('script did not load')")
        browser.wait_for("document.querySelector('#main .ui-chat') !== null")
        monkeypatch.setattr(ui, "_static", real)
        browser.evaluate(CELL + ".querySelector('button').click()")
        browser.wait_for(CELL + ".textContent.includes('no usable reading yet')")
        browser.evaluate("location.hash = '#/runs'")
        browser.wait_for("document.getElementById('panels').hidden")
    finally:
        browser.close()
