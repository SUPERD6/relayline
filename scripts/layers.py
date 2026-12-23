"""Check which module of ccx may import which: `python scripts/layers.py` (`--stats` adds the numbers).

scripts/layers.toml puts every module in one layer. A module may import its own layer and the ones before it, never a
later one. Imports written inside a function count too: they only hide the direction. The wrong-way imports that existed
when the check was added are listed there under `known`; the list only gets shorter: a line whose import is gone is an
error until it is deleted. `moving` holds the few an open pull request adds or removes: there or not, both are fine.
Modules of one layer may not import each other in a circle either, however long it is (one that needs an import listed
under `known` or `moving` passes with it).

Read from the source, nothing is imported or run; ccx/__init__.py goes by the name `__init__`. Not seen: a module
loaded by a name in a string (importlib, an adapter's "module:NAME" fields) or reached as `ccx.x` after a bare
`import ccx`, the skills' own scripts, and one more import between two modules that `known` already lists.
"""
from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def imports(root: Path = ROOT) -> tuple[set[str], dict[tuple[str, str], str]]:
    """The modules of ccx/ (without the `ccx.` in front) and {(from, to): "file:line" of the first such import}."""
    def short(name: str) -> str:
        return name[4:] or "__init__"
    files = {}
    for f in sorted((root / "ccx").rglob("*.py")):
        parts = f.relative_to(root).with_suffix("").parts
        files[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = f
    found: dict[tuple[str, str], str] = {}
    for name, f in files.items():
        package = name.split(".") if f.name == "__init__.py" else name.split(".")[:-1]
        todo = [ast.parse(f.read_text(encoding="utf-8"))]
        while todo:
            node = todo.pop()
            if isinstance(node, ast.If) and ast.unparse(node.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING"):
                todo += node.orelse                     # for the type checker only: never run
                continue
            todo += ast.iter_child_nodes(node)
            if isinstance(node, ast.Import):
                wanted = [(a.name, a.name) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = ".".join([*(package[:len(package) - node.level + 1] if node.level else []),
                                 *([node.module] if node.module else [])])
                wanted = [(f"{base}.{a.name}", base) for a in node.names]
            else:
                continue
            for full, base in wanted:
                to = full if full in files else base    # `from .x import name`: a module of that name, else x itself
                if to in files and to not in ("ccx", name):
                    key = (short(name), short(to))
                    at = f"{f.relative_to(root).as_posix()}:{node.lineno}"
                    found[key] = min(found.get(key, at), at, key=lambda x: int(x.rpartition(":")[2]))
    return {short(n) for n in files}, found


def check(modules: set[str], found: dict, table: dict) -> tuple[list[str], set[tuple[str, str]]]:
    """(what is wrong, every wrong-way import)."""
    rank, wrong = {}, []
    for i, (layer, names) in enumerate(table["layers"].items()):
        for n in names:
            if n in rank:
                wrong.append(f"{n} is in two layers of scripts/layers.toml")
            rank[n] = (i, layer)
    for n, (i, layer) in sorted(rank.items()):
        package = n.rpartition(".")[0]                  # importing d.e runs d/__init__.py first
        if package in rank and i < rank[package][0]:
            wrong.append(f"{n} ({layer}) is in an earlier layer than its package {package} ({rank[package][1]}): "
                         f"importing it runs the package too. Put it in {rank[package][1]} or later")
    names = list(table["layers"])
    for n in sorted(modules - rank.keys()):
        first = max((rank[b][0] for a, b in found if a == n and b in rank), default=0)
        last = min((rank[a][0] for a, b in found if b == n and a in rank), default=len(names) - 1)
        wrong.append(f"ccx module {n} is in no layer: add the line `\"{n}\",` to one list under [layers] in "
                     f"scripts/layers.toml, by what it does; what it imports and what imports it allow "
                     f"{' or '.join(names[first:last + 1]) or 'none of them: one of those imports goes the wrong way'}"
                     + (f". An optional feature goes in {names[-1]}, and then nothing before it may import it"
                        if last < len(names) - 1 else ""))
    known = set(table["known"])
    back = {(a, b) for a, b in found if a in rank and b in rank and rank[a][0] < rank[b][0]}
    for a, b in sorted(back):
        if f"{a} -> {b}" not in known | set(table["moving"]):
            wrong.append(f"{found[a, b]}: {a} ({rank[a][1]}) imports {b} ({rank[b][1]}), a later layer. "
                         f"Move the shared part down, or have the caller pass it in")
    wrong += [f"{line}: no longer a wrong-way import, delete its line under `known` in scripts/layers.toml "
              f"and lower the number in tests/test_layers.py by one"
              for line in sorted(known - {f"{a} -> {b}" for a, b in back})]
    ways = {k: at for k, at in found.items() if k not in back}   # a circle by a wrong-way import: that line is enough
    for (a, b), at in sorted(ways.items()):
        package = b.rpartition(".")[0]                  # importing d.e from outside d runs d/__init__.py first
        if package in modules and a != package and not a.startswith(package + "."):
            ways.setdefault((a, package), at)
    for group in knots(ways):
        ring = circle(group, ways)
        wrong.append("these import each other in a circle: "
                     + ", ".join(f"{a} imports {b} ({ways[a, b]})" for a, b in zip(ring, [*ring[1:], ring[0]]))
                     + (f"; {len(group)} modules hang together by it" if len(group) > len(ring) else "")
                     + ". Move the part both need to a module that imports neither, or have the caller pass it in")
    return wrong, back


def circle(group: list[str], found) -> list[str]:
    """A shortest way from one module of `group` (`knots`) through its imports back to itself."""
    best: list[str] = []
    for start in group:
        ways, seen = [[start]], set()
        while ways and (not best or len(ways[0]) < len(best)):
            way = ways.pop(0)
            if (way[-1], start) in found:
                best = way
                break
            for n in group:
                if (way[-1], n) in found and n not in seen and n != start:
                    seen.add(n)
                    ways.append([*way, n])
    return best


def knots(found) -> list[list[str]]:
    """The groups of modules that all reach each other through imports, largest first."""
    out: dict[str, set] = {}
    into: dict[str, set] = {}
    for a, b in found:
        out.setdefault(a, set()).add(b)
        into.setdefault(b, set()).add(a)

    def reach(start: str, edges: dict) -> set:
        seen, todo = {start}, [start]
        while todo:
            for n in edges.get(todo.pop(), ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        return seen
    left, groups = set(out) & set(into), []
    while left:
        n = left.pop()
        group = reach(n, out) & reach(n, into)
        left -= group
        if len(group) > 1:
            groups.append(sorted(group))
    return sorted(groups, key=lambda g: (-len(g), g))


def main(argv: list[str]) -> int:
    modules, found = imports()
    table = tomllib.loads((ROOT / "scripts" / "layers.toml").read_text(encoding="utf-8"))
    wrong, back = check(modules, found, table)
    if "--stats" in argv:
        print(f"modules {len(modules)}, imports between them {len(found)}, wrong way {len(back)}, "
              f"pairs importing each other {sum((b, a) in found for a, b in found) // 2}, "
              f"groups that all reach each other {[len(g) for g in knots(found)]}, "
              f"without the wrong-way ones {[len(g) for g in knots(found.keys() - back)]}")
        there = {f"{a} -> {b}" for a, b in back}
        print("under `moving`, not there now:", *sorted(set(table["moving"]) - there), sep="\n  ")
        print("in the table, no such file:", *sorted({n for v in table["layers"].values() for n in v} - modules))
    for line in wrong:
        print(line, file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
