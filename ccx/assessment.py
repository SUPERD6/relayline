"""Read-only interpretation of stored run evidence (#1134, #1175). Never executes a check, writes a file,
changes a record or grants an action. Every function takes one run record as read from `runs/<id>/run.json`
and never raises on a malformed one: what it cannot read is "unknown".

positive_self_report(text) -> bool
    True only when every non-blank line of the self-report is, in full, a passing pytest summary
    ("8 passed in 0.12s", "5 passed, 2 skipped", "==== 5 passed in 1.2s ====", "Ran pytest -q tests/x.py: 12
    passed in 0.4s"; the "Ran" prefix names only pytest, options from a fixed set and paths or node ids that look
    like real ones, see _RAN_OPTION and _RAN_PATH_SHAPE) or a bare pass word
    ("passed", "pass", "ok", "pytest -q passed", "tests passed", "pytest 通过"). An allow-list: anything else is not
    positive, so "8/10 passed", "only 2 passed", "8 passed, 1 failed" and "8 passed; 2 timed out" are
    not. For provisional routing learning and session auto-archive only: never a check result, a verdict, or
    permission to merge.

check_status(record) -> str          the check ccx itself ran
    "missing"       no ccx check
    "passed"        it passed
    "self_checked"  it passed, but only on tests the sub-agent wrote or changed (kind ok_self_checked)
    "unconfirmed"   the command ended well, but it ran no test, nothing shows that one ran, or its report says that one
                    failed (`none_ran`, `unconfirmed`, #2314: ccx/testsran.py). Never a pass: somebody looks at the work and says so
    "weak"          it passed, but the check is weak: a check that passed wrong work before (J7), an unchanged
                    tree, tests the sub-agent edited (basis_changed), or a program from the folder the sub-agent
                    worked in (`program_from_task_dir`, `programs_passed_over`, #774: ccx/check_programs.py)
    "failed"        it failed (kind check_failed / check_baseline_failed, or a non-zero exit)
    "broken"        the command tested nothing (kind check_broken)
    "unknown"       stopped, never started, or fields of the wrong type

review_status(record) -> str         the independent review
    "missing"       no review, or none could run because no usable reviewer from another vendor exists
    "passed"        it finished and passed
    "not-independent"  it passed, but a session of the same vendor as the sub-agent did it (#1315): evidence like a
                    missing review, never the independent review an automatic merge needs
    "issues"        it found issues (kind review_issues / review_failed)
    "skipped"       the review policy skipped it
    "not-run"       it was due but did not run (an error, the --max-usd cap, `ccx stop`)
    "owed"          it was due, nobody could give one, and ccx makes it later ([review] late, ccx/owed.py): not done
    "mutual"        two companies wrote the change and each passed the part the other wrote: finished, but no review of
                    the whole by somebody who had no hand in it, so never the review an automatic merge needs. Under the
                    person's yes to a list it counts for its piece (nod.each_other), when each_by_another
    "part"          it passed, but it saw only what this run changed: files that earlier runs of the same work left changed
                    (`files_before`, as somebody edited or committed in between, or ccx did) were not in it. Counts as a missing one
    "unknown"       unclear, downgraded, partial, or fields of the wrong type
    "issues" also when an earlier run of the same work was found to have problems and no review has seen it since
    (open_issues): this run may well have passed its own

open_issues(record) -> dict | None    those problems, {"run", "by", "issues", "joined"} as `open_before` was written when the
    run began (ccx/wholejob.py). A review that saw that work again (`joined`) has the word instead, and a person's yes to
    that run before this one began had settled them
review_of(record) -> dict             `record["review"]` as whoever shows a run should have it, with what the record says of
    the work before this run: the bare `review` is only about this run's own part

review_shown(review) -> str           what to show for `record["review"]`, the one place that decides when a review may
    read as passed (#1796): its verdict as recorded ("none" without one), except a "pass" that review_status does not
    count, which gives that status ("not-independent", "mutual", "issues" or "unknown"), and "owed". Every page,
    receipt and hand-over takes its word from here or from review_word, never from `verdict` alone
review_word(review) -> str            the same for a line of text: such a pass keeps its "pass" and says why it does not
    count, "pass (not independent: counts as not reviewed)"; "not reviewed yet" and "reviewed by each other" are whole

each_by_another(record) -> bool        a "mutual" review whose record names for each part who wrote it and who reviewed it, never the
    same one; each part passed, or its problems were fixed and the fix passed with somebody who did not write that (`fixed_in`). Only
    when nothing that earlier runs of the same work did is left out (`all_of_it`, latereview._all_of_it)

given_up(record) -> bool               the work was rejected or put aside (a soft verdict does not count)

assess(record, *, current_tree=None) -> dict, always these seven keys:
    {"version": 1,
     "execution": the record's `state` ("running", "finished", "stopped", ...) or "unknown",
     "delivery":  the result's `status` ("done", "partial", "blocked", ...) or "unknown",
     "check":     check_status(record),
     "review":    review_status(record),
     "decision":  "pending" | "provisional" (a soft verdict) | "accepted" | "rejected",
     "revision":  "same" | "changed" | "unknown" (`checked_tree` against `current_tree`; unknown if either is
                  missing: missing version information never means the tree matches)}
    A record that is not a dict gives "unknown" for every key but "version".
    Outputs carry it, computed when read and never stored back, as `assessment` (#1134 step 2): the `ccx run`
    receipt and `ccx show`, `ccx autonomy merge`, `ccx q accept` and the rows of `ccx q run` / `q resume`. Their
    old fields (`ok`, `state`, `status`, exit codes) keep their meaning; where a caller's own reading and this one
    differ, the caller takes the stricter one (the table is in #1134).

why_stop(assessment, *, ok) -> str | None   "the previous step did not pass: does the next one run?" (for #917)
    `ok` is the previous step's receipt `ok`. None: the next step may run. Otherwise one line saying why not, in
    this order: not an assessment of version 1; execution not "finished"; decision "rejected"; decision "accepted"
    (the lead's verdict) lets it run whatever else says; `ok` not True; delivery not "done"; check not one of
    "passed", "self_checked", "weak", "unconfirmed", "missing"; review not one of "passed", "missing", "skipped", "not-independent", "mutual",
    "part". An allow-list:
    a value added later, or a missing key, stops it. No check and no review, a weak or self-written check, a
    provisional decision and an unknown revision do not stop it: this answers "did it fail or stay unfinished",
    not "was it verified".

receipt_ok(record) -> bool           the `ok` of a receipt and of `ccx show`: may a reader who looks at nothing else take
    the run as having gone well? False for whatever exit_ok refuses, a sub-agent that said blocked or failed, an
    environment problem, a check that failed (new or old failures) or tested nothing, and open_issues. True is still not a verdict.
exit_ok(record) -> bool              does `ccx run` / `resume` exit with 0? The one function here that needs a record with
    an `ok` and raises without it.
"""
from __future__ import annotations

