"""An adapter made from a module's data (ccx/modules.py): an agent CLI that speaks ACP, described and not programmed.
Everything ccx cannot know from the data is "no": it does not lead, its quota is not read, and it is never picked by
ccx itself unless it was tried with a real account (agents.has_model)."""
from __future__ import annotations

from . import acp
from .base import Adapter, ends_with
from .modelargs import finder


def adapter(agent: dict) -> Adapter:
    name = agent["name"]
    spec = acp.Spec(module=True, args=tuple(agent["args"]), login=agent["login"], usage_log=agent["usage_log"],
                    error_marks=tuple(agent["error_marks"]), settings=agent["settings"])

    def build(*, model, effort, perm, cwd, prompt, run_dir, resume_id=None, lean=False):
        return acp.invocation(name, spec, model=model, effort=effort, perm=perm, cwd=cwd, prompt=prompt,
                              run_dir=run_dir, resume_id=resume_id)

    def parse(stdout, stderr, rc, _last=None):
        return acp.parse(spec, stdout, stderr, rc)

    return Adapter(
        name=name, vendor=agent["vendor"], support="community", tested_version=agent["proof"]["version"],
        build=build, parse=parse, login_argv=None, login_how=(agent["login"],), login_env=tuple(agent["login_env"]),
        home=None, session_files="not read by ccx", context_file="AGENTS.md", start_hook=None,
        permissions="over ACP; what its mode leaves open is refused",
        can_lead=False, can_work=True, can_resume=True, builtin_subagents=False, quota_readable=False, live_cost=False,
        # one that keeps a log of its requests: read while it works; the others say what they used at their end
        usage_live="stream" if agent["usage_log"] else "", ended=ends_with("acp.result"),
        turn_hook=False, command=agent["command"], label=agent["label"], needs_tier_model=True, account_model=True,
        pay_per_token=agent["billing"] == "per_token", used_model=acp.model_of,
        repo_files=tuple(agent["repo_files"]), repo_files_always=True,
        model_aliases=((acp.ACCOUNT_MODEL, ""),), model_args=finder(long=("--model",)))
