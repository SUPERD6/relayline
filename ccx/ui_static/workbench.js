/* Experimental. It shows records; three things write one: a reply to a board question, an accept, a return. Each is
   previewed first (the server says exactly what it would write) and written on a second click; nothing starts an
   agent. A draft stays in this tab when the record changes under it. No HTML from tasks, messages or a server error
   is interpreted as markup. One local tab, one token. */
"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const root = document.documentElement, body = document.body, api = "/api/workbench";
  const storage = (s, key, value) => {
    try { return value === undefined ? window[s].getItem(key) : window[s].setItem(key, value); }
    catch (_) { return null; }
  };
  const login = location.hash.match(/^#k=([A-Za-z0-9_-]+)$/);
  const token = login ? login[1] : storage("sessionStorage", "ccx-token");
  if (login) {
    storage("sessionStorage", "ccx-token", token);
    history.replaceState(null, "", location.pathname + location.search);
  }
  const initial = location.hash.match(/^#task=([0-9a-f]{32})$/);
  let lang = storage("localStorage", "ccx-lang") || (navigator.language.startsWith("zh") ? "zh" : "en");
  let dark = (storage("localStorage", "ccx-desk-theme") || (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light")) === "dark";
  let data, detail, selected = initial?.[1] || "", project = "", filter = "all", tab = "main";
  let online = false, fetching = false, generation = 0;
  let toastId, lastIndex = "", lastList = "", force = false;
  let idleOpen = false;                                 // projects with no recent task: folded into one line
  let job = null, saving = false, asked = null;         // the open preview; a confirmation on its way; the preview asked for last
  let armed = null, marking = false;                    // "all seen": first click arms it for a few seconds; writing
  let activeStream = null, activeStreamRunId = "", activeStreamHost = null, activeStreamHead = null;
  const healthCache = new Map();                        // project key -> {state, data, error}
  // by item key: the person's text; the last answer about it (its text a function, so it follows the language)
  const drafts = new Map(), notes = new Map(), unsent = new Map();      // unsent: [{text, unknown}] that did not get there, when the box has other words by now
  // Written since `sent.text` was sent: what was added to it, or all of it where the sent words themselves were changed.
  const holds = (sent, text) => !sent.anew && text.startsWith(sent.text);
  const addedTo = (sent, text) => holds(sent,text) ? text.slice(sent.text.length) : text;
  const t = (zh, en) => lang === "zh" ? zh : en;
  const statuses = {
    asks:["等你答复","Needs reply","warm","message"], stuck:["等你决定","Needs input","warm","message"],
    review:["待验收","Review delivery","warm","review"], unverified:["尚未验证","Unverified","warm","review"],
    partial:["部分完成","Partial","warm","clock"], rework:["需复核","Check evidence","bad","warning"],
    blocked:["受阻","Blocked","bad","warning"], quota:["额度或容量中断","Quota or capacity","warm","clock"],
    stale:["进度待核对","Check progress","warm","clock"], conflict:["记录不一致","Records disagree","bad","warning"],
    running:["执行中","Running","blue","work"], queued:["已排队","Queued","blue","layers"],
    starting:["等首条记录","Awaiting record","blue","clock"],
    message:["项目消息","Message","","message"], answered:["已写入留言板","Reply recorded","good","message"],
    accepted:["已验收","Accepted","good","check"], rejected:["已退回","Returned","bad","review"],
    undo_partial:["部分撤销","Partly undone","warm","back"], undo_unknown:["撤销待核对","Check undo","bad","warning"],
    undone:["已撤销","Undone","","back"], history:["历史记录","History","","clock"]
  };
  const checked = v => v==="unconfirmed" ? t("没核实：看不出测试都过了","Not confirmed: nothing shows that the tests passed") : label(v);
  const facts = {
    finished:["运行结束","Finished"], running:["执行中","Running"], unknown:["未知","Unknown"],
    done:["报告完成","Reported done"], partial:["部分完成","Partial"], failed:["未通过","Failed"],
    blocked:["受阻","Blocked"], missing:["无记录","No record"], broken:["检查器异常","Check broken"],
    passed:["通过","Passed"], pending:["待判断","Pending"], provisional:["暂时推断","Provisional"],
    unconfirmed:["回执待核对","Receipt unconfirmed"],
    "not-independent":["不是别家审的，不算审过","Not independent, counts as not reviewed"],
    owed:["还没审","Not reviewed yet"], mutual:["互审：放进主线前要你点头","Reviewed by each other: your word before it goes in"],
    part:["只审了最后一段","Only the last part reviewed"],
    skipped:["已跳过","Skipped"], "not-run":["未执行","Not run"], weak:["证据不足","Weak evidence"],
    self_checked:["自编检查","Self-authored check"], issues:["有问题","Issues"],
    accepted:["已验收","Accepted"], rejected:["已退回","Returned"], read:["只读","Read"], write:["可写","Write"]
  };
  const label = value => Object.hasOwn(facts, value) ? t(...facts[value]) : value || t("未知","Unknown");
  const name = value => ({codex:"Codex", claude:"Claude", gemini:"Gemini", deepseek:"DeepSeek", dsh:"DeepSeek (dsh)", user:t("你","You")})[value] || value || t("未分配","Unassigned");
  const date = (ts, full=false) => {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    if (isNaN(d)) return "—";
    const same = d.toDateString() === new Date().toDateString();
    const opts = {hour:"2-digit", minute:"2-digit", hour12:false};
    if (full || !same) Object.assign(opts, {month:"short", day:"numeric"});
    if (full) opts.year = "numeric";
    return d.toLocaleString(lang === "zh" ? "zh-CN" : "en-US", opts);
  };
  const dom = (tag, cls="", text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  };
  const span = (text, cls="") => dom("span", cls, text);
  function icon(id) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg"), use = document.createElementNS(ns, "use");
    svg.setAttribute("aria-hidden", "true"); svg.setAttribute("class", "icon");
    use.setAttribute("href", "#i-" + id); svg.append(use); return svg;
  }
  function setLabel(e, text, symbol, only=false) {
    e.setAttribute("aria-label", text); e.title = text; e.replaceChildren();
    if (symbol) e.append(icon(symbol));
    if (!only) e.append(span(text));
    return e;
  }
  function button(text, cls, click, symbol) {
    const b = dom("button", cls);
    if (text) setLabel(b, text, symbol);
    b.onclick = click;
    return b;
  }
  function line(label, value, mono=false) {
    const row = dom("div", "data");
    row.append(span(label, "small"), dom("strong", mono ? "mono" : "", value ?? t("未知","Unknown")));
    return row;
  }
  function badge(row) {
    const status = row.source === "run" && row.status === "queued" ? "starting" : row.status;
    const [zh,en,color,symbol] = statuses[status], el = span(null,"pill " + color);
    el.append(icon(symbol), span(t(zh,en))); return el;
  }
  function empty(title, message, symbol="inbox") {
    const box = dom("div","empty");
    box.append(icon(symbol), dom("h2","",title), dom("p","",message)); return box;
  }
  function toast(message) {
    clearTimeout(toastId); $("toast").hidden = false; $("toast").textContent = message;
    toastId = setTimeout(() => { $("toast").hidden = true; }, 5200);
  }
  const errors = {
    changed:["该任务或讨论已更新。请看最新记录。","This task or thread changed. Check the latest record."],
    token:["请从启动命令给出的完整本机链接重新打开。","Open the full local link from the launch command."],
    server:["本机服务读这条记录时出错。请刷新，或在命令行用 ccx show 查看。","The local service could not read this record. Refresh, or use ccx show."],
    offline:["无法连接本机服务，显示的是上次记录。请刷新或重新启动工作台。","Cannot reach the local service. Showing the last snapshot. Refresh or restart."],
    seen_write:["没能把位置写进本机的记录，标记没有变化。","Could not write the position on this machine. Nothing was marked."]
  };
  const seenChanged = ["列表刚刚更新了。请看一眼新的内容，再点一次。","The list just updated. Look at it again, then press once more."];
  const errorText = e => t(...(Object.hasOwn(errors,e.message) ? errors[e.message] : errors.offline));
  // While an input method composes a word nothing is redrawn or taken out of its box: that would break it off.
  let composing = null;
  document.addEventListener("compositionstart", e => { composing = e.target; });
  document.addEventListener("compositionend", () => { composing = null; });
  const composed = async () => { while (composing?.isConnected) await new Promise(r => setTimeout(r, 60)); };
  async function request(path, body) {
    if (!token) throw Error("token");
    const init = {cache:"no-store", headers:{"X-CCX-Token":token}};
    if (body) Object.assign(init, {method:"POST", body:JSON.stringify(body),
                                   headers:{...init.headers, "Content-Type":"application/json"}});
    let response, result;
    try { response = await fetch(path, init); result = await response.json(); } finally { if (body) await composed(); }
    // The server answered: an error it names (changed, token, a write's refusal) or one it does not (server).
    if (!response.ok) {
      if (result.away) errors.away = refusals.away = [result.error, result.error];      // in its own words: they name a folder
      const known = result.away || Object.hasOwn(errors,result.error) || Object.hasOwn(refusals,result.error);
      const e = Error(result.away ? "away" : known ? result.error : "server"); e.info = result; throw e;
    }
    return result;
  }
  // Why a write was refused or is unknown, in words; nothing was written unless it says so.
  const refusals = {
    changed:["预览之后这条记录变了（新一轮尝试、别的窗口已处理、讨论里有了新消息等）。什么也没写，草稿还在；请看最新记录，需要的话重新预览。",
             "This record changed after the preview (a newer attempt, another window, a new message). Nothing was written and your draft is kept: check the latest record and preview again if needed."],
    workspace_changed:["预览之后工作区里的文件变了。什么也没写。请重新预览，看清现在的版本再决定。",
                       "Files in the workspace changed after the preview. Nothing was written. Preview again to see the current version."],
    workspace_unknown:["预览时比较过工作区，确认时没法再比较（git 没在时限内回答）。什么也没写。请重新预览。",
                       "The workspace was compared at the preview but could not be compared now (git did not answer in time). Nothing was written: preview again."],
    workspace_unknown_preview:["预览时没能比较工作区，现在比出来了。什么也没写。请重新预览，看清现在的版本再决定。",
                               "The workspace could not be compared at the preview; now it can. Nothing was written: preview again to see the current version."],
    queue_busy:["这个队列正在运行（ccx q run）。等它停下再验收或退回，免得和它同时写。什么也没写。",
                "This queue is running (ccx q run). Decide after it stops so the two do not write at once. Nothing was written."],
    queue_unreadable:["队列文件现在读不了：有坏掉的行，或者正被别的程序占着，队列命令会拒绝写入。什么也没写。用 ccx q ls 看是哪个文件、什么错，修好它或关掉那个程序后再验收或退回。",
                      "A queue file cannot be read: it has a damaged line, or another program holds it, so queue commands refuse to write. Nothing was written. ccx q ls says which file it is and what is wrong: repair it or close that program, then decide."],
    expired:["这次确认已过期或已经用过（预览后 2 分钟内有效）。什么也没写，请重新预览。",
             "This confirmation expired or was already used (it lasts 2 minutes). Nothing was written: preview again."],
    stale:["这个预览已失效。它之前可能已经写过：请先看记录（刷新后看这条的状态），需要的话再重新预览。",
           "This preview is no longer valid. It may have been written before: check the records first (refresh), then preview again if needed."],
    in_progress:["这次确认正在写入，请稍等。","This confirmation is being written. Please wait."],
    busy:["另一个窗口正在写入。什么也没写，请过几秒再试。","Another window is writing. Nothing was written: try again in a few seconds."],
    too_many:["没确认的预览太多。先确认或取消一些，过两分钟再试。","Too many open previews. Confirm or cancel some, or wait two minutes."],
    // The server says text_required for a return and a reply alike: each names its own box.
    text_required:["请先在说明里写要改什么。","Write what should change in the Note box first."],
    reply_required:["请先写回复内容。","Write your reply first."],
    too_long:["最多 4000 个字符。什么也没写，也没有截断。","At most 4,000 characters. Nothing was written or cut."],
    note_required:["验收前请写下你核对了什么。","Before accepting, write what you checked."],
    bad_request:["请求格式不对，什么也没写。请刷新页面再试。","The request was malformed. Nothing was written: refresh and try again."],
    origin:["只能从这个页面写。请从启动命令给出的链接打开。","Writes only come from this page. Open the link from the launch command."],
    queue_not_updated:["决定已写进运行记录，队列条目没更新：写入时它被别的地方改了。请刷新后再看。",
                       "The verdict is in the run record; the queue item was not updated (something else changed it meanwhile). Refresh and look again."],
    receipt_unknown:["没法确认写没写成。请先看记录（刷新后看这条的状态，或在命令行用 ccx show、ccx board 查），不要直接再点一次。",
                     "Cannot confirm whether this was written. Check the records first (refresh, or ccx show / ccx board): do not just press it again."]
  };
  const noteWhy = {
    answer:["没有跑检查。请写一句你看过什么。","No check ran. Write what you looked at."],
    unverified:["验证不完整。例外验收前请写下你核对了什么。","Verification is incomplete. Write what you checked before accepting anyway."],
    version_changed:["现在的文件和检查时那一版不一样。验收前请写下你看过哪些改动。","The files now differ from the checked version. Write which changes you looked at."],
    version_unknown:["没法核对现在的文件是不是检查过的那一版。验收前请写下你核对了什么。","Cannot tell whether the files now are the checked version. Write what you checked."]
  };
  // Which half of a verdict was written: never a command to finish it (the item may point at another run now).
  // Said by what really changed: a `ccx q done` typed meanwhile on a piece already "done" changes only its verdict.
  function halfWritten(i) {
    const run = String(i?.run_id ?? "?"), bound = i?.bound ? String(i.bound) : "";
    const changed = Array.isArray(i?.changed) ? i.changed : [];
    const only = t("这次的决定只记在运行 "+run+" 上，没有改队列。请刷新后再看。",
                   "this verdict is recorded on run "+run+" only and the queue was not changed. Refresh and look again.");
    if (i?.gone) return t("条目已经不在队列里了；","The queue item is no longer in the queue; ")+only;
    if ((changed.includes("run") || changed.includes("live")) && bound && bound!==run)
      return t("条目现在指向另一次运行 "+bound+"；","The queue item now points at another run, "+bound+"; ")+only;
    if (changed.includes("status"))
      return t("条目的状态已被改成 "+String(i?.status ?? "?")+"，没有覆盖它；",
               "The queue item's status was changed to "+String(i?.status ?? "?")+" and was not overwritten; ")+only;
    const what = changed.includes("verdict") ? t("别处已给过决定","a verdict was given elsewhere") :
                 changed.includes("worktree") ? t("工作树变了","its worktree changed") : t("别处改过它","it was changed elsewhere");
    return t("条目在这期间被改过（"+what+"）；","The queue item was changed meanwhile ("+what+"); ")+only;
  }
  const writeError = (e, action) => {
    if (e.message==="text_required" && action==="reply") return t(...refusals.reply_required);
    if (e.message==="queue_not_updated") return halfWritten(e.info);
    if (e.message==="workspace_unknown" && e.info?.at==="preview") return t(...refusals.workspace_unknown_preview);
    if (e.message==="note_required" && Object.hasOwn(noteWhy,e.info?.why)) return t(...noteWhy[e.info.why]);
    return Object.hasOwn(refusals,e.message) ? t(...refusals[e.message]) : errorText(e);
  };
  function heartbeat() {
    if (!token) return;
    fetch("/api/alive" + (document.hidden ? "?hidden=1" : ""), {method:"POST", headers:{"X-CCX-Token":token}}).catch(() => {});
  }
  function shell() {
    root.lang = lang; root.dataset.theme = dark ? "dark" : "light";
    document.title = "relayline · " + t("协作工作台","Workbench");
    $("name").textContent = t("协作工作台","Workbench");
    $("skip").textContent = t("跳到任务","Skip to tasks");
    $("myWork").textContent = t("我的工作","My work");
    $("workspaces").textContent = t("项目空间","Projects");
    $("projectQuery").placeholder = t("筛选项目名或路径","Filter name or path");
    $("projectQuery").setAttribute("aria-label",$("projectQuery").placeholder);
    $("language").textContent = t("EN","中文");
    $("query").placeholder = t("搜索项目、任务或助手","Find project, task or agent");
    $("query").setAttribute("aria-label", $("query").placeholder);
    $("detail").setAttribute("aria-label",t("任务详情","Task details"));
    $("menu").setAttribute("aria-label",t("切换项目和筛选","Projects & filters"));
    setLabel($("refresh"), t("刷新","Refresh"), "reload", true);
    setLabel($("theme"), dark ? t("浅色模式","Light mode") : t("深色模式","Dark mode"), dark ? "sun" : "moon", true);
    $("mode").textContent = data?.demo ? t("演示","Demo") : t("本机","Local");
    $("mode").className = "pill " + (data?.demo ? "warm" : "blue");
    $("source").textContent = (data?.demo ? t("演示数据。","Demo data. ") : t("本机 ccx 记录。","Local ccx records. ")) +
      t("实验性：只有回复、验收、退回会写记录，都先预览再确认，不会启动助手。",
        "Experimental: only a reply, an accept or a return writes a record, each previewed first; nothing starts an agent.");
  }
  function connection(error) {
    online = !error; body.classList.toggle("offline", !online);
    $("sync").textContent = online ? t("更新于 ","Updated ") + date(data.generated) : t("已离线","Offline");
    $("notice").hidden = online && !data?.incomplete;
    $("notice").textContent = error ? errorText(error) : data?.incomplete ?
      t("有 "+data.incomplete+" 条记录无法读取。请刷新后核对。",data.incomplete+" record(s) could not be read. Refresh and verify.") : "";
  }
  const projectOf = p => data.projects.find(proj => proj.key === p);
  // A start has no task text yet. Its line is in the language of the page, not of the settings.
  const titleOf = r => !r.start_project ? r.title : r.status==="stale" ? t("后台进程已退出，未找到运行记录","Background process gone without a run record")
    : t("后台任务准备中，等待首条运行记录","Background start awaiting its first run record");
  const taskProject = r => projectOf(r.project) || {name:r.start_project, path:r.home};
  const filterNames = () => ({
    all:[t("所有任务","All tasks"),"grid"], attention:[t("待我处理","Needs me"),"inbox"],
    ...(filter === "away" || data?.tasks.some(r => r.changed && (!project || r.project === project)) ? {away:[t("离开后","Since last look"),"clock"]} : {}),
    running:[t("执行中","Running"),"work"], message:[t("消息","Messages"),"message"],
    review:[t("待验收","Awaiting review"),"review"], accepted:[t("已验收","Accepted"),"check"]
  });
  function matches(r,f) {
    if (f === "attention") return data.attention.includes(r.status);
    if (f === "away") return !!r.changed;
    if (f === "message") return r.source === "message";
    if (f === "review") return ["review","unverified"].includes(r.status);
    return f === "all" || r.status === f;
  }
  function choose(p, f) {
    clearTimeout(armed); armed = null;                 // a half-made "all seen" is for the view it was started in
    project = p; filter = f; $("query").value = ""; selected = ""; lastList = "";
    body.classList.remove("showMenu","showItem"); renderList(); $("tasks").scrollTop = 0;
    $("heading").focus();
  }
  function sidebar(rows) {
    const filters = filterNames();
    $("filters").replaceChildren(...Object.entries(filters).map(([id,[title,symbol]]) => {
      const b = button(title,"",() => choose(project,id),symbol);
      b.setAttribute("aria-pressed",filter === id);
      b.append(dom("strong","",rows.filter(r => matches(r,id)).length + (id === "attention" ? asksHere().length : 0))); return b;
    }));
    $("projectSearch").hidden=data.projects.length<9;
    const query=$("projectSearch").hidden?"":$("projectQuery").value.trim().toLowerCase();
    const projects=data.projects.filter(p=>!query || [p.name,p.path].join(" ").toLowerCase().includes(query));
    $("pc").textContent = (query?projects.length+"/":"")+data.projects.length;
    const all = button(t("全部项目","All projects"),"",() => choose("",filter),"project");
    all.setAttribute("aria-pressed",!project);
    const names=new Map();
    for (const p of data.projects) names.set(p.name,(names.get(p.name)||0)+1);
    // Many projects with nothing recent would push the busy ones away: fold them, unless searching or chosen.
    const asksOf = p => (data.asks || []).filter(a => !a.told && a.project === p.key).length;
    const idle = p => !Object.values(p.counts).some(Boolean) && !asksOf(p) && p.key!==project;
    const folded = query || idleOpen ? [] : projects.filter(idle);
    const list = projects.filter(p => !folded.includes(p)).map(p => {
      const b = button("","",() => choose(p.key,filter));
      b.setAttribute("aria-pressed",p.key === project); b.title = p.path;
      const active = p.counts.running || 0, count = Object.values(p.counts).reduce((a,n)=>a+n,0);
      const need = data.attention.reduce((n,k) => n+(p.counts[k]||0),asksOf(p));
      const mark = span(null,"mark t"+(active?1:need?2:0)); mark.append(icon(active?"work":need?"inbox":"project"));
      const info = [need && need + t(" 待处理"," waiting"),active && active + t(" 执行中"," active")].filter(Boolean);
      const desc = span(p.name,"projectInfo");
      if (names.get(p.name)>1) desc.append(dom("small","",p.path));
      if (info.length || !p.progress.total)
        desc.append(dom("small","",info.join(" · ") || (count ? count + t(" 条记录"," records") : t("近期无任务","No recent tasks"))));
      if (p.progress.total) {
        const value=p.progress.accepted+" / "+p.progress.total;
        const summary=t("已验收 ","Accepted ")+value;
        const progress=dom("progress");
        progress.max=p.progress.total; progress.value=p.progress.accepted;
        progress.setAttribute("aria-label",p.name+" · "+summary);
        const caption=dom("small","",summary);
        caption.title=t("当前可见任务，不含历史尝试、消息和已拆分的父任务。","Visible tasks only. Excludes earlier attempts, messages and split parent items.");
        desc.append(caption,progress);
      }
      b.append(mark,desc); return b;
    });
    if (!list.length && query) list.push(dom("p","small",t("没有匹配的项目。","No matching projects.")));
    const idleCount = query ? 0 : projects.filter(idle).length;
    if (idleCount && (folded.length || idleOpen)) {
      const more = button(folded.length ? t("另外 "+idleCount+" 个项目近期没有任务","Show "+idleCount+" more projects with no recent tasks") :
        t("收起近期没有任务的项目","Hide projects with no recent tasks"),"more",() => {
          idleOpen = !idleOpen; sidebar(data.tasks.filter(r=>!project || r.project===project)); },"layers");
      more.setAttribute("aria-expanded",!folded.length);
      list.push(more);
    }
    $("projects").replaceChildren(all,...list);
  }
  // #1257: what moved since this machine's last look, as small tags on a row (text only, never markup)
  const tagNames = {
    new:["新","New","blue"], decision:["决定变了","Decision changed","warm"], check:["检查变了","Check changed","warm"],
    files:["文件变了","Files changed","warm"], unknown:["无法判断","Can't tell","bad"]
  };
  function tags(list) {
    const box = span(null,"tags");
    for (const what of list) if (Object.hasOwn(tagNames,what)) box.append(span(t(tagNames[what][0],tagNames[what][1]),"pill "+tagNames[what][2]));
    return box;
  }
  function seenBar(rows) {
    const bar = $("seenbar"), news = rows.filter(r => r.changed).length, bad = data.seen?.unreadable || [];
    const state = project && bad.includes(project) ? "unreadable" : data.seen?.state;
    const text = state === "ok" ? [news ? t(news+" 项在你上次查看后有变化","Changed since you last looked: "+news) : "",
        !project && bad.length ? t(bad.length+" 个项目的上次位置读不出，没有标「新」。",bad.length+" project(s) have an unreadable last-look position and show nothing as new.") : ""].filter(Boolean).join(" ") :
      state === "unreadable" ? t("上次看到的位置读不出来，按没记过处理，所以没有标「新」。","The saved last-look position could not be read, so it counts as never seen and nothing is marked new.") :
      t("这台机器还没记过你上次看到哪，所以没有标「新」。","This machine has not recorded what you last saw, so nothing is marked new.");
    bar.hidden = !rows.length || !text;
    if (bar.hidden) return;
    $("seentext").textContent = text;
    const b = $("seenbtn");
    b.disabled = marking;
    b.textContent = armed ? t("再点一次确认","Press again to confirm") : t("都看过了","All seen");
    b.title = t("只在本机记下现在的位置（"+(project ? "当前项目" : "全部项目")+"），不改任何任务。",
                "Only records this moment on this machine ("+(project ? "this project" : "all projects")+"); no task changes.");
    b.setAttribute("aria-label", b.textContent+" — "+b.title);
  }
  function seenClick() {
    if (marking) return;
    if (!armed) { armed = setTimeout(() => { armed = null; if (data) seenBar(data.tasks.filter(r => !project || r.project === project)); }, 5000); }
    else { clearTimeout(armed); armed = null; markSeen(); }
    seenBar(data.tasks.filter(r => !project || r.project === project));
  }
  async function markSeen() {
    marking = true; seenBar(data.tasks.filter(r => !project || r.project === project));
    try {
      await request(api+"/seen",{generated:data.generated, project:project || null});
      toast(t("已记下这个位置。","Position saved."));
    } catch(e) {
      toast(e.message === "changed" ? t(...seenChanged) : writeError(e, "seen"));
    } finally { marking = false; refresh(true); }
  }
  function destroyStream() {
    if (activeStream) {
      try { activeStream.destroy(); } catch (_) {}
      activeStream = null;
      activeStreamRunId = "";
      activeStreamHost = null;
      activeStreamHead = null;
    }
  }
  function renderHealthBar() {
    const box = $("healthbar");
    if (!box) return;
    if (!projectOf(project)) { box.hidden = true; box.replaceChildren(); return; }
    box.hidden = false;
    const entry = healthCache.get(project) || { state: "idle" };
    const top = dom("div", "healthbar-top");
    const labelEl = span(t("防爆护栏与交接雷达（只读预演）", "Guardrails & handoff radar (read-only)"), "small");
    const btn = button(
      entry.state === "loading" ? t("检查中…", "Checking…") :
        entry.state === "ready" ? t("重新体检", "Re-check") : t("护栏体检", "Run health check"),
      "outline compact",
      () => loadHealth(project),
    );
    btn.disabled = entry.state === "loading";
    top.append(labelEl, btn);
    const kids = [top];
    if (entry.state === "error") {
      kids.push(dom("div", "bad small", t("体检读取失败：", "Health check failed: ") + entry.error));
    } else if (entry.state === "ready" && entry.data) {
      const g = entry.data.guardrails || {}, rObj = entry.data.receipts || {}, rc = rObj.counts || {};
      const grid = dom("div", "health-grid");
      const receiptTxt = lang === "zh"
        ? `交接回执 ${rc.delivered ?? 0}投/${rc.read ?? 0}读/${rc.accepted ?? 0}接/${rc.blocked ?? 0}阻`
        : `Receipts: ${rc.delivered ?? 0} deliv / ${rc.read ?? 0} read / ${rc.accepted ?? 0} acc / ${rc.blocked ?? 0} blk`;
      const errWords = { unreadable: t("无法读取", "unreadable"), too_large: t("文件过大", "too large"), unsafe_path: t("路径受限", "unsafe path") };
      const errLabel = rObj.error ? (errWords[rObj.error] || rObj.error) : "";
      const chips = [
        [t("旧交接待归档 ", "Handoffs prune: ") + (g.handoffs_candidates ?? 0) + "/" + (g.handoffs_total ?? 0), "health-chip"],
        [t("超期报告 ", "Old reports: ") + (g.reports_candidates ?? 0) + "/" + (g.reports_total ?? 0), "health-chip"],
        [t("可收工作树 ", "Clean worktrees: ") + (g.worktrees_candidates ?? 0), "health-chip"],
        [rObj.error ? t("交接回执异常：", "Receipts error: ") + errLabel : receiptTxt, rObj.error ? "health-chip bad" : "health-chip"],
      ];
      if ((g.errors_count || 0) > 0) {
        chips.push([t("护栏告警 ", "Guardrail errors: ") + g.errors_count, "health-chip bad"]);
      }
      for (const [txt, cls] of chips) grid.append(span(txt, cls));
      kids.push(grid);
    }
    box.replaceChildren(...kids);
  }
  async function loadHealth(pkey) {
    if (!pkey) return;
    healthCache.set(pkey, { state: "loading" });
    renderHealthBar();
    try {
      const res = await request(api + "/health/" + pkey);
      healthCache.set(pkey, { state: "ready", data: res });
    } catch (e) {
      healthCache.set(pkey, { state: "error", error: errorText(e) });
    }
    renderHealthBar();
  }
  const asksHere = () => (data.asks || []).filter(a => !a.told).filter(a => !project || !a.project || a.project === project);
  // What waits for the person and is no task (ccx/waiting.py): shown above the list, with what to do or type.
  function askBox(a) {
    const box = dom("div","task ask"), who = name(a.who), say = {
      job_level:t("同意的话，在终端输入：","If you agree, type in a terminal:"),
      job_rules:t("这个项目写了自己的审批规矩。同意的话，给 "+who+" 的这条连接加上 --rules-ok，再重启它。",
        "This project has its own rules on approval. If you agree, add --rules-ok to "+who+"'s connection and restart it."),
      job_again:t("ccx 之前停在这个仓库，现在已经放行了。只差让 "+who+" 把同一件活再发一次。",
        "ccx had stopped in this repository; that is settled. Have "+who+" send the same job again."),
      job_held:t("先处理写着「ccx 停在这里」的那一条。","First settle the entry that says ccx stopped here."),
      big_merge:t("它想把干完的活放进项目的分支。同意的话，在终端输入：","It wants to land finished work in the project's branch. If you agree, type in a terminal:"),
      big_cap:t("它想改能花多少。同意的话，在终端输入：","It wants to change what may be spent. If you agree, type in a terminal:"),
      big_write:t("它想改 AI 在项目里能做什么。同意的话，在终端输入：","It wants to change what AIs may do in a project. If you agree, type in a terminal:"),
      big_publish:t("它想把你的东西放上 GitHub。同意的话，在终端输入：","It wants to put something of yours on GitHub. If you agree, type in a terminal:"),
      big_settings:t("它想改 ccx 的设置。同意的话，在终端输入：","It wants to change ccx's settings. If you agree, type in a terminal:"),
      big_delete:t("它想把文件或记录清走。同意的话，在终端输入：","It wants to clear files or records away. If you agree, type in a terminal:"),
      big_other:t("这条命令没法写成一行放心照抄的。同意的话，你自己在 "+a.path+" 里办。",
        "This command cannot be shown as one line that is safe to copy. If you agree, do it yourself in "+a.path+"."),
      held_first:t("以后让 AI 改它的话，在终端输入（只问这一次）：","If AIs may change it from now on, type in a terminal (it is asked once):"),
      held_outside:t("先看看 "+a.look_at+"，不想要的改回去。看过了，在终端输入：","Look at "+a.look_at+" and put back what you do not want. When you have looked, type in a terminal:"),
      held_main:t("先看看那几个提交是不是你想要的（在 "+a.look_at+"）。看过了，在终端输入：",
        "See whether you want those commits (in "+a.look_at+"). When you have looked, type in a terminal:"),
      held:t("先打开 "+a.look_at+"，把不该有的改掉，再在终端输入：",
        "First open "+a.look_at+" and put right what is not wanted, then type in a terminal:"),
      queue_lines:t("这些不是 ccx 写进去的，认下之前不起作用。在终端输入下面这行先看清楚，看的时候什么也不会改：",
        "ccx did not write this, and it does nothing until you take it over. To see what it is, type in a terminal (that changes nothing yet):"),
      queue_moved:t("这个文件夹可能是改了名、搬来或重建的，先等你说原来的队列接不接着用。在终端输入下面这行先看清楚，看的时候什么也不会改：",
        "This folder may have been renamed, moved here or made anew, so its old queue waits for your word. To see it, type in a terminal (that changes nothing yet):"),
      queue_other:t("在 "+a.path+" 里打开终端，输入 ccx q confirm 先看清楚，看的时候什么也不会改。",
        "Open a terminal in "+a.path+" and type ccx q confirm to see what it is (that changes nothing yet)."),
      issue:t("在这个 issue 里回复，之后 ccx intake pull 会取回来："+a.url,"Answer in this issue; ccx intake pull brings it back later: "+a.url)};
    const titles = {job:t(who+" 想派出去一件活，要你先同意",who+" wants to hand on a job and needs your yes first"),
      big:t("有个 AI 想做一件只有你能定的事","An AI wants something only you may decide"),
      held_first:t("有个 AI 想第一次改这个项目的文件","An AI wants to change files in this project for the first time"),
      held_outside:t("AI 干活期间，只有你或 ccx 该改的东西变了","While an AI worked, something changed that is yours or ccx's alone to change"),
      held_main:t("AI 干活期间，有提交从这个项目推上了远端主线","While an AI worked, commits were pushed from this project to the remote's main branch"),
      held:t("ccx 停在这里，等你看过再继续","ccx stopped here until you have looked"),
      queue:t("这个项目的工作队列里有东西等你认","Something in this project's work queue waits for your word"),
      issue:t("有个问题在 GitHub 上等你回答","A question waits for you on GitHub")};
    box.append(span(titles[a.need] || titles[a.kind],"pill warm"),dom("b","",a.title),span(projectOf(a.project)?.name || a.path || "","small"),
      ...(a.against ? [dom("p","small",t("对它不利的：","Speaks against it: ")+a.against)] : []),dom("p","small",say[a.need] || a.do));
    if (a.cmd) box.append(dom("code","mono",a.cmd));
    if (a.kind === "big" || a.need === "held_first") box.append(dom("p","small",t("不同意就不用管它，3 天后自己消失。","If not, leave it: it goes from this list after 3 days.")));
    if (a.kind === "job" && say[a.need] && a.need !== "job_again") box.append(dom("p","small",t("做完后（或者已经做过了），让 "+who+" 把同一件活再发一次，它才会开工。",
      "Then, or if you already did, have "+who+" send the same job again: that starts it.")));
    return box;
  }
  function renderList() {
    if (!data) return;
    const focused = document.activeElement;
    const rows = data.tasks.filter(r => !project || r.project === project);
    seenBar(rows);
    renderHealthBar();
    const q = $("query").value.trim().toLowerCase();
    const shown = rows.filter(r => matches(r,filter) && (!q || [titleOf(r),r.worker,r.model,r.run_id,r.thread,r.queue_id,
      taskProject(r).name,taskProject(r).path].join(" ").toLowerCase().includes(q)));
    const asks = ["all","attention"].includes(filter) && !q ? asksHere() : [];
    const title = filterNames()[filter][0];
    $("heading").textContent = projectOf(project)?.name || title;
    $("summary").textContent = [project ? title : null,shown.length + t(" 项"," items"),
      project ? null : new Set(shown.map(r=>r.project)).size + t(" 个项目"," projects"),t("近 ","Last ") + data.days + t(" 天"," days")].filter(Boolean).join(" · ");
    const existing = shown.find(r=>r.key===selected);
    const active = existing || shown[0];
    const left = strays();
    const signature = JSON.stringify([lang,project,filter,q,active?.key,shown,asks,data.projects,left.map(b=>b.textContent)]);
    if (lastList !== signature) {
      lastList = signature;
      sidebar(rows);
      const list = [];
      if (asks.length) {
        const h = dom("div","group",t("等你拍板","Needs your decision")); h.append(span(asks.length)); list.push(h,...asks.map(askBox));
      }
      for (const [key,label,test] of [
        ["wait",t("需要你","Needs you"), r => matches(r,"attention")],
        ["live",t("正在进行","In progress"), r => ["running","queued"].includes(r.status)],
        ["other",t("其他记录","Other records"), r => !matches(r,"attention") && !["running","queued"].includes(r.status)]]) {
        const group = shown.filter(test);
        if (!group.length) continue;
        const h = dom("div","group",label); h.append(span(group.length)); list.push(h);
        for (const r of group) {
          const b = button("","task",() => select(r));
          b.dataset.key = r.key; b.setAttribute("aria-current",r===active);
          const head = span(null,"rowtop"); head.append(badge(r),dom("time","",date(r.at)));
          b.append(head,dom("b","",titleOf(r)),span(taskProject(r).name+" · "+name(r.worker),"small"));
          if (r.changed?.length) b.append(tags(r.changed));
          list.push(b);
        }
      }
      if (!list.length) {
        const blank = empty(t("这里暂无任务","No tasks here"),projectOf(project)?.path ||
          t("试试其他筛选，或检查启动时选择的项目。","Try a different filter or check your selected project."));
        blank.append(button(t("查看全部","Show all"),"outline",()=>choose("","all")));
        list.push(blank);
      }
      $("tasks").replaceChildren(...left,...list);
      // Tab can be on a different task from the one shown in the detail pane.
      const key = focused?.dataset?.key;
      if (key) focusTask(list.find(b=>b.dataset.key===key), {preventScroll:true});
    }
    if (!existing && selected) {
      const showing = body.classList.contains("showItem");
      // Keep focus in the search box or sidebar if it was the filter that changed.
      if ((showing && focused === body) || (focused && $("detail").contains(focused))) returnToTasks();
      else body.classList.remove("showItem");
      if (showing && active) toast(t("原记录已不在列表。","The previous item left the list."));
    }
    if (!active) {
      destroyStream();
      generation++; detail = null; selected = ""; body.classList.remove("showItem");
      if (location.hash.startsWith("#task=")) history.replaceState(null,"",location.pathname+location.search);
      $("detail").replaceChildren(empty(t("未选中任务","No task selected"),t("选择左侧项目或查看所有任务。","Choose a project or view all tasks."),"layers"));
      return;
    }
    if (selected !== active.key || detail?.revision !== active.revision || detail?.status !== active.status ||
        detail?.heartbeat !== active.heartbeat || detail?.at !== active.at ||
        detail?.owner_alive !== active.owner_alive || JSON.stringify(detail?.activity)!==JSON.stringify(active.activity) ||
        JSON.stringify(detail?.overlap)!==JSON.stringify(active.overlap)) select(active,false);
  }
  async function select(row,user=true) {
    // Keep live stream surface instance across background refreshes of the same task/run;
    // still re-render the header/buttons on status transitions by re-attaching activeStreamHost.
    const preserveStream = !user && tab === "stream" && selected === row.key && !row.unreadable &&
      row.source !== "message" && Boolean(activeStream && activeStreamRunId === row.run_id && activeStreamHost && activeStreamHead);
    if (!preserveStream) destroyStream();
    const quiet = !user && selected === row.key && detail?.key === row.key;      // what is there stays, and what is typed in it, until the new one is
    const id = ++generation;
    history.replaceState(null,"","#task="+row.key);
    if (user) {
      body.classList.remove("showMenu"); body.classList.add("showItem");
      document.querySelectorAll(".task").forEach(e=>e.setAttribute("aria-current",e.dataset.key===row.key));
    }
    if (selected !== row.key || user) { tab = "main"; $("detail").scrollTop=0; }
    selected = row.key;
    if (!preserveStream && !quiet) {
      detail = null;
      $("detail").replaceChildren(empty(t("正在读取","Loading"),titleOf(row),"clock"));
    }
    // Move focus on entry only. A response arriving after Escape must not take it back.
    if (user) $("detail").focus({preventScroll:true});
    try {
      const info = await request(api+"/"+row.key);
      if (id !== generation) return;
      if (quiet && composing?.isConnected) { lastIndex = ""; return; }
      if (info.key !== row.key || info.revision !== row.revision || info.status !== row.status) throw Error("changed");
      detail = info;
      panel();
    } catch(e) {
      if (id !== generation) return;
      if ((preserveStream || quiet) && (e.message === "changed" || document.activeElement?.id === "draft")) {
        // Retry on the next refresh tick so header metadata catches up once disk writes settle.
        lastIndex = "";
        return;
      }
      destroyStream();
      const blank = empty(t("未能读取任务","Cannot load task"),errorText(e),"warning");
      blank.append(button(t("刷新","Refresh"),"outline",()=>refresh(true)));
      $("detail").replaceChildren(back(),blank);
    }
  }

  function focusTask(task = $("tasks").querySelector(".task[aria-current=true]"), how) {
    (task?.offsetWidth && !task.disabled ? task : $("query")).focus(how);
  }
  function returnToTasks() {
    body.classList.remove("showItem");
    focusTask();
  }
  function back() {
    return button(t("任务列表","Tasks"),"back",returnToTasks,"back");
  }
  function block(title, ...children) {
    const box = dom("div","block");
    box.append(dom("h2","",title),...children); return box;
  }
  function actionRow(...buttons) {
    const box = dom("div","actions"); box.append(...buttons); return box;
  }
  function event(title, text, at, chosen=false) {
    const e = dom("div",chosen?"event chosen":"event"), head=dom("div","flex");
    head.append(dom("b","",title),dom("time","",at)); e.append(head,dom("p","",text)); return e;
  }
  function reveal(title,text) {
    const box=dom("details"); box.append(dom("summary","",title),dom("pre","",text)); return box;
  }
  function copyButton(title,text) {
    return button(title,"outline",async e=>{
      const b=e.currentTarget;
      try {
        await navigator.clipboard.writeText(text); toast(t("已复制到剪贴板。","Copied."));
      } catch (_) {
        const pre = dom("pre","",text); b.after(pre);
        const range = document.createRange(); range.selectNodeContents(pre);
        window.getSelection().removeAllRanges(); window.getSelection().addRange(range);
        toast(t("请复制已选中的内容。","Copy the selected text."));
      }
    },"copy");
  }
  const guidance = {
    review:["请查看检查范围、改动和复核意见，再判断是否收下。","Inspect the checks, changes and review before deciding."],
    answer:["这是只读的回答：没改文件，也没跑检查。看过回答再决定。","A read-only answer: it changed no files and no check ran. Read it, then decide."],
    unverified:["验证不完整。请先补齐检查或复核，必要时退回。","Verification is incomplete. Get the missing checks or review first, or return the work."],
    partial:["助手只完成了一部分。核对剩余工作，再从原任务接手。","Only part was delivered. Check the remaining work before resuming."],
    rework:["检查或复核有问题，或证据不全。请先核对复核意见和文件差异，修好或补查后再验收。","Checks or review failed or are incomplete. Inspect the findings and file changes, then fix or verify the work first."],
    blocked:["核对依赖、环境或未合入的工作分支，再继续。","Check dependencies, environment or outstanding worktree changes."],
    stale:["无法确认是否仍在写文件。先核对原进程和工作目录，避免重复启动。","The original writer may still be active. Inspect its process and workspace before restarting."],
    conflict:["运行、账本或队列记录不一致。请先在原项目核对。","Run, ledger or queue records disagree. Reconcile them in the original project."],
    quota:["上次执行因额度、预算或容量停下。先确认原进程已停止，再按运行号接手。","Interrupted by quota, budget or capacity. Confirm the original writer stopped before resuming this run."],
    accepted:["已记录当时的人工验收。当前文件、合并和发布状态需要另行核对。","The recorded human verdict covers this run. Current files, merge and release are separate."],
    rejected:["已记录退回决定。没有自动派发返工。","Return recorded. No new run was started."],
    undo_partial:["仍有文件未还原。请先核对下方的撤销记录。","Some files remain. Inspect the undo record below."],
    undo_unknown:["无法读取完整的撤销记录。请核对工作目录和原始记录。","The undo record is unreadable. Inspect the files and the original record."],
    undone:["在它干活的文件夹里，这次运行的改动已撤销。","This run was undone in the folder it worked in."],
    queued:["尚未执行。请在原队列查看前置条件。","Not running yet. Review prerequisites in the queue."],
    running:["运行记录或心跳最近有更新。心跳只表示进程有响应。","Recent run record or heartbeat. A heartbeat indicates liveness only."],
    history:["这是较早的记录。请在最新一轮核对进度和验收。","Earlier record. Check the latest attempt before deciding."]
  };
  // Finished work not merged yet, as far as ccx knows (the server says which): what is missing, and how.
  function guide(r) {
    if (r.answer_with && r.status!=="history") return t("它停下来问：","It stopped to ask: ")+(r.question || r.title)+
      (r.answer_with.includes("--brief-file FILE")
        ? t(" 回答以后它才接着做。请把回答写进一个文本文件，再在它的项目里打开命令行，输入这条命令，把 FILE 换成那个文件的路径："," It goes on when you answer. Write the answer in a text file, open a terminal in its project and type this, with the path of that file in place of FILE: ")
        : t(" 回答以后它才接着做。请在它的项目里打开命令行，把回答写进引号里："," It goes on when you answer. Open a terminal in its project and write the answer between the quotes: "))+r.answer_with;
    const incomplete = r.acceptance_hint==="coverage" ? t("检查已通过，但覆盖范围未知。请先核对测试是否覆盖本次改动。",
        "Checks passed, but coverage is unknown. Check whether the tests cover these changes first.") :
      r.acceptance_hint==="edited_tests" ? t("已有测试被修改。请先核对测试差异，确认原有要求仍被验证。",
        "Existing tests changed. Inspect the test diff and confirm the original requirements are still covered.") :
      r.review_gap && r.facts.review==="missing" && r.facts.check==="passed"
      ? t("验证不完整。检查已通过，但没有复核或按规则跳过的记录。请先补复核。",
          "Verification is incomplete. Checks passed, but no review or policy skip was recorded. Get a review first.")
      : t(...guidance.unverified);
    if (!r.to_land) return readyToAccept(r) ? t(...guidance[r.status==="unverified" ? "answer" : "review"]) : ["review","unverified"].includes(r.status) ? incomplete : t(...guidance[r.status]);
    if (r.facts.decision!=="accepted" && (r.status==="unverified" || r.acceptance_hint!=="ready"))
      return incomplete+t("没有合并记录，所以不能在这里验收。核对后要合并，请在命令行运行：",
        " There is no record of a merge, so this piece cannot be accepted here. After checking, merge it in a terminal with ")+r.to_land;
    return r.facts.decision==="accepted" ?
      t("你已经验收，但没有合并记录，改动可能还只在它自己的分支上。要合并，请在命令行运行：",
        "You accepted this piece, but there is no record of a merge: its changes may still be only on its own branch. To merge it, run in a terminal: ")+r.to_land :
      t("这一块做完了，但没有合并记录，改动可能还只在它自己的分支上，所以不能在这里验收。核对后要收下，请在命令行运行：",
        "This piece is finished, but there is no record of a merge: its changes may still be only on its own branch, so it cannot be accepted here. To keep it after checking, run in a terminal: ")+r.to_land;
  }
  // The last answer about an item (a refusal, an unknown result, a receipt), shown until the next preview.
  function noteBox(key) {
    const n = notes.get(key), p = dom("p","note"+(n ? " "+n.kind : ""), n?.text() || "");
    p.id = "draftError"; p.setAttribute("role","alert"); return p;
  }
  // What waits for the person: write a reply, or accept / return, after a preview. Nothing is written here.
  const waits = r => r.status==="asks" || r.status==="stuck";
  // "unverified" and ready: an answer that changed no files, so there was nothing to check.
  const readyToAccept = r => ["review","unverified"].includes(r.status) && r.acceptance_hint==="ready";
  function decision(r) {
    // Only a question (asks) or a stopped thread (stuck) waits for the person; any other message may be answered.
    const msg = r.source==="message", waiting = msg && waits(r), box=dom("div","panel"+(waiting?" question":""));
    box.id="decision";
    const draft = drafts.get(r.key) || {text:"", reason:"", revision:r.revision};
    if (waiting) box.append(dom("h2","",t("等你答复 ","Waiting for your reply to ")+name(r.to)+" · #"+r.message_id));
    else if (msg) box.append(dom("h2","",t("回复 ","Reply to ")+name(r.to)+" · #"+r.message_id),
      dom("p","small",t("没有在等你：这是助手发出的消息，不需要你答复。想补一句可以在这里写。",
                        "Not waiting for you: an agent's message that needs no answer. You can still add a reply here.")));
    else box.append(dom("h2","",t("等你决定","Waiting for your decision")),dom("p","small",guide(r)));
    const field = dom("label","field",msg ? t("你的回复","Your reply") : t("说明","Note")), input = dom("textarea");
    input.id = "draft"; field.htmlFor = "draft"; input.rows = 3; input.maxLength = 4000; input.value = draft.text;
    const hint = dom("p","small hint",msg ?
      t("写进本项目的留言板，回给 "+name(r.to)+"、回答 #"+r.message_id+"。对方下次读留言板时会看到；这里不知道对方读没读。",
        "Written to this project's board, to "+name(r.to)+", answering #"+r.message_id+". They see it when they next read the board; this page cannot tell whether they did.") :
      !r.actions.includes("accept") ? t("工作台这里只能退回。请写明要改什么，退回后需另行安排返工。","Here the workbench only allows a return. Write what to change, then arrange the rework separately.") :
      readyToAccept(r) && r.status==="unverified" ? t("验收请写一句你看过什么。退回时写明要改什么。","To accept, say what you looked at. For a return, describe what to change.") :
      r.status==="unverified" ? t("退回请写明要改什么。例外验收必须写明你核对了什么。","For a return, describe what to change. To accept anyway, explain what you verified.") :
      t("验收时可写下你核对了什么，版本有变化或无法核对时必填。退回时必须写明要改什么。",
        "A note is required if the version changed or cannot be checked. For a return, describe what to change."));
    hint.id = "draftHint"; input.setAttribute("aria-describedby","draftHint draftError");
    // the version as recorded now: a preview in between may have moved it on
    // a draft already removed (written, or discarded) starts again from the record as it is now
    const save = () => drafts.set(r.key,{about:about(r), text:input.value, reason:$("reason")?.value || "",
                                         revision:drafts.get(r.key)?.revision || (detail?.key===r.key ? detail : r).revision});
    input.addEventListener("beforeinput",() => { if (asked?.key===r.key && !input.selectionStart && input.selectionEnd >= asked.text.length) asked.anew = true; });
    input.oninput = () => { if (asked?.key===r.key && !input.value) asked.anew = true; save(); };
    box.append(field,input,hint);
    if (draft.text && draft.revision!==r.revision)
      box.append(dom("p","small",t("你写草稿之后这条记录有了变化。预览前请先看一眼最新内容。","This record changed after you began the draft. Check the latest before previewing.")));
    if (!msg && r.actions.includes("reject") && !r.queue_id) {      // `ccx q done` has no reason
      const reason = dom("select"); reason.id = "reason";
      reason.setAttribute("aria-label",t("退回原因（可不选）","Reason for returning (optional)"));
      for (const [key,zh,en] of [["","退回原因：不选","Reason for returning: none"],["unfinished","没做完","Unfinished"],
                                 ["wrong","做错了","Wrong"],["overreach","改了不该改的","Changed too much"],["other","其他","Other"]]) {
        const o = dom("option","",t(zh,en)); o.value = key; reason.append(o);
      }
      reason.value = draft.reason; reason.onchange = save; box.append(reason);
    }
    const buttons = [];
    const add = (verb, ...args) => { const b = button(...args); b.dataset.action = "preview"; b.dataset.verb = verb; b.disabled = !online; buttons.push(b); };
    if (msg) add("reply",t("预览回复","Preview reply"),"primary",()=>preview(r,"reply"),"message");
    const ready = r.actions.includes("accept") && readyToAccept(r);
    if (ready) add("accept",t("预览验收","Preview accept"),"primary",()=>preview(r,"accept"),"check");
    if (r.actions.includes("reject")) add("reject",t("预览退回","Preview return"),ready ? "reject" : "primary",()=>preview(r,"reject"),"back");
    if (!ready && r.actions.includes("accept")) add("accept",t("预览例外验收","Preview accepting anyway"),"",()=>preview(r,"accept"));
    box.append(actionRow(...buttons),
      dom("p","small hint",t("预览不写任何东西；确认后才写，不会启动助手，也不花钱。","A preview writes nothing; only the confirmation writes, and it starts no agent and costs nothing.")),
      noteBox(r.key), ...unsentBlocks(r.key));
    return box;
  }
  // A draft or an answer for an item that no longer offers the action: keep it visible, never write it.
  function leftover(r, target) {
    const d = drafts.get(r.key);
    if (notes.has(r.key)) target.append(noteBox(r.key));
    target.append(...unsentBlocks(r.key));
    if (d?.text) target.append(draftBlock(d.text,notes.get(r.key)?.unknown,()=>{ drafts.delete(r.key); panel(); }));
  }
  function draftBlock(text, unknown, discard) {
    const b = block(unknown ? t("你的草稿（不确定是否已写入，请先看记录）","Your draft (maybe written: check the records first)") :
      t("你的草稿（没有写入）","Your draft (not written)"),dom("pre","",text));
    b.append(actionRow(copyButton(t("复制草稿","Copy draft"),text), button(t("丢掉草稿","Discard draft"),"outline",discard,"close")));
    return b;
  }
  const unsentBlocks = (key, redraw=panel) => (unsent.get(key) || []).map(x => draftBlock(x.text,x.unknown,()=>{
    unsent.set(key,unsent.get(key).filter(y => y!==x)); redraw(); }));
  // Words about an item that left the list: nothing opens it any more, so they stand above the list.
  function strays() {
    const listed = new Set(data.tasks.map(r=>r.key));
    return [...new Set([...unsent.keys(),...drafts.keys()])].filter(k => !listed.has(k)).flatMap(k => [
      ...unsentBlocks(k,renderList).map((b,i) => named(b,unsent.get(k)[i].about)),
      ...(drafts.get(k)?.text ? [named(draftBlock(drafts.get(k).text,notes.get(k)?.unknown,()=>{ drafts.delete(k); renderList(); }),drafts.get(k).about)] : [])]);
  }
  const about = r => (projectOf(r.project)?.name || "")+" · "+(r.source==="message" ? r.thread+" · #"+r.message_id : r.title);
  const named = (b, title) => { b.firstChild.after(dom("p","small",title)); return b; };
  // What was to be written and was not (or maybe): when the box no longer holds it, it stays in sight.
  function setAside(r, was, unknown=false) {
    if (was.text && !holds(was,drafts.get(r.key)?.text || ""))
      unsent.set(r.key,[...(unsent.get(r.key) || []),{text:was.text, unknown, about:about(r)}]);
  }
  function messages(r, target) {
    const original = r.messages.find(m=>m.id===r.message_id);
    target.append(dom("p","intro",original?.text || r.title));
    if (r.actions.length) target.append(decision(r));
    else {
      const note = r.status==="answered" ?
        t("留言板已有定向答复。尚未确认对方已读。","A reply is on the board. Reader acknowledgement is unknown.") :
        t("无法核对收件人，请在原讨论中查看。","Recipient unavailable. Check the original discussion.");
      target.append(dom("p","panel",note));
      leftover(r,target);
    }
    const log=block(t("讨论记录","Discussion"));
    if (r.omitted) log.append(dom("p","small",r.omitted+t(" 条较早记录省略"," earlier messages omitted")));
    for (const m of r.messages) {
      const who = "#"+m.id+"  "+name(m.from)+" → "+m.to+(m.reply_to?" · ↩ #"+m.reply_to:"");
      log.append(event(who,m.text,m.ts?.replace("T"," ") || "",m.id===r.message_id));
    }
    target.append(log);
  }
  function evidence(r) {
    const b=block(t("验收证据","Evidence"));
    const f=r.facts;
    for (const [k,v,say] of [[t("执行","Execution"),f.execution],[t("交付","Delivery"),f.delivery],
      [t("独立检查","Check"),f.check,checked],[t("复核","Review"),f.review],[t("验收决定","Decision"),f.decision]]) b.append(line(k,(say||label)(v)));
    if (r.check) {
      if (r.check.cmd) b.append(line(t("检查命令","Command"),r.check.cmd,true));
      if (r.check.exit!=null) b.append(line(t("退出码","Exit code"),r.check.exit));
      if (r.check.weak) b.append(line(t("检查提醒","Check note"),r.check.weak));
      if (r.check.broken) b.append(line(t("检查提醒","Check note"),r.check.broken));
      if (r.check.login_hint) b.append(line(t("检查提醒","Check note"),r.check.login_hint));
      if (r.check.tail) b.append(dom("pre","",r.check.tail));
    }
    if (r.reviewer) b.append(line(t("复核人","Reviewer"),r.reviewer));
    if (r.issues.length) b.append(line(t("复核意见","Findings"),r.issues.map(x=>typeof x==="string"?x:JSON.stringify(x)).join("\n")));
    b.append(line(t("助手自述","Self-report"),r.verification || t("未提供","None")));
    if (f.decision==="unconfirmed") {
      const text = v => v==null ? label("missing") : label(v?"accepted":"rejected");
      for (const [key,caption] of [["run",t("运行回执","Run receipt")],["ledger",t("账本回执","Ledger receipt")],
                                   ["queue",t("队列回执","Queue receipt")]]) {
        if (key!=="queue" || r.queue_id) b.append(line(caption,text(r.receipts[key])));
      }
    }
    if (r.note) b.append(line(f.decision==="provisional" ? t("自动推断说明","Provisional note") : t("决定说明","Decision note"),r.note));
    const left=r.undo?.undo_left;
    if (left) {
      b.append(dom("p","small",left.group ? t("以下为整组运行遗留的文件。","Remaining files across this group of runs.") :
        t("以下文件仍需核对。","Check the following remaining files.")));
      for (const [key,caption] of [["not_undone",t("未撤销","Not undone")],["not_moved",t("未移走","Not moved")],
        ["not_restored",t("未还原","Not restored")],["new_left",t("剩余新文件","New files left")],
        ["left_untracked",t("只从 git 里拿掉","Only taken out of git")],
        ["left_ignored",t("可能原来就在（被 git 忽略等），原样留下","Maybe there before (ignored by git, for one), left")]]) {
        if (left[key]) b.append(line(caption+" · "+left[key+"_n"],left[key].join("\n"),true));
      }
    }
    if (r.files.length) b.append(reveal(t("助手列出的文件","Reported files"),r.files.join("\n")));
    if (r.checked_tree || r.end_tree || r.tracked_tree) b.append(line(t("交付指纹","Recorded tree"),r.checked_tree || r.end_tree || r.tracked_tree,true));
    if (r.run_id && r.mode==="write") {
      const diff=dom("details"); diff.id="diff";
      diff.append(dom("summary","",t("查看运行当时的差异","Show recorded diff")));
      diff.ontoggle=async()=>{
        if (!diff.open || diff.dataset.loaded) return;
        diff.dataset.loaded="yes";
        const content=dom("div","small",t("读取中…","Loading…")); diff.append(content);
        try {
          const rec=await request("/api/judge/"+r.run_id);
          content.replaceChildren();
          if (rec.mismatch) content.append(dom("p","bad",t("改动与助手列出的文件不一致。","Changes differ from the reported file list.")));
          if (rec.truncated) content.append(dom("p","small",t("差异较长，只显示一部分。","Diff truncated.")));
          if (rec.note) content.append(dom("p","small",t("快照受限 · ","Snapshot limit · ")+rec.note));
          content.append(dom("pre","",rec.diff || t("没有可显示的历史差异。","No recorded diff to display.")));
        } catch(e) { content.textContent=errorText(e); delete diff.dataset.loaded; }
      };
      b.append(diff);
    }
    return b;
  }
  function usage(r) {
    const u=r.usage, b=block(t("本次运行","This run"));
    const dollars = v => v==null ? null : "$"+Number(v).toLocaleString("en-US",{maximumFractionDigits:6});
    const prefix = t("至少 ","at least ");
    // Unknown time arrives as null. A measured zero counts, even when other attempts are missing.
    const seconds = (v, part=false) => v==null ? null : (part ? prefix : "")+v+" s";
    const least = (part, v, f) => !part ? f(v) : v ? prefix+f(v) : null;
    b.append(line(t("尝试次数","Attempts"),u.count), line(t("执行耗时","Execution time"),seconds(u.seconds,u.seconds_at_least)),
      line("Tokens",least(u.at_least,u.tokens,v=>v?.toLocaleString())),line(t("API 等价费用","API equivalent"),least(u.at_least,u.ae_usd,dollars)),
      dom("p","small",t("只统计本次运行中已结束的尝试。缺失数据保留未知。等价费用不代表订阅实际扣款。","Only finished attempts of this run count. Missing readings stay unknown. API equivalents are not subscription charges.")));
    for (const a of r.attempts) b.append(line(name(a.agent),[a.model,a.effort,seconds(a.seconds) ?? t("耗时未知","Time unknown"),
      least(a.usage_partial,a.ae_usd,dollars)].filter(Boolean).join(" · ")));
    if (r.chain) {
      b.append(block(t("记录的返工链","Recorded repair chain"),
        line(t("关联运行","Linked runs"),r.chain.runs?.join("\n"),true),line(t("复核次数","Reviews"),r.chain.reviews),
        line(t("已知等价费用","Known API equivalent"),dollars(r.chain.ae_usd)),
        dom("p","small",t("链内可能已计入本次，不能再次相加。","May include this run. Do not add it again."))));
    }
    return b;
  }
  function historyView(r) {
    const b=block(t("定位与接手","Locate and continue"),line(t("工作目录","Workspace"),r.cwd,true));
    if (r.run_id) b.append(line(t("运行编号","Run"),r.run_id,true));
    if (r.session) b.append(line(t("助手会话","Session"),r.session,true));
    if (r.started) b.append(line(t("开始","Started"),date(r.started,true)));
    if (r.kind) b.append(line(t("运行结果","Run outcome"),r.kind));
    if (r.retry_after) b.append(line(t("上次返回的重试提示","Last retry hint"),r.retry_after));
    if (r.owner_alive!=null) b.append(line(t("本机调度进程","Local ccx process"),r.owner_alive ?
      t("仍在运行，请勿重复启动","Still active. Do not restart.") : t("未找到原进程，需核对子进程","Not found. Check remaining children.")));
    if (r.activity) {
      const labels={command:t("执行命令","Command"),change:t("修改文件","File change"),message:t("助手消息","Message"),
                    read:t("读取文件","Read"),tool:t("工具调用","Tool call")};
      const phase={started:t("开始","Started"),updated:t("更新","Updated"),completed:t("结束","Ended")};
      const note=[labels[r.activity.kind],phase[r.activity.phase],r.activity.exit!=null?t("退出码 ","Exit ")+r.activity.exit:null,
        date(r.activity.ts,true)].filter(Boolean);
      b.append(line(t("最近动作","Latest action"),note.join(" · ")));
    } else if (r.facts.execution==="running") {
      b.append(line(t("最近动作","Latest action"),t("本次运行日志暂无可识别的动作","No recognized action in this run's own logs.")));
    }
    if (r.queue_id) {
      b.append(line(t("队列任务","Queue item"),r.queue_id+" · "+r.queue.status));
      for (const [key,title] of [["deps",t("前置项","Depends on")],["blocked_by",t("受阻于","Blocked by")],["worktree",t("工作树","Worktree")]]) {
        if (r.queue[key]?.length) b.append(line(title,String(r.queue[key]),true));
      }
    }
    if (r.run_id) {
      const cmd="ccx show "+r.run_id+" --full";
      const packet=[t("请先核对以下记录与原进程，勿重复开工。","Check the original process and these records before starting."),
        r.title,r.cwd,cmd,t("状态 ","Status ")+t(...statuses[r.status]),r.summary,r.next,
        t("检查 ","Check ")+checked(r.facts.check)+" · "+t("复核 ","Review ")+label(r.facts.review),
        t("决定 ","Decision ")+label(r.facts.decision),r.note].filter(Boolean).join("\n");
      b.append(actionRow(copyButton(t("复制查看命令","Copy view command"),cmd),copyButton(t("复制交接摘要","Copy handoff"),packet)),
        reveal(t("预览交接摘要","Preview handoff"),packet));
    }
    const related = block(t("关联运行","Related runs"));
    for (const x of r.related) related.append(button(x.run_id+" · "+name(x.worker)+" · "+t(...statuses[x.status]),"outline",()=>{
      clearTimeout(armed); armed = null; filter="all"; project=r.project; $("query").value=""; selected=x.key; lastList=""; renderList();
      history.replaceState(null,"","#task="+x.key);
    },"next"));
    if (r.related.length) b.append(related);
    if (r.handoffs.length) b.append(block(t("项目交接记录","Project handoffs"),...r.handoffs.map(h=>event(name(h.from)+" → "+name(h.to),h.file,date(h.ts,true)))));
    return b;
  }
  function panel() {
    const r=detail, target=$("detail");
    if (!r) { destroyStream(); return; }
    const keepStream = Boolean(
      tab === "stream" && r.run_id && !r.unreadable && r.source !== "message" &&
      window.CcxStreamSurface && activeStream && activeStreamRunId === r.run_id &&
      activeStreamHost && activeStreamHead
    );
    if (!keepStream) destroyStream();
    const typing = document.activeElement?.id==="draft" ? [$("draft").selectionStart,$("draft").selectionEnd] : null;
    render(r,target);
    if (typing && $("draft")) { $("draft").focus({preventScroll:true}); $("draft").setSelectionRange(...typing); }
  }
  function render(r, target) {
    const p=taskProject(r);
    const crumb=dom("div","crumb");
    // The folder this record lives in (its queue and board): a linked worktree's own, not its repository's.
    const home=r.home || p.path;
    const path=span(p.name+(r.thread?" / "+r.thread:""),"small"); path.title=home; crumb.append(path);
    crumb.append(copyButton(t("复制路径","Copy path"),home));
    const top=dom("div","rowtop"); top.append(badge(r),dom("time","",date(r.at,true)));
    const worker=name(r.worker), who=span(null,"person"), by=dom("div","byline");
    who.append(span(worker[0]?.toUpperCase(),"avatar "+(r.worker?.startsWith("claude")?"warm":"blue")),span(worker));
    by.append(who);
    if (r.model) by.append(span(r.model,"mono"));
    if (r.mode) by.append(span(label(r.mode)));
    if (r.caller) by.append(span(t("由 ","From ")+name(r.caller)+t(" 派发","")));
    const headNodes = [back(),crumb,top,dom("h1","",r.source==="message"?(r.thread+" · #"+r.message_id):titleOf(r)),by];
    if (r.start_project) {
      const note = r.status==="stale" ? t("后台进程已退出，未找到运行记录。","The background process exited before a run record appeared.") : t(
        "正在等首条运行记录，还不能确认 AI 是否已经开工。",
        "Waiting for the first run record. It is too early to tell whether the AI has started.");
      target.replaceChildren(...headNodes,dom("p","panel",note),
        line(t("运行编号","Run"),r.run_id,true));
      return;
    }
    if (r.unreadable) {
      target.replaceChildren(...headNodes);
      target.append(dom("p","panel",t("这条记录有字段读不了，只显示列表里的信息。请在命令行用 ccx show 查看原始记录。",
        "A field of this record cannot be read: only the list's information is shown. Use ccx show for the raw record.")));
      if (r.run_id) target.append(line(t("运行编号","Run"),r.run_id,true));
      return;
    }
    if (r.source==="message") { target.replaceChildren(...headNodes); messages(r,target); return; }
    const intro = r.summary ? dom("p","intro",r.summary) : null;
    const tabs=dom("nav","tabs");
    const tabList = [["main",t("概况","Overview")],["check",t("验收","Evidence")],["history",t("记录与接手","Handoff")],["usage",t("用量","Usage")]];
    if (r.run_id && window.CcxStreamSurface) tabList.splice(1, 0, ["stream", t("实时流","Live stream")]);
    for (const [k,title] of tabList) {
      const b=button(title,"",()=>{ tab=k; panel(); target.querySelector(".tabs [aria-pressed=true]")?.focus({preventScroll:true}); });
      b.setAttribute("aria-pressed",k===tab); b.dataset.tab=k; tabs.append(b);
    }
    if (tab==="stream" && r.run_id && window.CcxStreamSurface) {
      const streamHeader = intro ? [...headNodes, intro, tabs] : [...headNodes, tabs];
      if (activeStream && activeStreamRunId === r.run_id && activeStreamHost && activeStreamHead) {
        // Update only the header container in place so activeStreamHost stays attached (preserving scrollTop & input focus).
        activeStreamHead.replaceChildren(...streamHeader);
        if (typeof activeStream.setLang === "function") activeStream.setLang(lang);
      } else {
        const headWrap = dom("div", "detail-head");
        headWrap.replaceChildren(...streamHeader);
        const host = dom("div", "stream-host");
        target.replaceChildren(headWrap, host);
        activeStreamRunId = r.run_id;
        activeStreamHead = headWrap;
        activeStreamHost = host;
        activeStream = window.CcxStreamSurface.create(host, {
          runId: r.run_id,
          token,
          lang,
          transportName: window.CcxStreamSurface.getTransport("pty") ? "pty" : "readonly",
        });
      }
      return;
    }
    target.replaceChildren(...headNodes);
    if (intro) target.append(intro);
    target.append(tabs);
    if (tab==="usage") { target.append(usage(r)); return; }
    if (tab==="history") { target.append(historyView(r)); return; }
    if (tab==="check") target.append(evidence(r));
    if (r.actions.length) target.append(decision(r));
    else target.append(dom("p","panel",r.side_step && r.status==="history" ?
      t("这是一条会话追问。请在原任务上验收。","This exchange is a side message. Decide on the original task.") :
      r.overlap?.length ? t("相关任务仍可能写入，先核对下方运行号。","A related run may still be writing. Check its id below.") :
      r.status==="conflict" && r.checkpoint && !["matched","missing"].includes(r.checkpoint) ?
        t("任务步骤已由其他会话接手，或进度无法核对。请先查看当前任务的记录。","Another session owns this step or its checkpoint is unavailable. Check the current task.") :
        guide(r)));
    if (!r.actions.length) leftover(r,target);
    if (r.heartbeat) target.append(line(t("最近心跳","Last heartbeat"),date(r.heartbeat,true)));
    if (r.overlap?.length) target.append(line(t("请先核对仍在运行的记录","Check these unfinished runs"),r.overlap.join(", "),true));
    if (tab==="main") {
      if (r.next) target.append(block(t("剩余工作","Next step"),dom("p","",r.next)));
      if (r.brief && r.brief!==r.title) target.append(reveal(t("原始任务","Task brief"),r.brief));
      if (["quota","partial","stale","running","history"].includes(r.status)) target.append(historyView(r));
      else target.append(evidence(r));
    }
  }

  // The two steps. preview: the server reads the records again and answers what it would write; the dialog shows
  // it. commit: the one-time confirmation. A refusal keeps the draft; an unknown result never invites a retry.
  async function preview(r, action) {
    const text = $("draft")?.value ?? "", reason = action==="reject" ? $("reason")?.value || "" : "";
    const mine = asked = {key:r.key, text, anew:false};
    drafts.set(r.key,{about:about(r), text, reason:$("reason")?.value || "", revision:drafts.get(r.key)?.revision || r.revision});
    notes.delete(r.key); $("draftError").textContent = ""; $("draftError").className = "note";
    document.querySelectorAll("[data-action=preview]").forEach(b => { b.disabled = true; });
    try {
      const p = await request(api+"/prepare",{key:r.key, revision:r.revision, action, text, reason});
      if (asked !== mine) { setAside(r,mine); if (selected===r.key) panel(); return; }      // another preview was asked for since: that one is shown
      if (drafts.has(r.key)) drafts.set(r.key,{...drafts.get(r.key), revision:r.revision});   // previewed against this version
      job = {preview:p, row:r, sent:mine}; showPreview(p);
    } catch(e) {
      setAside(r,mine);
      notes.set(r.key,{text:()=>writeError(e,action), kind:"bad"});
      panel();
      if (asked === mine && ["note_required","text_required","too_long"].includes(e.message)) $("draft")?.focus();
      if (e.message==="changed") refresh(true);
    }
  }
  function showPreview(p) {
    const reply = p.action==="reply", accept = p.action==="accept";
    const answer = readyToAccept(job.row) && p.note_why==="unverified";       // needs a note like the others, but is no exception
    const exception = accept && !answer && (!!p.note_why || !readyToAccept(job.row));
    $("confirmTitle").textContent = exception ? t("确认例外验收","Confirm accepting anyway") : reply ? t("确认回复","Confirm reply") : accept ? t("确认验收","Confirm accept") : t("确认退回","Confirm return");
    const box = $("preview"); box.replaceChildren();
    box.append(line(t("项目","Project"),p.project), line(t("任务","Item"),reply ? p.thread+" · #"+p.message_id : p.title));
    box.append(line(t("对谁","To"),reply ? name(p.to)+t("（回答 #"," (answering #")+p.message_id+t("）",")") :
      t("运行 ","Run ")+p.run_id+(p.queue_id ? t("，队列 ",", queue item ")+p.queue_id : "")));
    const said = dom("div","data");
    said.append(span(t("写什么","Text"),"small"), p.text ? dom("pre","",p.text) : dom("strong","",t("（没有说明）","(no note)")));
    box.append(said);
    if (p.reason) box.append(line(t("退回原因","Reason"),({unfinished:t("没做完","Unfinished"),wrong:t("做错了","Wrong"),
      overreach:t("改了不该改的","Changed too much"),other:t("其他","Other")})[p.reason] || p.reason));
    if (accept && p.version!=="n/a") box.append(line(t("交付版本","Delivered version"),({
      same:t("现在的文件就是检查过的那一版","The files now are the checked version"),
      changed:t("现在的文件和检查时不一样","The files now differ from the checked version"),
      unknown:t("没法核对现在的文件","Cannot compare the files now")})[p.version]));
    if (accept && Object.hasOwn(noteWhy,p.note_why)) box.append(line(t("为什么要写说明","Why a note is needed"),t(...noteWhy[answer ? "answer" : p.note_why])));
    const effects = dom("ul"), ok = accept;
    const said2 = {
      board:waits(p) ? t("在项目留言板加一条你的回复。这个问题不再显示为等你答复。","Adds your reply to the project board. The question stops waiting for you.") :
                       t("在项目留言板加一条你的回复。","Adds your reply to the project board."),
      run:ok ? t("运行记录里记下：验收。","Records your verdict on the run: accepted.") : t("运行记录里记下：退回。","Records your verdict on the run: returned."),
      ledger:t("账本记一行，之后选模型时会参考。","Adds a line to the ledger, which later model choices learn from."),
      checkpoint:ok ? t("任务进度里这一步标为完成。","Marks this step done in the task checkpoint.") : t("任务进度里这一步标为失败。","Marks this step failed in the task checkpoint."),
      archive:t("按设置（sessions.archive = after_run）归档这次运行的会话。","Archives the run's session (sessions.archive = after_run)."),
      queue:ok ? t("队列里这一块标为完成，依赖它的块可以开始。","Marks the queue item done: items that depend on it can start.") :
                 t("队列里这一块标为失败，依赖它的块会被挡住。","Marks the queue item failed: items that depend on it are held.")};
    for (const w of p.writes) effects.append(dom("li","",said2[w] || w));
    if (p.action==="reject") effects.append(dom("li","",t("不会自动派返工。","No rework is started.")));
    effects.append(dom("li","",t("不会启动任何助手，不花钱。","Starts no agent and costs nothing.")));
    const what = dom("div","data"); what.append(span(t("会发生什么","What happens"),"small"), effects); box.append(what);
    // Only an accept can come without words: then there is nothing to write separately.
    const apart = p.text ? t((reply ? "回复内容" : "说明")+"要另外写（这条命令这里不会运行）。",
                             "Your "+(reply ? "reply" : "note")+" is written separately (this command is not run). ")
                         : t("这条命令这里不会运行。","This command is not run. ");
    box.append(line(t("同类命令","Same kind as"),p.cmd,true),
      dom("p","small",apart+t("确认在 "+Math.round(p.ttl_s/60)+" 分钟内有效。",
                              "The confirmation lasts "+Math.round(p.ttl_s/60)+" minutes.")));
    $("confirmError").textContent = "";
    setLabel($("cancel"),t("取消","Cancel"));
    setLabel($("commit"),exception ? t("确认例外验收","Accept anyway") : reply ? t("确认回复","Send reply") : accept ? t("确认验收","Accept") : t("确认退回","Return"));
    $("commit").className = p.action==="reject" ? "danger" : exception ? "" : "primary";
    $("commit").disabled = false; $("cancel").disabled = false;
    $("confirm").showModal(); $("cancel").focus();
  }
  function receiptText(out) {
    const again = out.repeat ? t("这次确认之前已经写过，没有再写一次。","Already written by this confirmation; not written again. ") : "";
    if (out.action==="reply") return again+t("已写进留言板（#"+out.posted.id+"，回给 "+name(out.posted.to)+"）。对方读没读，这里不知道。",
      "Written to the board (#"+out.posted.id+", to "+name(out.posted.to)+"). Whether they read it is unknown.");
    const q = out.queue_id ? t("，队列 "+out.queue_id+(out.verdict ? " 标为完成" : " 标为失败"),", queue item "+out.queue_id+(out.verdict ? " done" : " failed")) : "";
    // Written, but split pieces and what waits on this one are not up to date (the queue was locked).
    const late = out.not_updated ? t("排队里等它的活还没更新："+out.not_updated.why+"。不用再确认一次，下次 ccx q run 会补上。",
      " What waits on it in the queue is not updated yet: "+out.not_updated.why+". No need to confirm again; the next ccx q run does it.") : "";
    return again+(out.verdict ? t("已记下验收（运行 "+out.run_id+q+"）。","Accepted (run "+out.run_id+q+").") :
      t("已记下退回（运行 "+out.run_id+q+"），没有自动派返工。","Returned (run "+out.run_id+q+"). No rework was started."))+late;
  }
  async function commit() {
    if (!job || saving) return;
    saving = true;
    const {preview:p, row:r, sent} = job;
    $("commit").disabled = true; $("cancel").disabled = true;
    $("confirmError").textContent = t("正在写入…","Writing…");
    try {
      const out = await request(api+"/confirm",{nonce:p.nonce});
      const now = drafts.get(r.key), left = now ? addedTo(sent,now.text) : "";      // what was written since the preview was asked for
      if (left) drafts.set(r.key,{...now, text:left, reason:""}); else drafts.delete(r.key);
      notes.set(r.key,{text:()=>receiptText(out), kind:"good"});
      job = null; $("confirm").close(); toast(receiptText(out));
    } catch(e) {
      // Refused: nothing was written. Anything else (no answer, an unknown result): it may have been written.
      const maybe = ["receipt_unknown","queue_not_updated","stale"];         // these may have written something
      const refused = Object.hasOwn(refusals,e.message) && !maybe.includes(e.message);
      const text = () => refused || maybe.includes(e.message) ? writeError(e) : t(...refusals.receipt_unknown);
      const here = holds(sent,drafts.get(r.key)?.text || "");
      setAside(r,sent,!refused);
      notes.set(r.key,{text, kind:"bad", unknown:!refused && here});
      $("confirmError").textContent = text(); $("cancel").disabled = false;
      $("commit").disabled = true; job = null;               // never the same confirmation twice from here
      setLabel($("cancel"),t("关闭并刷新","Close and refresh"));
    } finally {
      saving = false;
      if (!$("confirm").open) refresh(true);        // the dialog closed while this was still writing
    }
  }

  async function refresh(manual=false) {
    if (fetching || saving || $("confirm").open || !manual && composing?.isConnected) { force ||= manual; return; }
    fetching=true;
    try {
      const next=await request(api);
      if (!data) {
        lang=storage("localStorage","ccx-lang") || next.lang || lang;
        if (initial && next.tasks.some(r=>r.key===initial[1])) body.classList.add("showItem");
        else if (initial) toast(t("未找到该任务，已显示当前列表。","That task is unavailable. Showing the current list."));
      }
      const sig=JSON.stringify([next.projects,next.tasks,next.seen,next.asks]);
      const redraw=manual || !online || sig!==lastIndex;
      data=next; lastIndex=sig;
      if (redraw) shell();
      connection();
      if (redraw) renderList();
    } catch(e) {
      connection(e);
      if (!data) $("tasks").replaceChildren(empty(t("未能连接","Unavailable"),errorText(e),"warning"));
    } finally {
      fetching=false;
      if (force && !$("confirm").open) { force=false; refresh(true); }
    }
  }
  $("refresh").onclick=()=>refresh(true);
  $("seenbtn").onclick=seenClick;
  $("commit").onclick=commit;
  $("cancel").onclick=()=>{ if (!saving) $("confirm").close(); };
  $("confirm").oncancel=e=>{ if (saving) e.preventDefault(); };          // Esc: like Cancel, never mid-write
  $("confirm").onclose=()=>{ if (job) setAside(job.row,job.sent); job=null; panel(); refresh(true); $("draft")?.focus({preventScroll:true}); };
  $("query").oninput=renderList;
  $("projectQuery").oninput=()=>{ if (data) sidebar(data.tasks.filter(r=>!project || r.project===project)); };
  $("skip").onclick=e=>{ e.preventDefault(); body.classList.remove("showMenu","showItem"); $("tasks").focus(); };
  $("language").onclick=()=>{
    lang=lang==="zh"?"en":"zh"; storage("localStorage","ccx-lang",lang);
    $("toast").hidden=true;                       // a passing message in the old language: put it away
    shell(); lastList=""; renderList(); panel(); refresh(true);
  };
  $("theme").onclick=()=>{
    dark=!dark; storage("localStorage","ccx-desk-theme",dark?"dark":"light"); shell();
  };
  $("menu").onclick=()=>{ body.classList.toggle("showMenu"); body.classList.remove("showItem"); };
  document.addEventListener("keydown",e=>{
    if (saving && e.key==="Escape") { e.preventDefault(); e.stopPropagation(); return; }
    if ($("confirm").open || e.defaultPrevented || e.isComposing || e.keyCode===229 || composing?.isConnected ||
        ["INPUT","SELECT","TEXTAREA"].includes(e.target.tagName)) return;
    if (e.key==="/" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault(); body.classList.remove("showMenu","showItem"); $("query").focus();
    }
    if (e.key!=="Escape" || e.repeat) return;
    if (body.classList.contains("showMenu")) {
      body.classList.remove("showMenu"); $("menu").focus();
    } else if ($("detail").contains(e.target) || (body.classList.contains("showItem") && !$("list").offsetWidth)) {
      returnToTasks();
    }
  });
  document.addEventListener("visibilitychange",()=>{ heartbeat(); if (!document.hidden) refresh(); });
  shell(); $("tasks").replaceChildren(empty(t("正在读取项目","Loading projects"),"","layers"));
  heartbeat(); refresh(true);
  setInterval(heartbeat,10000);
  setInterval(()=>{ if (!document.hidden) refresh(); },5000);
})();