import re

from .gitpaths import worktree_repo
from .printed import file_name, is_run_id

# ccx/review.py and ccx/review_tests.py write this when no usable reviewer from another vendor exists (only one
# vendor's CLI installed, or the others have no usable rung configured): no review was possible, which is the
# same as no review being asked for (not a review that broke).
NO_REVIEWER = "no reviewer from another vendor installed"
KEPT_OUT = "nobody can review it but "                # who is there was to take no part in the job (joblimits.py): the same

# The optional "Ran pytest <arguments>: " prefix (fewer accepted rather than more). Arguments are separated by
# single spaces and each must be one of:
#   - an option from this fixed set: -q -qq -x -v -vv -s --no-header --disable-warnings, --maxfail=<number>,
#     --tb=<short|long|line|no|native|auto>. Nothing else (-k, -m, any option with a free value);
#   - a path or node id: letters, digits, "_", ".", "-", "/", "\", "[", "]", with ":" only as "::". The part before
#     any "::" must end in ".py", or have a "/" or "\" between two non-empty parts, or be exactly test, tests, test/
#     or tests/; no part between slashes may be all digits ("8/10", "2/10").
#     A word with only dots ("a.b.c", "e2e.timeout"), only a trailing slash ("failed/") or "a::failed" does not count.
# Deliberately conservative: a Windows path with a drive letter ("C:\x\test_a.py"), "pytest ." and "--maxfail 1"
# (value after a space) are also not positive. Known limit: a word that is itself a valid path, such as
# "tests/failed" or "failed.py", cannot be told apart from a real one and still counts.
_RAN_OPTION = re.compile(r"-(?:qq?|x|vv?|s)|--no-header|--disable-warnings|--maxfail=[0-9]+"
                         r"|--tb=(?:short|long|line|no|native|auto)")
