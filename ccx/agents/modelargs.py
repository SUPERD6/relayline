"""Which model a hand-written argument list picks (#1081). Every adapter declares the spellings its CLI knows
(`Adapter.model_args`, built with `finder` below); this module is the one place that reads them. Pure: no file is read
and no process is started. Used by security.allowed_models (ccx/allowlist.py `handwritten`): a model argument in
`[permissions].<cli>.<mode>` or `[providers].<name>.args` is not the model ccx judged, so the list has to see it too.

Spellings read: `--flag X`, `--flag=X`, a short flag as `-m X` / `-mX` / `-m=X`, a comma list for the flags named in
`listy` (Claude Code's --fallback-model), and a config override `-c model=X` / `--config model=X` / `--config=model=X`
(the key must be exactly `model`: `model_provider`, `model_reasoning_effort` and `agents.default_subagent_model`
are other keys). A flag with no value after it counts as a model argument with the value "" (the CLI would refuse
to start; here it is not in any list either). Not read: a model set through --settings (a file or inline JSON),
--patch or --profile; a model in an environment variable (for example [providers].<name>.env); prefixed config keys
(-c profiles.<name>.model=..., -c profile=<name>); merged short flags such as Gemini's `-ym X` (not checked locally,
gemini is not installed)."""
from __future__ import annotations

from typing import Callable


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def finder(*, long: tuple[str, ...] = ("--model",), short: tuple[str, ...] = (), listy: tuple[str, ...] = (),
           config: tuple[str, ...] = (), key: str = "model") -> Callable[[list[str]], list[str]]:
    """A function: argument list -> every model value in it, in order ("" for a flag with nothing after it).
    `long` and `listy` are long flags (`listy` ones may carry a comma list), `short` are short flags such as "-m",
    `config` are the flags that take `key=value` such as "-c" and "--config"."""
    def scan(args) -> list[str]:
        items = [str(a) for a in (args or [])]
        found: list[str] = []
        i = 0
        while i < len(items):
            a = items[i]
            i += 1
            value = None
            for f in (*long, *listy):
                if a == f:
                    value = items[i] if i < len(items) else ""
                    i += 1
                elif a.startswith(f + "="):
                    value = a[len(f) + 1:]
                if value is not None:
                    if f in listy:
                        found += [_unquote(v) for v in value.split(",")] if value else [""]
                    else:
                        found.append(_unquote(value))
                    break
            if value is not None:
                continue
            for f in short:
                if a == f:
                    found.append(_unquote(items[i]) if i < len(items) else "")
                    i += 1
                    break
                if a.startswith(f) and not a.startswith("--"):
                    found.append(_unquote(a[len(f):].lstrip("=")))
                    break
            else:
                for f in config:
                    if a == f:
                        setting = items[i] if i < len(items) else ""
                        i += 1
                    elif f.startswith("--") and a.startswith(f + "="):
                        setting = a[len(f) + 1:]
                    elif not f.startswith("--") and a.startswith(f) and len(a) > len(f):
                        setting = a[len(f):]
                    else:
                        continue
                    name, sep, val = setting.partition("=")
                    if sep and name.strip() == key:
                        found.append(_unquote(val))
                    break
        return found
    return scan
