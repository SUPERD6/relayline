"""Queue questions. An unanswered question on the piece is itself the hold."""
import os
import uuid
from pathlib import Path

from . import queue


def _line(text: str) -> str:
    if not text.strip() or text.splitlines() != [text]:
        raise ValueError("questions, options and answers must each be one non-empty line")
    return text


def new(item: dict, question: str, options=()) -> dict:
    """The next question on a piece, not written yet."""
    return {"id": f"{item['id']}.{len(item.get('questions', [])) + 1}", "question": _line(question), "options": list(options)}


def hold(root: Path, piece: str, question: str, options: str | None) -> dict:
    choices = [_line(s.strip()) for s in options.split(",")] if options is not None else []
    with queue._lock(root):
        items = queue.load(root)["items"]
        i = queue.norm_id(piece, items)
        if i not in items:
            raise ValueError(f"no piece {i} in this queue")
        item = items[i]
        if item["status"] == "unverified":
            raise ValueError(f"{i} is unverified. Review the work, then `ccx q accept {i}`")
        if item["status"] not in queue.QUESTION_STATES:
            raise ValueError(f"{i} is {item['status']}, not waiting for dispatch")
        if pending := queue.open_question(item):
            raise ValueError(f"{i} already waits on {pending['id']}")
        asked = new(item, question, choices)
        # Unlike a question from a run, a manual hold has no unique run id. A new queue can reuse even q1.1.
        queue._append(root, {"ev": "update", "id": i, "hold_id": uuid.uuid4().hex,
                             "questions": [*item.get("questions", []), asked]})
        return asked


def question_key(item: dict, question: dict, journal_id: tuple | None) -> str:
    """Bind a displayed question to its piece and originating hold or run, including older holds without an id."""
    return queue.request_digest([journal_id, item["id"], item.get("added"), item.get("hold_id"), item.get("run"), question])


def question_queue(root: Path, source: os.stat_result | None, events: list[dict], node: int | None = None) -> dict:
    """The copy names its project by folder number. A pre-copy queue keeps that number on first takeover.
    A reset can reuse both the folder and every event, so also bind it to the file the events came from."""
    q = queue.from_events(root, events)
    if not q["items"]:
        return q
    if node is None and events[0].get("ev") == "queue":
        node = events[0].get("node")
    q["journal_id"] = (node,)
    first = next((e for e in events if e.get("ev") != "queue"), {})
    said = first.get("confirmed")
    reset = isinstance(said, dict) and said.get("ok") and said.get("ids") == ["deleted"]
    if source and (reset or not node):
        q["journal_id"] = node, source.st_dev, source.st_ino, getattr(source, "st_birthtime_ns", None), first.get("ts")
    return q


def decide(root: Path, question_id: str, answer: str, *, expected: str | None = None) -> dict:
    with queue._lock(root):
        if expected is None:
            q = queue.load(root)
        else:
            source, events = queue.journal_events(root)
            q = question_queue(root, source, events)
        items = q["items"]
        piece, sep, number = question_id.strip().partition(".")
        i = queue.norm_id(piece, items)
        question_id = i + sep + number
        item = items.get(i, {})
        questions = item.get("questions", [])
        question = next((asked for asked in questions if asked["id"] == question_id), None)
        if expected is not None:
            if not question or queue.open_question(item) is not question:
                raise ValueError("answer_conflict")
            if question_key(item, question, q.get("journal_id")) != expected:
                raise ValueError("answer_conflict")
        if not question:
            raise ValueError(f"unknown question {question_id}")
        as_shown = shown(question)["options"]
        if answer not in question["options"] and as_shown.count(answer) == 1:         # taken from where secrets are masked
            answer = question["options"][as_shown.index(answer)]
        if "answer" in question:
            if question["answer"] != answer:
                raise ValueError("answer_conflict")
            return {**question, "already_answered": True}
        if question["options"] and answer not in question["options"]:
            raise ValueError("answer must be one of: " + ", ".join(as_shown)
                             + (" (several are shown as that: give the whole text of the one)" if answer in as_shown else ""))
        question["answer"] = _line(answer)
        queue._append(root, {"ev": "update", "id": i, "questions": questions})
        return question


def require_answered(item: dict) -> None:
    if pending := queue.open_question(item):
        qid = pending["id"]
        raise ValueError(f"{item['id']} waits on {qid}. Answer first with `ccx q decide {qid} --answer <text>`")


def held(q: dict) -> dict:
    return {i: pending for i, it in q["items"].items() if (pending := queue.open_question(it))}


def shown(question: dict) -> dict:
    """The question as a list or a page has it: like the record, with secrets masked."""
    from .transcript import redact_words
    return {**question, **{k: redact_words(question[k], commits=True) for k in ("question", "answer") if k in question},
            "options": [redact_words(x, commits=True) for x in question.get("options") or []]}


def describe(question: dict) -> str:
    question = shown(question)
    choices = f" ({', '.join(question['options'])})" if question["options"] else ""
    return f"{question['id']}: {question['question']}{choices}"


def answers(questions: list[dict]) -> str:
    return "".join(f"\n\nQuestion: {q['question']}\nAnswer: {q['answer']}" for q in questions)