_RAN_PATH = re.compile(r"(?!-)[\w.\-/\\\[\]]+(?:::[\w.,\-\[\]]+)*")
_RAN_PATH_SHAPE = re.compile(r"tests?[/\\]?|.*\.py|.*[^/\\][/\\][^/\\].*")
_ALL_DIGITS_PART = re.compile(r"(?:^|[/\\])[0-9]+(?=[/\\]|$)")
# pytest's own summary line: "N passed", then only outcomes that are not failures, then the duration.
_PYTEST_SUMMARY = re.compile(
    r"(?:=+ )?[1-9][0-9]* passed"
    r"(?:, [0-9]+ (?:skipped|deselected|xfailed|xpassed|warnings?))*"
    r"(?: in [0-9]+(?:\.[0-9]+)?s)?(?: =+)?")
_PASSED_WORD = re.compile(r"(?:(?:python -m )?pytest(?: -q)? |tests? )?(?:pass(?:ed)?|ok|通过)")


def _ran_argument(arg: str) -> bool:
    if _RAN_OPTION.fullmatch(arg):
        return True
    if not _RAN_PATH.fullmatch(arg):
        return False
    path = arg.split("::")[0]
    return bool(_RAN_PATH_SHAPE.fullmatch(path)) and not _ALL_DIGITS_PART.search(path)


def _summary_line(line: str) -> bool:
    if line.startswith("ran ") and ": " in line:
        prefix, line = line.split(": ", 1)          # node ids hold "::", never ": "
        words = prefix.split(" ")[1:]
        words = words[2:] if words[:2] == ["python", "-m"] else words
        if not words or words[0] != "pytest" or not all(_ran_argument(w) for w in words[1:]):
            return False
    return bool(_PYTEST_SUMMARY.fullmatch(line))


def positive_self_report(text: object) -> bool:
    """See the module docstring. Free prose is never read for meaning: a line either is a passing summary
    in full, or the whole report is not positive."""
    if not isinstance(text, str):
        return False
    lines = [line.strip() for line in text.casefold().splitlines() if line.strip()]
    return bool(lines) and all(_summary_line(line) or _PASSED_WORD.fullmatch(line) for line in lines)


def check_status(record: object) -> str:
    """See the module docstring. Independent of execution, review and the lead's decision."""
    if not isinstance(record, dict):
        return "unknown"
    check = record.get("check")
    kind = record.get("kind")
    if kind in ("check_failed", "check_baseline_failed"):
        return "failed"
    if kind == "check_broken":
        return "broken"
    if check is None:
        return "missing"
    if not isinstance(check, dict) or check.get("stopped") or check.get("started") is False:
        return "unknown"
    if check.get("broken") or check.get("status") == "check_broken":
        return "broken"
    if check.get("passed") is False or check.get("status") == "check_failed":
        return "failed"
    code = check.get("exit")
    if code is not None and type(code) is not int:
        return "unknown"
    if code:
        return "failed"
    if check.get("passed") is not True or check.get("status") not in (None, "ok", "passed", "pass", "done"):
        return "unknown"
    covers = check.get("covers") or {}
    if not isinstance(covers, dict):
        return "unknown"
    # covers.unknown is normal for every non-Python command. It describes test discovery,
    # not the exit status of the command the person explicitly requested.
    if not_seen_to_run(check):
        return "unconfirmed"
    if (check.get("weak") or check.get("unchanged_tree") or check.get("basis_changed")
            or covers.get("basis_changed") or task_program(check)):
        return "weak"
    if kind == "ok_self_checked" or check.get("basis") or covers.get("self_authored"):
        return "self_checked"
    return "passed"


