"""Queue questions. An unanswered question on the piece is itself the hold."""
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
        queue._append(root, {"ev": "update", "id": i, "questions": [*item.get("questions", []), asked]})
        return asked


def decide(root: Path, question_id: str, answer: str) -> dict:
    with queue._lock(root):
        items = queue.load(root)["items"]
        piece, sep, number = question_id.strip().partition(".")
        i = queue.norm_id(piece, items)
        question_id = i + sep + number
        questions = items.get(i, {}).get("questions", [])
        question = next((q for q in questions if q["id"] == question_id), None)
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
