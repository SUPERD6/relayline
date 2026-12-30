"""The workbench page's own words (experimental), as a person sees them: the real workbench.js in node with a small
stand-in for the DOM, clicked through. The server's answers are the real ones from isolated synthetic records."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ccx import board, cli, ledger, queue, ui
from ccx.workbench_actions import Invalid
from test_workbench import _find, _job, _run, clerk, desk  # noqa: F401 — desk and clerk are fixtures

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

STATIC = Path(ui.__file__).resolve().parent / "ui_static"

# Only what workbench.js touches. `steps` is the test's clicks, run after the first load; its result is printed.
PAGE = r"""
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
class El {
  constructor(tag) {
    Object.assign(this, {tag, kids:[], own:"", id:"", value:"", hidden:false, open:false, dataset:{}});
    const set = new Set();
    this.classList = {add:x => set.add(x), remove:(...x) => x.forEach(v => set.delete(v)), contains:x => set.has(x),
                      toggle:(x, on) => (on ?? !set.has(x)) ? set.add(x) : set.delete(x)};
  }
  get textContent() { return this.own + this.kids.map(k => k instanceof El ? k.textContent : String(k)).join(""); }
  set textContent(v) { this.own = String(v); this.kids = []; }
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.own = ""; this.kids = k; }
  *all() { for (const k of this.kids) if (k instanceof El) { yield k; yield* k.all(); } }
  setAttribute() {} focus() {} setSelectionRange() {} addEventListener() {}
  querySelector() { return null; }
  showModal() { this.open = true; }
  close() { this.open = false; this.onclose?.(); }
}
const fixed = new Map(input.ids.map(id => [id, new El("div")]));
const find = id => fixed.get(id) || [...fixed.values()].flatMap(e => [...e.all()]).find(e => e.id === id) || null;
const made = () => [...fixed.values()].flatMap(e => [...e.all()]);
const store = {"ccx-lang":"zh"};
const storage = {getItem:k => store[k] ?? null, setItem:(k, v) => { store[k] = v; }};
const reply = ([status, body]) => ({ok:status < 300, json:async () => body});
const sandbox = {
  window:{localStorage:storage, sessionStorage:storage}, location:{hash:"#k=t", pathname:"/workbench", search:""},
  history:{replaceState() {}}, navigator:{language:"zh-CN"}, matchMedia:() => ({matches:false}),
  document:{getElementById:find, documentElement:new El("html"), body:new El("body"), hidden:false,
            createElement:t => new El(t), createElementNS:(_, t) => new El(t), addEventListener() {},
            querySelectorAll:() => [], querySelector:() => null},
  setInterval:() => 0, setTimeout:() => 0, clearTimeout() {},
  fetch:async path => {
    if (path.startsWith("/api/alive")) return reply([200, {}]);
    if (path === "/api/workbench") return reply([200, input.index]);
    const post = path.match(/^\/api\/workbench\/(prepare|confirm)$/);
    return reply(post ? input[post[1]].shift() : [200, input.details[path.split("/").pop()]]);
  }
};
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise(setImmediate); };
const $ = find;
const click = async e => { await e.onclick({currentTarget:e}); await settle(); };
const open = key => click(made().find(e => e.dataset.key === key));
const preview = verb => click(made().find(e => e.dataset.action === "preview" && e.dataset.verb === verb));
const type = text => { $("draft").value = text; $("draft").oninput(); };
const said = () => $("draftError").textContent;
vm.runInNewContext(input.script, sandbox);
settle().then(async () => {
  const run = new Function("$", "click", "open", "preview", "type", "said",
                           "return (async () => {" + input.steps + "})()");
  console.log(JSON.stringify(await run($, click, open, preview, type, said)));
}).catch(e => { console.error(e.stack); process.exit(1); });
"""


def _records(work):
    """What the page is served: the index and each entry's detail, as they are now."""
    index = work.snapshot()
    return {"index": index, "details": {r["key"]: work.detail(r["key"]) for r in index["tasks"]}}