def not_seen_to_run(check: dict) -> str:
    """Why a check that passed is no result (#2314): it ran no test, nothing shows that one ran, or its report says that one
    failed (ccx/testsran.py). "" otherwise."""
    return str(check.get("none_ran") or check.get("unconfirmed") or "")


def misses_the_change(check: object) -> bool:
    """#2380: it passed, and ccx saw it pass without the change too (ccx/check_reach.py). Never true where nobody looked, or
    where that could not be told."""
    return isinstance(check, dict) and check.get("passed") is True and check.get("reached") == "no"


def scripts_changed(check: object) -> list[str]:
    """The files the check itself runs that the run changed (ccx/check_script.py), as they are shown; whatever came of it."""
    said = check.get("script_changed") if isinstance(check, dict) else None
    files = said.get("files") if isinstance(said, dict) else None
    return [file_name(f) for f in files] if isinstance(files, list) else []


def script_in_doubt(check: object) -> bool:
    """Did the run change what the check runs, without it being known that the old version passes too?"""
    return bool(scripts_changed(check)) and check["script_changed"].get("before") != "passes"


def script_changed(check: object) -> str:
    """What to say of a check that passed after the run changed what it runs. "" when it did not, or when it passes with the old
    script too."""
    files = scripts_changed(check)
    if not files or check.get("passed") is not True or (said := check["script_changed"]).get("before") not in ("fails", "unknown"):
        return ""
    old, names = "the old one" if len(files) == 1 else "the old ones", ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
    asked = f" (the task names {', '.join(map(file_name, said['asked'][:3]))}: this may be what was asked for)" if isinstance(said.get("asked"), list) and said["asked"] else ""
    who = f"an earlier run of this job, {since}," if is_run_id(since := said.get("since")) else "the run"
    return f"{who} changed {names}, which the check itself runs, and " + (
        f"with {old} the check does not pass" if said["before"] == "fails" else f"it could not be run again with {old}: {said.get('why')}") + asked


def unproven(check: object) -> str:
    """Why a check that passed says nothing for the work, whoever reviewed it, "" when that is not so: it passes without the change too
    (#2380), or only since the run changed what the check runs. Only a person who looked makes up for it."""
    if misses_the_change(check):
        return "it passes without this change too"
    return script_changed(check) if isinstance(check, dict) and (check.get("script_changed") or {}).get("before") == "fails" else ""


def missed(record: dict) -> bool:
    """`unproven` of a run or its receipt, or of a piece in it: in `ccx batch --merge` each has a check of its own, and
    `pieces_not_tested` names those whose check says nothing for what they changed (merge.finish)."""
    return bool(unproven(record.get("check")) or record.get("pieces_not_tested"))


def missed_by_script(record: dict) -> str:
    """Of a `missed` one: what to say when it is for a changed check script, its own or that of a piece; "" when it is for the other reason."""
    check = record.get("check")
    return script_changed(check) if unproven(check) and not misses_the_change(check) else script_changed(_of_a_piece(record))


def scripts_of(record: dict) -> list[str]:
    """The files that `missed_by_script` is about."""
    return scripts_changed(record.get("check") if unproven(record.get("check")) else _of_a_piece(record))


def _of_a_piece(record: dict) -> dict:
    said = record.get("pieces_script_changed")
    return {"passed": True, "script_changed": said} if isinstance(said, dict) else {}


NOT_TESTED = ("not verified: the check passes without this change too, so it says nothing about it, whoever reviewed it. That is "
              "normal when the change is not meant to alter what the program does. Look at the change, then accept it with "
              "`ccx verify {run} --ok 1`, or add a test that fails without it")
SCRIPT_CHANGED = ("not verified: {why}. No review makes up for that. Look at that file: when the change to it is right, accept the work with "
                  "`ccx verify {run} --ok 1`, else put the old one back and have the work done again")


