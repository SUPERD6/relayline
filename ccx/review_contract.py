"""Public Python interfaces from the pre-change tree, never builder tests/results."""
from __future__ import annotations

import ast
from pathlib import Path

from .printed import file_name


def outline(text: str) -> str:
    """Keep signatures, bases, decorators, docstrings and literal defaults; no function bodies."""
    def body(nodes):
        result = []
        for node in nodes:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                doc = ast.get_docstring(node, clean=False)
                kept = body(node.body) if isinstance(node, ast.ClassDef) else []
                node.body = ([ast.Expr(value=ast.Constant(value=doc))] if doc else []) + kept + [ast.Pass()]
                result.append(node)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                if isinstance(node, ast.AnnAssign) and node.value is None:
                    result.append(node)
                    continue
                try:
                    ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    continue
                result.append(node)
        return result
    try:
        tree = ast.parse(text)
        doc = ast.get_docstring(tree, clean=False)
        tree.body = ([ast.Expr(value=ast.Constant(value=doc))] if doc else []) + body(tree.body)
        return ast.unparse(tree)
    except (SyntaxError, ValueError, RecursionError):
        return "Unknown: cannot parse the original Python interface"


def before_change(p, record: dict, cwd: Path, limit: int = 24000) -> str:
    from .changed import _git, diff_base, is_test_file
    from .workspace import run_snapshot
    snap = run_snapshot(p, record)
    # diff_base: with no commit at the start, `HEAD` is by now whatever the run itself committed (#1232)
    base = diff_base(cwd, snap) if (snap or {}).get("base") else record.get("review_interface_base")
    if not base:
        return "Unknown: no pre-change Python interface available"
    root = Path((snap or {}).get("repo") or _git(cwd, "rev-parse", "--show-toplevel").strip() or cwd)
    # Replay explicitly pins pristine stubs as HEAD; ordinary runs need their undo snapshot.
    names = _git(root, "-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", base).splitlines()
    changed = set(_git(root, "-c", "core.quotepath=off", "diff", "--name-only", base).splitlines())
    names.sort(key=lambda name: (name not in changed, name))
    parts, used = [], 0
    for name in names:
        if (not name.endswith(".py") or is_test_file(name) or any(x.startswith(".") for x in Path(name).parts)
                or Path(name).name == "conftest.py"):
            continue
        source = _git(root, "show", f"{base}:{name}")
        item = f"### {file_name(name)} (before change)\n```python\n{outline(source)}\n```\n"
        if used + len(item) > limit:
            parts.append("Unknown: remaining pre-change interfaces omitted by context limit")
            break
        parts.append(item)
        used += len(item)
    return "\n".join(parts) or "Unknown: no pre-change Python interface available"


def reviewer(candidates: list, rc: dict, *, providers=()) -> tuple[str, str, str] | None:
    """Only a model without an agent needs a candidate to supply one."""
    pin = rc.get("tests_model") or ""
    from .agents import NAMES
    from .config import PROVIDER_AGENTS
    name, sep, _ = pin.partition(":")
    name = name.strip()
    if sep and (name in PROVIDER_AGENTS or name in providers):
        # Providers review by reading only. Never hand their pin to another agent as a legacy model name.
        raise ValueError(f"{name} can only review by reading and cannot write review tests")
    if sep and name in NAMES:
        from .rungs import split_spec        # #1223: the model may hold ':'; only a known effort name ends it
        agent, model, pinned_effort = split_spec(pin.strip())
        if agent not in NAMES or not model or any(not x for x in model.split(":")) or pinned_effort == "":
            raise ValueError("test reviewer must be vendor:model[:effort]")
        from .rungs import EFFORT_NAMES
        if pinned_effort is None and EFFORT_NAMES.intersection(model.split(":")[1:]):
            # `claude:sonnet:low:extra`: an effort name inside the model with a last part that is none: a mistyped pin
            raise ValueError("test reviewer must be vendor:model[:effort]; when the model name itself holds an "
                             "effort name, write the effort again at the end (codex:x:high:medium)")
        fallback = candidates[0][2] if candidates else "default"
        effort = pinned_effort or next((c[2] for c in candidates if c[0] == agent), fallback)
    else:
        if not candidates:
            return None
        agent, model, effort = candidates[0]
        model = pin or model
    return agent, model, rc.get("tests_effort") or effort
