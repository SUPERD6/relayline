"""Evidence for `ui --changes` (#1316). Never interpret a title, summary or answer as a result or a command."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from . import agents, board, gitconfig, holds, ledger, viewdata, viewreader
from .assessment import failed_anyway, not_verified


def _decision(entry, summary):
    """Only a real pending question or an addressable board request has a reply command."""
    row = entry.row
    question, options, command = None, [], None
    if pending := row.get("held"):
        question = pending.get("question")
        choices = pending.get("options")
        if isinstance(choices, list) and all(isinstance(o, str) for o in choices):
            options = choices
        qid = pending.get("id")
        if (isinstance(qid, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*\.[1-9][0-9]*", qid)
                and qid.split(".")[0] == row.get("queue_id")):
            command = f"ccx q decide {qid} --answer <text> --cwd <cwd>"
    elif row.get("question"):
        question, command = row["question"], row["answer_with"].replace('"..."', "<text>").replace("--brief-file FILE", "<text>")
    elif entry.parent and row["status"] == "asks":
        question = viewdata.said(entry.parent.get("text"))
        mid = row["message_id"]
        if "reply" in row["actions"] and type(mid) is int and mid > 0:
            command = f"ccx reply {mid} <text> --cwd <cwd>"
    if not isinstance(question, str) or not question.strip():
        question = command = None
    return {"state": "needs_you", "summary": summary, "question": question, "options": options,
            "answer_command": command}


def _unknown():
    return {"state": "unknown", "summary": "现有记录无法确认进展"}


def _stuck(reason, basis, since, now):
    if not ledger.is_finite_num(since) or not 0 < since <= now:
        return _unknown()
    return {"state": "stuck", "summary": reason, "stuck_reason": reason, "stuck_basis": basis, "stuck_since": since}


def _needs_lead(rec, facts):
    # receipt.compact derives needs_lead at print time. Read its stored signals, never run compact or parse its prose.
    review, check = rec.get("review"), rec.get("check")
    return (rec.get("needs_lead") or rec.get("max_usd")
            or rec.get("repo_settings_stop") or rec.get("repo_settings_changed")
            or rec.get("repo_settings_not_compared")
            or rec.get("kind") in ("needs_lead", "needs_write", "check_baseline_failed", "check_broken",
                                   "no_answer", "no_changes", "env", "review_failed", "main_moved", "changed_outside")
            or facts.get("review") == "issues"
            or isinstance(check, dict) and check.get("sensitivity") == "insensitive"
            or isinstance(review, dict) and (
                review.get("verdict") == "not-run" and (review.get("same_vendor") or facts.get("review") == "missing")
                or review.get("review_mode") == "tests" and review.get("verdict") == "unknown"
                or rec.get("first_review") and review.get("verdict") in ("not-run", "unclear")))


def _state(p, entry, now):
    row, item, rec = entry.row, entry.item or {}, entry.record or {}
    status, facts = row["status"], row.get("facts", {})
    if status in ("history", "conflict", "undone", "undo_unknown", "undo_partial", "rejected"):
        return _unknown()
    if status == "asks" or row.get("held"):
        return _decision(entry, "有问题等你回答")
    if status == "stuck" and entry.parent:
        return _stuck("讨论已达到连续发言上限", "board_limit", row.get("at"), now)
    if status == "stale" and not rec and row.get("owner_alive") is False:
        return _stuck("后台进程已退出，未找到运行记录", "process_gone", row.get("at"), now)
    if facts.get("execution") == "running":
        if status == "running":
            return {"state": "running", "summary": "任务正在进行"}
        if status == "stale":
            at = max(row.get("heartbeat") or 0, row.get("at") or 0, (row.get("activity") or {}).get("ts") or 0)
            if row.get("owner_alive") is False:
                return _stuck("未检测到负责这项任务的进程", "process_gone", at, now)
            if now - at >= viewdata.STALE_MIN * 60:
                return _stuck("很久没有新的运行记录或心跳", "inactive", at, now)
        return _unknown()
    if (item.get("status") in ("unverified", "needs_write") or item.get("needs_approval") is True
            or item.get("status") == "done" and item.get("worktree") and not item.get("merged")):
        return _decision(entry, "队列中的任务等你决定")
    if status != "accepted" and rec.get("git_held") and (gitconfig.not_kept(rec)                       # #1656
                                                         or holds.held(rec.get("cwd"), "git")):
        return _decision(entry, "这次运行改了会让 git 自己跑程序的设置，ccx 在这个仓库停手了，等你看过放行")
    if status != "accepted" and _needs_lead(rec, facts):
        return _decision(entry, "审查发现问题，等你决定" if facts.get("review") == "issues" else "任务需要你核实或决定")
    if item.get("status") == "failed":
        return _stuck("队列记录显示任务已失败", "failure", item.get("updated"), now)
    if facts.get("execution") != "finished" or rec.get("stop_requested"):
        return _unknown()
    if facts["check"] == "failed" or rec.get("ok") is False or facts["delivery"] == "failed":
        # 'ts' is the start, not the failure time. Use the timestamp of the record that documents the failure.
        try:
            at = (p.runs / row["run_id"] / "run.json").stat().st_mtime
        except OSError:
            return _unknown()
        return _stuck("检查未通过" if facts["check"] == "failed" else "任务执行失败", "failure", at, now)
    if status != "accepted" and rec.get("git_config_changed"):              # #1656
        return _decision(entry, "这次运行期间仓库的 git 配置变了，等你看一眼")
    if (status not in ("unverified", "review", "accepted") or facts["delivery"] != "done" or rec.get("ok") is not True
            or rec.get("kind") not in (None, "ok", "ok_self_checked")
            or facts["check"] not in ("passed", "self_checked", "weak", "unconfirmed", "missing")
            or facts["review"] not in ("passed", "missing", "skipped", "not-independent", "part")):
        return _unknown()
    if not_verified(rec):                         # #2380: also when another company reviewed it
        return {"state": "said_done", "summary": "助手报告已完成，但检查" + ("的报告里有测试没过" if failed_anyway(rec) else "没测到这次改动") + "，还没核实"}
    if rec.get("kind") != "ok_self_checked":
        if facts["check"] == "passed":
            return {"state": "checked", "summary": "任务已完成，检查通过"}
        if facts["review"] == "passed":
            review = rec["review"]
            # assessment.review_status allows older passes with no independence flag. The spoken result
            # needs an explicit positive signal, never an inference from a missing same_vendor marker.
            if any(k in review and type(review[k]) is not bool for k in ("independent", "same_vendor")):
                return _unknown()
            if review.get("independent") is True:
                if review.get("same_vendor"):
                    return _unknown()
                return {"state": "checked", "summary": "任务已完成，独立审查通过"}
    return {"state": "said_done", "summary": "助手报告已完成，尚未独立验证"}


def _event(p, entry, now) -> dict:
    """Bind a receipt to a row and its evidence, never to poll time, page or an agent's self-report."""
    row, rec, item = entry.row, entry.record or {}, entry.item or {}
    worker = row.get("worker") or ""
    agent = board.vendor_of(worker) if entry.parent else worker
    if agent not in agents.NAMES and agent not in board.VENDORS:
        agent = "unknown"
    info = _state(p, entry, now)
    # A heartbeat on a running job isn't news. Once idle, the last activity identifies *which* quiet period.
    idle = info["stuck_since"] if info.get("stuck_basis") == "inactive" else None
    review = rec.get("review") if isinstance(rec.get("review"), dict) else {}
    identity = [row["key"], row.get("run_id"), row["status"], row.get("facts"), row["marks"], agent,
                rec.get("kind"), rec.get("ts"), item.get("status"), item.get("updated"),
                review.get("ended_at"), (entry.verdict or {}).get("ts"), idle,
                info["state"], info.get("stuck_basis"), info.get("question"), info.get("options")]
    event_id = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]
    return {"event_id": event_id, "agent": agent, **info}


def _scratch_roots(p):
    """Like viewdata.scratch_roots, but don't create tempfile's test file on a cold poll."""
    if tempfile.tempdir is not None:
        candidates = [os.fsdecode(tempfile.tempdir)]
    else:
        # CPython's platform-specific search order, *before* it tries writing. Other interpreters: environment only.
        candidates = (tempfile._candidate_tempdir_list() if hasattr(tempfile, "_candidate_tempdir_list")
                      else [os.getenv(k) for k in ("TMPDIR", "TEMP", "TMP")])
    for name in candidates:
        if name and os.path.isdir(name) and os.access(name, os.W_OK):
            root, hub = Path(name).resolve(), p.hub.resolve()
            return [] if hub.is_relative_to(root) else [root]
    return []


def collect(p, project, days):
    """Decorate just the command's rows. The page's three fingerprints and its write rules stay untouched."""
    from . import workbench
    index, entries = workbench.collect(viewreader.Reader(p, keep_last=False, wait=3), project, days, scratch=_scratch_roots(p))
    for entry in entries.values():
        entry.row["event"] = _event(p, entry, index["generated"])
    return index