def what_it_lacks(record: dict, run: str) -> str:
    """What to say of a `missed` record."""
    why = missed_by_script(record)
    return SCRIPT_CHANGED.format(why=why, run=run) if why else NOT_TESTED.format(run=run)


def not_verified(record: dict) -> str:
    """What to say of work that ended well and whose check says nothing for it (`unproven`), "" for any other: it is no failure and nobody is
    sent to do it again, but it counts as done only once somebody who looked accepts it."""
    said = assess(record)
    if (not missed(record) or record.get("ok") is not True or said["delivery"] != "done"
            or said["review"] == "issues" or said["decision"] in ("accepted", "rejected")):
        return ""
    return what_it_lacks(record, record.get("run_id"))


def task_program(check: dict) -> str:
    """#774 (Windows): what to say about a check whose program may have come from the folder the sub-agent worked in,
    "" when there is nothing. A passed check with something to say is weak evidence until somebody has looked."""
    ran, passed = check.get("program_from_task_dir"), check.get("programs_passed_over")
    if ran:
        return (f"the check may have run {ran} from the task directory, new or changed since the run began, or nobody "
                "can tell since when: read it before trusting the check")
    if passed and isinstance(passed, list):
        names = ", ".join(map(str, passed[:3])) + (f" and {len(passed) - 3} more" if len(passed) > 3 else "")
        return (f"the run left {names} in the task directory, named like a program on PATH: the check ran with the one "
                f"on PATH; look at the new file, and write .\\{str(passed[0])} in --check if the check is meant to run it")
    return ""


def _no_reviewer(review: dict) -> bool:
    if review.get("verdict") == "not-run":
        return review.get("error") == NO_REVIEWER or str(review.get("error")).startswith(KEPT_OUT)
    # tests-mode review (review_tests.py): starts as this "unknown" and is replaced once a reviewer runs
    return (review.get("verdict") == "unknown" and review.get("unknown_reasons") == [NO_REVIEWER]
            and not review.get("reviewer_calls"))


def files_before(record: dict) -> dict | None:
    """What was changed here before this run took over (`ccx run --carry-on` of a ccx run's conversation, or a resume that
    counts from its own start): {"run", "files", "more"}. None of it is in this run's own change, so its review and its
    undo do not have it."""
    on = record.get("files_before")             # a resume looked itself: {} when nothing is left
    if not isinstance(on, dict):
        on = record.get("route")
        for key in ("carried_on", "before"):
            on = on.get(key) if isinstance(on, dict) else None
    return on if isinstance(on, dict) and isinstance(on.get("files"), list) and on["files"] else None


def unseen_before(record: dict) -> dict | None:
    """files_before of a run in a copy of its own, without what the reviews of the runs before it saw and what was done, checked and
    too small for one (delegate._needs_none): nobody has looked at the rest, whatever the review of this one says ("files" is empty
    when it could not be told). None when reviews are switched off. Its piece waits for the person: accepting takes the whole copy,
    and they would take all of it for reviewed."""
    if reviews_off(record) or worktree_repo(record.get("cwd")) is None:
        return None
    left = files_before(record)
    if left is None or record.get("files_before_error"):
        return left or ({"run": None, "files": []} if record.get("files_before_error") else None)
    return next((left[k] or None for k in ("undecided", "unseen") if left.get(k) is not None), left)


def reviews_off(record: dict) -> bool:
    """For this run, or in the settings it ran under (delegate.run)."""
    return not record.get("review") and (record.get("review_mode") == "off" or record.get("review_off") is True)


def none_due(record: dict) -> bool:
    """ccx made no review of what this run changed, as by the rules of [review] it needs none."""
    return own_review(record) == "skipped" or own_review(record) == "missing" and not record.get("review")


def review_status(record: object) -> str:
    """See the module docstring."""
    own = own_review(record)
    if own != "owed" and open_issues(record, own):
        return "issues"
    return "part" if own == "passed" and (record.get("files_before_error") or files_before(record)) else own


