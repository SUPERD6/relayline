"""聊天框真机试用：真的打开聊天页（看不见的浏览器），贴一张截图，说一句话，看 AI 做出来的东西里有没有只写在图上的字。

    python 试用.py --ccx <relayline 源码> --browser <chrome.exe> --room <空文件夹> --tiers <平时用的 tiers.toml>          只看打算，不开工，不花钱
    同上再加 --yes                                                                                                      真开工，用额度

只在 --room 里建测试项目和单独的 ccx 记录，不碰平时的项目和账本。"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = [("claude", "antigravity", "截图-甲.png", "导出 K7QM"), ("antigravity", "claude", "截图-乙.png", "分享 W4XD")]
NAMES = {"claude": "Claude", "antigravity": "Antigravity", "codex": "Codex"}
PAGE = "<!doctype html>\n<meta charset=\"utf-8\">\n<title>备忘</title>\n<h1>备忘</h1>\n<ul><li>买牛奶</li></ul>\n"
FREE = "document.getElementById('send').getAttribute('aria-disabled')==='false'"


def main() -> int:
    a = argparse.ArgumentParser()
    for x in ("ccx", "browser", "room"):
        a.add_argument("--" + x, required=True)
    a.add_argument("--tiers")
    a.add_argument("--only", choices=[c[0] for c in CASES])
    a.add_argument("--no-review", action="store_true")
    a.add_argument("--minutes", type=float, default=10)
    a.add_argument("--yes", action="store_true")
    a = a.parse_args()
    src, room = Path(a.ccx).resolve(), Path(a.room).resolve()
    sys.path[:0] = [str(src), str(src / "tests")]
    from test_ui_runs import HeadlessBrowser
    env = {**os.environ, "CCX_HUB": str(room / "hub"), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    ccx = [sys.executable, str(src / "ccx.py")]

    def run(*cmd, cwd=None):
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            raise SystemExit(f"没跑通：{' '.join(map(str, cmd))}\n{r.stdout[-800:]}{r.stderr[-800:]}")
        return r.stdout
    if not (room / "hub").exists():
        (room / "hub" / "ccx").mkdir(parents=True)
        if a.tiers:
            shutil.copy(a.tiers, room / "hub" / "ccx" / "tiers.toml")
        run(*ccx, "config", "set", "projects.roots", str(room / "projects"))
        run(*ccx, "config", "set", "run.max_usd", "1")
    bad = 0
    for writer, reviewer, picture, code in CASES:
        if a.only and writer != a.only:
            continue
        project = room / "projects" / f"memo-{writer}-{time.strftime('%H%M%S')}"
        project.mkdir(parents=True)
        (project / "index.html").write_text(PAGE, encoding="utf-8", newline="")
        run("git", "init", "-q", cwd=project)
        run("git", "add", "index.html", cwd=project)
        run("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "first", cwd=project)
        run(*ccx, "projects", "scan")
        out = room / "out" / project.name
        out.mkdir(parents=True)
        srv = subprocess.Popen([*ccx, "ui", "--chat", "--no-open"], cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        b = None
        try:
            url = re.search(r"http://\S+", srv.stdout.readline())[0]
            b = HeadlessBrowser(a.browser, out / "browser")
            b.call("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 860, "deviceScaleFactor": 1, "mobile": False})
            b.call("Page.navigate", {"url": url})
            b.wait_for("!!document.querySelector('#agents li') && !!document.getElementById('project').options.length")
            b.evaluate("localStorage.setItem('ccx-chat-lang','zh');document.documentElement.lang==='zh-CN'||document.getElementById('lang').click()")

            b.evaluate("window.said=[];new MutationObserver(()=>{const x=document.getElementById('toast').textContent;if(x&&said.at(-1)!==x)said.push(x)}).observe(document.getElementById('toast'),{childList:true,characterData:true,subtree:true})")

            def shot(name):
                (out / f"{name}.png").write_bytes(base64.b64decode(b.call("Page.captureScreenshot", {"format": "png"})["data"]))
            b.evaluate(f"(()=>{{const p=document.getElementById('project');p.value=[...p.options].find(o=>o.text.includes({json.dumps(project.name)})).value;p.dispatchEvent(new Event('change'))}})()")
            data = base64.b64encode((HERE / picture).read_bytes()).decode()
            b.evaluate(f"(()=>{{const d=new DataTransfer();d.items.add(new File([Uint8Array.from(atob('{data}'),c=>c.charCodeAt(0))],'a.png',{{type:'image/png'}}));"
                       "document.body.dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))})()")
            b.wait_for("document.querySelectorAll('#files li').length===1 && !document.querySelector('#files .wait')")
            say = f"{NAMES[writer]} 写，{'不用审' if a.no_review else NAMES[reviewer] + ' 审'}。照附上的截图，在 index.html 里加上图里画的那个按钮，按钮上的字和图里一模一样，别的不改。图打不开就直说打不开，不要猜。"
            b.evaluate(f"(()=>{{const s=document.getElementById('say');s.value={json.dumps(say)};s.dispatchEvent(new Event('input'));document.getElementById('box').requestSubmit()}})()")
            end = time.time() + 90
            while time.time() < end and not b.evaluate("said.length || !!document.querySelector('#reply [data-f=start],#reply [data-f=o0]') && " + FREE):
                time.sleep(.3)
            shot("1-打算")
            print(f"\n== {NAMES[writer]} 写 ==\n页面给的打算：", " / ".join(b.evaluate("document.getElementById('reply').innerText").split("\n")))
            if not b.evaluate("!!document.querySelector('#reply [data-f=start]')"):
                print("没有给出打算，停在这里。页面底下弹出的话：", b.evaluate("said") or "没有")
                bad += 1
                continue
            if not a.yes:
                print("没加 --yes，没有开工。")
                continue
            t0 = time.time()
            b.evaluate("document.querySelector('#reply [data-f=start]').click()")
            done = "!!document.querySelector('#job [data-f=accept],#job [data-f=goon],#job [data-f=more]')"
            while time.time() - t0 < a.minutes * 60 and not b.evaluate(done):
                time.sleep(1)
            if not b.evaluate(done):
                b.evaluate("document.querySelector('#job [data-f=stop]')?.click()")
                end = time.time() + 90
                while time.time() < end and b.evaluate("!/停下了|没做完|做完了/.test(document.getElementById('job').innerText)"):
                    time.sleep(1)
                print(f"超过 {a.minutes:g} 分钟，按了停。")
            shot("2-结果")
            told = b.evaluate("document.getElementById('job').innerText") or ""
            (out / "页面上写的.txt").write_text(told, encoding="utf-8", newline="")
            page = (project / "index.html").read_text(encoding="utf-8")
            read = code in page
            bad += not read
            print(f"用了 {time.time() - t0:.0f} 秒。图上的字「{code}」{'在' if read else '不在'} index.html 里：{'读到了截图' if read else '没读到，或者没照做'}")
            print("附件放在：", ", ".join(str(f) for f in (project / ".ccx" / "attached").glob("*.png")) or "没找到")
        finally:
            if b:
                b.close()
            srv.kill()
            srv.wait()
    if a.yes:
        from ccx import ledger
        book = room / "hub" / "ccx" / "ledger.jsonl"
        print("\n用量（折算美元，是 ccx 的估算，不是账单；没读到的写没读到，不当 0）：")
        for x in (book.read_text(encoding="utf-8").splitlines() if book.exists() else []):
            r = json.loads(x)
            if r.get("run_id") and r.get("to"):
                print(" ", r["run_id"], NAMES.get(r["to"], r["to"]), r.get("mode") or "", r.get("status") or "", "没读到" if ledger.row_usage_unread(r) or r.get("ae_usd") is None else r["ae_usd"])
    print("\n图和文字在", room / "out")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