def _page(records, steps, prepare=(), confirm=()):
    html = (STATIC / "workbench.html").read_text("utf-8")
    given = {"script": (STATIC / "workbench.js").read_text("utf-8"), "ids": re.findall(r'\bid="([\w-]+)"', html),
             **records, "prepare": list(prepare), "confirm": list(confirm), "steps": steps}
    out = subprocess.run([shutil.which("node"), "-e", PAGE], input=json.dumps(given), capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_review_buttons_follow_the_evidence_without_adding_permissions(tmp_path, desk, clerk):
    root = tmp_path / "work"
    for rid, check, mode in (("passed", {"passed": True}, "read"), ("missing", None, "write"), ("failed", {"passed": False}, "read"),
                             ("unknown", {"stopped": True}, "read"), ("answer", None, "read")):
        _run(desk.p, root, rid, check=check, mode=mode)
    rows = [_find(desk, run_id=rid) for rid in ("passed", "failed", "unknown", "answer", "missing")]
    out = _page(_records(desk), f"""
        const buttons = [];
        for (const key of {json.dumps([r["key"] for r in rows])}) {{
          await open(key);
          buttons.push([...$("decision").all()].filter(b=>b.dataset.verb).map(b=>[b.dataset.verb,b.className || "",b.textContent]));
        }}
        type("Inspected the result"); await preview("accept");
        return [buttons, $("commit").textContent];""", prepare=[[200, clerk.prepare(_job(rows[-1], text="Inspected the result"))]])
    yes = ["accept", "primary", "预览验收"]
    back = ["reject", "primary", "预览退回"]
    no = ["reject", "reject", "预览退回"]
    assert out == [[[yes, no], [back], [back], [yes, no],          # an answer changed no files: accepting it is no exception
                    [back, ["accept", "", "预览例外验收"]]], "确认例外验收"]


@pytest.mark.skipif(not shutil.which("git"), reason="the file comparison needs git")
def test_accepting_an_answer_asks_for_a_note_and_is_no_exception(tmp_path, desk, clerk):
    root = tmp_path / "work"
    _run(desk.p, root, "answer")
    row = _find(desk, run_id="answer")
    preview = clerk.prepare(_job(row))
    assert preview["note_why"] == "unverified"
    out = _page(_records(desk), f"""
        await open("{row['key']}"); type("read the result"); await preview("accept");
        return [$("confirmTitle").textContent, $("commit").textContent, [...$("preview").all()].map(n=>n.textContent).join(" ")];""",
                prepare=[[200, preview]])
    assert out[:2] == ["确认验收", "确认验收"] and "没有跑检查。请写一句你看过什么。" in out[2] and "例外" not in out[2]


def test_changed_version_marks_the_accept_confirmation_as_an_exception(tmp_path, desk, clerk):
    from test_workbench import _git
    from ccx import workspace

    root = tmp_path / "work"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "a.txt").write_text("checked", encoding="utf-8")
    _git(root, "add", "--", "a.txt")
    _git(root, "commit", "-qm", "checked")
    _run(desk.p, root, mode="write", check={"passed": True}, review={"verdict": "pass"},
         checked_tree=workspace.full_tree(root))
    (root / "a.txt").write_text("changed", encoding="utf-8")
    row = _find(desk, run_id="receipt")
    preview = clerk.prepare(_job(row))
    assert preview["version"] == "changed"
    out = _page(_records(desk), f"""
        await open("{row['key']}"); type("read the result"); await preview("accept");
        return [$("confirmTitle").textContent, $("commit").textContent, $("commit").className];""", prepare=[[200, preview]])
    assert out == ["确认例外验收", "确认例外验收", ""]


def test_a_preview_without_words_names_the_box_to_fill(tmp_path, desk, clerk):
    root = tmp_path / "work"
    _run(desk.p, root, check={"passed": False})
    board.post(root, "codex:aa", "all", "@person which file?", "topic")
    returned, asked = _find(desk, run_id="receipt"), _find(desk, source="message")
    errors = []
    for job in (_job(returned, "reject", ""), _job(asked, "reply", "")):
        with pytest.raises(Invalid) as e:
            clerk.prepare(job)
        errors.append([400, {"error": e.value.code}])
    out = _page(_records(desk), f"""
        const seen = [];
        for (const [key, verb] of [["{returned['key']}", "reject"], ["{asked['key']}", "reply"]]) {{
          await open(key); await preview(verb); seen.push(said());
          await click($("language")); seen.push(said());
          await click($("language"));
        }}
        return seen;""", prepare=errors)
    assert out == ["请先在说明里写要改什么。", "Write what should change in the Note box first.",
                   "请先写回复内容。", "Write your reply first."]


