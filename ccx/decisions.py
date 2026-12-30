"""Queue questions. An unanswered question on the piece is itself the hold."""
import os
import uuid
from pathlib import Path

from . import queue, queuecopy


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


def question_key(q: dict, item: dict, question: dict) -> str:
    """A legacy ask may have no hold id, or inherit one from an earlier update."""
    return queue.request_digest([q["journal_id"], item["id"], item.get("added"), item.get("hold_id"), item.get("run"),
                                 q["question_events"][item["id"]], question])


def _journal(owner: os.stat_result | None, source: os.stat_result | None, head: dict) -> tuple:
    # Folder numbers may be reused across devices even when the shared copy has not moved. No folder: the questions are
    # still shown, and no answer can match them until it is back.
    node, dev = (owner.st_ino, owner.st_dev) if owner else (None, None)
    return node, dev, queuecopy.journal_id(source, head if head.get("ev") == "queue" else {"node": node})


def question_queue(root: Path, source: os.stat_result | None, events: list[dict], owner: os.stat_result | None,
                   *, before_takeover: bool = False) -> dict:
    """Use the same journal identity for the displayed rows and the answer under the lock."""
    question_events = {}
    q = queue.from_events(root, events, question_events=question_events)
    if q["items"]:
        q["question_events"] = question_events
        # Before takeover the folder and file we opened count, never a header in the project's own file.
        q["journal_id"] = _journal(owner, source, {} if before_takeover else events[0])
    return q


def decide(root: Path, question_id: str, answer: str, *, expected: str | None = None) -> dict:
    if not root.is_dir():                        # the lock would make an empty folder there
        raise ValueError(f"the folder {root} is not there now")
    with queue._lock(root) as held:
        owner = root.stat()
        source, events, original_lines = queue.journal_events(root)
        q = question_queue(root, source, events, owner)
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
            if question_key(q, item, question) != expected:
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

        def check():
            if not held() or not os.path.samestat(owner, root.stat()):
                raise ValueError("answer_conflict")

        target = source

        def check_source(opened, head, lines, *, rewritten=None):
            nonlocal target
            check()
            # Every attempt to replace the header must still see the original. Only the append uses the new file.
            before = source if rewritten is not None else target
            # A sync can preserve size and mtime. Keep the lines behind the checked question even across a move.
            if (before is None or opened is None or not queuecopy.same_version(before, opened)
                    or _journal(owner, opened, head) != q["journal_id"] or lines != original_lines):
                raise ValueError("answer_conflict")
            if rewritten is not None:
                target = rewritten

        queue._append_many(root, [{"ev": "update", "id": i, "questions": questions}], check, check_source=check_source)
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