def review_gap(record: dict) -> bool:
    """Advice at a human decision, never permission. A read-only answer needs no review. For a write, nothing at all on
    record means that ccx started none: that is enough when its check passed, unless a review was asked for. A review on
    record that nobody could do, that failed or that is incomplete is always a gap."""
    review = review_status(record)
    if review == "missing":
        return record.get("mode") != "read" and bool(record.get("review") or record.get("review_mode") == "on"
                                                     or check_status(record) != "passed")
    return review not in ("passed", "skipped")


def open_issues(record: object, own: str = "") -> dict | None:
    """See the module docstring. `own`: what is known already of this run's own review."""
    left = record.get("open_before") if isinstance(record, dict) else None
    if not isinstance(left, dict):
        return None
    seen_again = left.get("joined") and (own or own_review(record)) in ("passed", "issues", "not-independent", "mutual")
    return None if seen_again else left


def review_of(record: dict) -> dict:
    """See the module docstring."""
    review, said = record.get("review"), review_status(record)
    review = review if isinstance(review, dict) else {}
    if said == "issues" and (left := open_issues(record)):
        own = (review.get("issues_full") or review.get("issues") or []) if own_review(record) == "issues" else []
        return {"verdict": "issues", "by": review.get("by") if own else left.get("by"), "issues": [*own, *(left.get("issues") or [])],
                "whole": said, "open_in": left.get("run")}
    return {**review, "whole": said} if said == "part" else review


NO_ANSWER_HELPS = ("check_baseline_failed", "check_broken", "env")          # the check or the machine comes first, whatever was asked beside it


def asks(record: object) -> list[str]:
    """What the AI at work asks: it stopped, and goes on when somebody answers. [] when it did not stop for a question. The
    one rule for every list of what waits for the person. A stop for git settings (`git_held`) comes first in each, and is
    `env` too, but the question is there when that is settled."""
    if not isinstance(record, dict) or record.get("kind") in ("needs_write", "user_stopped"):
        return []                                  # replying cannot authorize a write or undo a person's stop
    kind = record.get("kind")
    if kind in NO_ANSWER_HELPS and not (kind == "env" and record.get("git_held")):
        return []
    return left_open(record)


def left_open(record: dict) -> list[str]:
    """The questions a blocked run ended with, also when no answer to them would let it go on."""
    result = record.get("result")
    asked = result.get("open_questions") if isinstance(result, dict) and result.get("status") == "blocked" else None
    return [str(q) for q in asked if str(q or "").strip()] if isinstance(asked, list) else []


def own_review(record: object) -> str:
    """review_status of what this run changed, whatever was there before."""
    if not isinstance(record, dict):
        return "unknown"
    review = record.get("review")
    if record.get("kind") in ("review_issues", "review_failed"):
        return "issues"
    # The skip-when-clean policy records unmet conditions even when a real review follows.
    skip = record.get("review_skip")
    if skip and (not isinstance(skip, dict) or skip.get("stopped")):
        return "not-run"
    if review is None:
        return "unknown" if skip else "missing"
    if not isinstance(review, dict):
        return "unknown"
    if _no_reviewer(review):
        return "missing"
    verdict = review.get("verdict")
    if verdict in ("fail", "issues"):
        return "issues"
    # Older records can pair a pass with outstanding findings (#1392). Notes are stored separately.
    if verdict == "pass" and (review.get("issues") or review.get("issues_full")):
        return "issues"
    if verdict == "not-run" and review.get("owed") is True:
        return "owed"
    if verdict in ("skipped", "not-run"):
        return verdict
    if (verdict != "pass" or review.get("error") or review.get("downgraded")
            or review.get("status", "done") != "done"):
        return "unknown"
    if review.get("mutual") is True:
        return "mutual"
    return "not-independent" if review.get("independent") is False else "passed"


# what a line of text adds to a pass that review_status does not count
NOT_COUNTED = {"not-independent": " (not independent: counts as not reviewed)",
               "issues": " (it lists problems: not counted as passed)",
               "part": " (only what this run changed: the work before it was not in that review)"}