def test_the_reason_why_nothing_can_be_written_is_shown_as_it_is(tmp_path, desk, clerk):
    _run(desk.p, tmp_path / "work", check={"passed": True})
    row = _find(desk, run_id="receipt")
    out = _page(_records(desk), f"""
        await open("{row['key']}"); await preview("reject"); return said();""",
                prepare=[[409, {"error": "nothing was done: /drive/hub is not there", "away": True}]])
    assert out == "nothing was done: /drive/hub is not there"


@pytest.mark.parametrize("note", ["", "looked at the page"])
def test_the_dialog_speaks_of_a_note_only_when_there_is_one(tmp_path, desk, clerk, note):
    _run(desk.p, tmp_path / "work", check={"passed": True})
    row = _find(desk, run_id="receipt")
    preview = clerk.prepare(_job(row, text=note))
    out = _page(_records(desk), f"""
        await open("{row['key']}"); type({json.dumps(note)}); await preview("accept");
        return $("preview").textContent;""", prepare=[[200, preview]])
    assert "这条命令这里不会运行" in out and "确认在 2 分钟内有效" in out
    assert ("要另外写" in out) is bool(note)


def _usage_texts(desk):
    row = _find(desk, run_id="receipt")
    return _page(_records(desk), f"""
        await open("{row['key']}");
        await click([...$("detail").all()].find(e => e.dataset.tab === "usage"));
        return [...$("detail").all()].filter(e => e.tag === "div" && e.kids.length === 2).map(e => e.textContent);""")


def test_a_part_of_the_usage_is_called_at_least(tmp_path, desk):
    """#2084, for the run and for the attempt."""
    read = {"agent": "codex", "started_at": 1, "seconds": 2, "ae_usd": .02, "usage": {"input_tokens": 1500, "output_tokens": 10}}
    rec = _run(desk.p, tmp_path / "work")
    unseen = {"usage_partial": True, "ae_usd": 0, "usage": {"input_tokens": 0, "output_tokens": 0}}
    for more, tokens, cost in (({"usage_partial": True}, "至少 1,510", "至少 $0.02"), ({}, "1,510", "$0.02"), (unseen, "未知", "未知")):
        ledger.write_record(desk.p.runs / "receipt", {**rec, "attempts": [{**read, **more}]})
        texts = _usage_texts(desk)
        assert "执行耗时2 s" in texts
        assert "Tokens" + tokens in texts and "API 等价费用" + cost in texts, texts
        assert any(x.startswith("Codex") and x.endswith("2 s" if more is unseen else " · " + cost) for x in texts), texts


@pytest.mark.parametrize("state,times,tokens,cost,elapsed", [
    ("running", [3], "至少 25", "至少 $0.25", "至少 3 s"),
    ("running", [0], "至少 25", "至少 $0.25", "至少 0 s"),
    ("finished", [3, None], "50", "$0.5", "至少 3 s"),
    ("finished", [0, None], "50", "$0.5", "至少 0 s"),
    ("finished", [None], "25", "$0.25", "未知"),
    ("finished", [0], "25", "$0.25", "0 s"),
])
def test_running_usage_and_missing_times_are_lower_bounds(tmp_path, desk, state, times, tokens, cost, elapsed):
    """#2099: only the run omits the attempt in flight. An unknown duration does not change a known price."""
    read = {"agent": "codex", "ae_usd": .25, "usage": {"input_tokens": 20, "output_tokens": 5}}
    attempts = [{**read, "seconds": s} if s is not None else {**read, "recovered": True, "seconds": 0, "seconds_unknown": True}
                for s in times]
    _run(desk.p, tmp_path / "work", state=state, attempts=attempts)
    texts = _usage_texts(desk)
    assert "Tokens" + tokens in texts and "API 等价费用" + cost in texts and "执行耗时" + elapsed in texts, texts
    if state == "running":
        assert f"Codex{times[0]} s · $0.25" in texts
    if None in times:
        assert "Codex耗时未知 · $0.25" in texts


def test_the_receipt_follows_the_language(tmp_path, desk, clerk):
    _run(desk.p, tmp_path / "work", check={"passed": True})
    row = _find(desk, run_id="receipt")
    preview = clerk.prepare(_job(row, text=""))
    before = _records(desk)                      # as they were before the write: the preview button is still there
    receipt = clerk.confirm({"nonce": preview["nonce"]})
    shown = _page(before, f"""
        await open("{row['key']}"); await preview("accept"); await click($("commit"));
        const seen = [said(), $("toast").hidden];
        await click($("language")); seen.push(said(), $("toast").hidden);
        await click($("language")); seen.push(said());
        return seen;""", prepare=[[200, preview]], confirm=[[200, receipt]])
    assert shown == ["已记下验收（运行 receipt）。", False, "Accepted (run receipt).", True, "已记下验收（运行 receipt）。"]


def test_a_finished_piece_with_no_merge_on_record_says_so_and_how_to_land_it(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, check={"passed": True})
    queue.add(root, "piece", "brief")

    def said():
        key = _find(desk, run_id="receipt")["key"]
        return _page(_records(desk), f"""
            await open("{key}"); const zh = $("detail").textContent;
            await click($("language")); return [zh, $("detail").textContent];""")

    piece = {"status": "done", "run": "receipt", "worktree": "its-own"}
    queue.update(root, "q1", **piece)
    zh, en = said()
    land = f"ccx q accept q1 --cwd {ui._q(str(root))}"            # other projects on this page have a q1 too
    assert "所以不能在这里验收" in zh and land in zh and "cannot be accepted here" in en and land in en
    queue.update(root, "q1", status="unverified")
    zh, en = said()
    assert zh.index("验证不完整") < zh.index(land) and "做完了" not in zh
    assert en.index("Verification is incomplete") < en.index(land) and "This piece is finished" not in en
    queue.update(root, "q1", status="done", merged="abc123")
    assert not any("ccx q accept" in x for x in said())
    queue.update(root, "q1", merged=None, status="failed")         # `q accept` would refuse it
    assert not any("ccx q accept" in x for x in said())


def test_a_piece_you_accepted_that_still_waits_for_its_merge_does_not_ask_for_a_verdict_again(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, label="q:q1", check={"passed": True})
    queue.add(root, "piece", "brief")
    (tmp_path / "its-own").mkdir()
    queue.update(root, "q1", status="unverified", run="receipt", worktree=str(tmp_path / "its-own"))
    assert cli.main(["q", "done", "q1", "--ok", "1", "--note", "read it", "--cwd", str(root)]) == 0
    row = _find(desk, run_id="receipt")
    assert row["status"] == "blocked"
    zh = _page(_records(desk), f"""await open("{row['key']}"); return $("detail").textContent;""")
    assert "你已经验收，但没有合并记录" in zh and "收下" not in zh and "ccx q accept q1 --cwd" in zh


def test_a_question_is_shown_with_the_command_that_answers_it(tmp_path, desk):
    root = tmp_path / "work"
    _run(desk.p, root, "asker", ok=False, result={"status": "blocked", "summary": "x", "open_questions": ["Which <b>zone</b>?"]})
    queue.add(root, "piece", "brief")
    queue.update(root, "q1", status="failed", questions=[{"id": "q1.1", "question": "Keep the old one?", "options": ["yes", "no"]}])
    run, piece = _find(desk, run_id="asker")["key"], _find(desk, queue_id="q1")["key"]
    zh, other, en = _page(_records(desk), f"""
        await open("{run}"); const zh = $("detail").textContent;
        await open("{piece}"); const other = $("detail").textContent;
        await open("{run}"); await click($("language")); return [zh, other, $("detail").textContent];""")
    assert "它停下来问：Which <b>zone</b>?" in zh and 'ccx resume asker --brief-file FILE' in zh and "It stopped to ask: Which <b>zone</b>?" in en
    assert "把 FILE 换成" in zh and "写进引号里" in other
    assert "Keep the old one?" in other and 'decide q1.1 --answer "..."' in other


def test_an_accept_says_what_is_not_updated_yet(tmp_path, desk, clerk, monkeypatch):
    """#1629: accepted and written; what waits on it could not be updated, and the person need not confirm again."""
    root = tmp_path / "work"
    _run(desk.p, root, "receipt", label="q:q1")
    queue.add(root, "piece", "brief")
    queue.update(root, "q1", status="unverified", run="receipt")
    row = _find(desk, run_id="receipt")
    preview, records = clerk.prepare(_job(row)), _records(desk)

    def busy(*_, **__):
        raise RuntimeError("queue lock still busy")
    monkeypatch.setattr(queue, "close_parents", busy)
    out = _page(records, f"""
        await open("{row['key']}"); type("read the result"); await preview("accept"); await click($("commit"));
        return $("toast").textContent;""",
                prepare=[[200, preview]], confirm=[[200, clerk.confirm({"nonce": preview["nonce"]})]])
    assert "已记下验收" in out and "queue lock still busy" in out and "下次 ccx q run 会补上" in out