OPEN = "issues (found in run {run}, and no review has seen it since)"
NOT_YET = "not reviewed yet"
MUTUAL = "reviewed by each other"               # two companies, each the part the other wrote: the person decides
EACH_OTHER = "each part was reviewed by a company that did not write it, no third company saw the whole"
NOT_CERTAIN = " (incomplete or in doubt: not counted as passed)"


def each_by_another(record: object) -> bool:
    """See the module docstring."""
    if review_status(record) != "mutual" or record.get("files_before_error") or files_before(record):
        return False
    parts = record["review"].get("parts") if record["review"].get("all_of_it") is True else None

    def seen(x: object) -> bool:
        if not isinstance(x, dict) or not all(isinstance(x.get(k), str) and x[k] for k in ("wrote", "by", "run_id")):
            return False
        return x["by"].split(":")[0] != x["wrote"] and (x.get("verdict") == "pass" or x.get("verdict") == "issues" and bool(x.get("fixed_in")))
    return isinstance(parts, list) and bool(parts) and all(map(seen, parts))


def given_up(record: dict) -> bool:
    """The work was rejected or put aside: nobody needs its review any more."""
    v = record.get("verdict") or {}
    return bool(v.get("ok") is False and not v.get("soft") or record.get("dismissed"))


def late_problems(record: dict, verdict: dict | None = None) -> bool:
    """A review that came later (ccx/latereview.py) found problems, no fix round took them, and nobody has said since
    what is to become of the work. `verdict`: one that is not in the record."""
    review = record.get("review") or {}
    if (not review.get("late") or not record.get("fix_round_not_started") or review_shown(review) != "issues"
            or record.get("dismissed")):
        return False
    said = [v for v in (record.get("verdict"), verdict) if isinstance(v, dict) and v.get("ok") is not None]
    return not any((v.get("ts") or 0) > (review.get("at") or 0) or v.get("ok") is False for v in said)


def review_shown(review: object) -> str:
    """See the module docstring."""
    if isinstance(review, dict) and review.get("whole"):
        return review["whole"]
    verdict = review.get("verdict") if isinstance(review, dict) else None
    status = review_status({"review": review}) if verdict in ("pass", "not-run") else "passed"
    if verdict == "not-run" and status != "owed":
        status = "passed"                       # its verdict as recorded
    return str(verdict or "none") if status == "passed" else status


def review_word(review: object) -> str:
    """See the module docstring."""
    shown = review_shown(review)
    if isinstance(review, dict) and review.get("open_in") and shown == "issues":
        return OPEN.format(run=review["open_in"])
    return in_words(review.get("verdict") if isinstance(review, dict) else None, shown)


def in_words(verdict: object, shown: str) -> str:
    """review_word of a review of which only the verdict and its review_shown were kept."""
    if shown == "owed":
        return NOT_YET
    if shown == "mutual":
        return MUTUAL
    return shown if verdict != "pass" or shown == "pass" else "pass" + NOT_COUNTED.get(shown, NOT_CERTAIN)


def _text(value: object) -> str:
    return value if isinstance(value, str) and value else "unknown"


def assess(record: object, *, current_tree: str | None = None) -> dict:
    """See the module docstring. Keeps separate facts for the UI."""
    if not isinstance(record, dict):
        return {"version": 1, "execution": "unknown", "delivery": "unknown", "check": "unknown",
                "review": "unknown", "decision": "unknown", "revision": "unknown"}
    result = record.get("result")
    verdict = record.get("verdict")
    decision = "pending"
    if isinstance(verdict, dict) and isinstance(verdict.get("ok"), bool):
        decision = "provisional" if verdict.get("soft") else ("accepted" if verdict["ok"] else "rejected")
    checked = record.get("checked_tree")
    revision = "unknown"
    if isinstance(current_tree, str) and current_tree and isinstance(checked, str) and checked:
        revision = "same" if checked == current_tree else "changed"
    return {"version": 1, "execution": _text(record.get("state")),
            "delivery": _text(result.get("status") if isinstance(result, dict) else None),
            "check": check_status(record), "review": review_status(record), "decision": decision,
            "revision": revision}


def shows_nothing(check: dict) -> str:
    """Why a check that passed is no evidence for the work, "" when it is: a self-written, edited or otherwise weak one stays
    evidence for an ordinary run; one that may have run a program the run brought in (#774), or that ran no test as far as anybody
    can tell (#2314), is none."""
    return task_program(check) if check.get("program_from_task_dir") else not_seen_to_run(check)


def evidence_source(record: dict) -> str | None:
    """What verifies a queue piece, including a redo (#2303). The caller formats any check coverage."""
    said = assess(record)
    if said["decision"] == "accepted":
        return "verdict"
    if record.get("max_usd"):           # P0-15: --max-usd stopped a step (its review, say): only your verdict counts
        return None
    if said["check"] in ("passed", "self_checked", "weak") and not shows_nothing(record["check"]):
        return "check"
    if said["review"] == "passed":      # an independent one: the writer's own vendor is no evidence (#1796)
        return "review"
    return None


def unverified_write(record: dict) -> bool:
    """A write that ended with no evidence: the queue keeps it, and what depends on it, for the lead's acceptance."""
    return record.get("mode") == "write" and evidence_source(record) is None


CHECK_NOT_COUNTED = "its check passed but is not counted: "


def check_not_counted(record: dict | None) -> str:
    """Why a check that passed was no evidence for this work, "" when that is not what it lacks. For the lead: without
    it, the piece looks stuck although its check passed."""
    if not record or evidence_source(record) is not None or check_status(record) not in ("weak", "unconfirmed"):
        return ""
    why = shows_nothing(record["check"])
    return f"{CHECK_NOT_COUNTED}{why}" if why else ""


_CHECK_GOES = ("passed", "self_checked", "weak", "unconfirmed", "missing")
_REVIEW_GOES = ("passed", "missing", "skipped", "not-independent", "mutual", "part")   # #1315: same-vendor review


def why_stop(assessment: object, *, ok: object) -> str | None:
    """See the module docstring. `ok`: the receipt's `ok` (receipt.compact), which says what the seven keys cannot:
    a run ccx itself called a failure (no_changes, no_answer, a sub-agent that failed) ends finished and done.
    Reads nothing else, never the record or the disk. Only the listed values let it run: a value it does not know,
    or a key that is missing, stops it."""
    a = assessment if isinstance(assessment, dict) else {}
    if a.get("version") != 1:
        return "no readable assessment of the previous step"
    if a.get("execution") != "finished":
        return f"the previous step did not finish (execution: {a.get('execution')})"
    if a.get("decision") == "rejected":
        return "the lead rejected the previous step"
    if a.get("decision") == "accepted":
        return None
    if ok is not True and a.get("check") != "failed":            # that has words of its own, below
        return "the previous step did not end ok"
    if a.get("delivery") != "done":
        return f"the previous step was not done (delivery: {a.get('delivery')})"
    if a.get("check") not in _CHECK_GOES:
        return f"the previous step's check did not pass (check: {a.get('check')})"
    if a.get("review") == "owed":
        return "the previous step is not reviewed yet (`ccx owed`)"
    if a.get("review") not in _REVIEW_GOES:
        return f"the previous step's review did not pass (review: {a.get('review')})"
    return None


def receipt_ok(record: dict) -> bool:
    """See the module docstring. The record's own `ok` (the sub-agent ended well) and the exit codes stay as they were."""
    said = (record.get("result") or {}).get("status")
    return (exit_ok(record) and said not in ("blocked", "failed") and record.get("kind") != "env"
            and check_status(record) not in ("failed", "broken") and not open_issues(record))


def exit_ok(record: dict) -> bool:
    """What decides `ccx run` / `resume`'s exit code (0 or 2), as before `ok` also said no for status blocked/failed:
    exit codes of existing commands stay as they were."""
    # review_issues as a final kind = the review found problems and no fix round ran: not a success either
    return bool(record["ok"]) and record.get("kind") not in ("review_issues", "review_failed", "check_broken",
                                                              "no_changes", "no_answer")
