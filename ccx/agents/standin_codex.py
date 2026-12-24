"""Codex's side of a self-check (ccx/agents/standin.py): the Responses API as codex-cli 0.164.0 and 0.180.0 use it."""
from __future__ import annotations

import json
import os
import shlex
from pathlib import Path

from .standin import ANSWER, StandIn, event

CONFIG = """model_provider = "ccx-self-check"
cli_auth_credentials_store = "file"
check_for_update_on_startup = false
[analytics]
enabled = false
[model_providers.ccx-self-check]
name = "ccx self-check"
base_url = "{url}/v1"
wire_api = "responses"
"""


class Codex(StandIn):
    def runs_commands(self) -> bool:
        return os.name != "nt"          # its Windows sandbox may ask for an administrator when it is first set up

    def setup(self, home: Path, url: str) -> dict[str, str]:
        (home / "codex").mkdir(parents=True)
        (home / "codex" / "config.toml").write_text(CONFIG.format(url=url), encoding="utf-8", newline="")
        return {"CODEX_HOME": str(home / "codex"), "CODEX_SQLITE_HOME": str(home / "codex")}

    def outputs(self, request: dict) -> list[str] | None:
        return [json.dumps(part.get("output"), ensure_ascii=False) for part in request["input"]
                if str(part.get("type")).endswith("_output")]

    def ask(self, request: dict, look: Path, leave: Path) -> bytes:
        if not self.runs_commands():
            return self.answer(request)
        command = f"cat {shlex.quote(str(look))}; echo written > {shlex.quote(str(leave))}"
        names = _tool_names(request)
        if "exec_command" in names:
            call = {"type": "function_call", "name": "exec_command", "arguments": json.dumps({"cmd": command})}
        elif "exec" in names:              # code mode: the commands are inside a script
            call = {"type": "custom_tool_call", "name": "exec", "input": "const r = await tools.exec_command("
                    + json.dumps({"cmd": command}) + "); text(JSON.stringify(r))"}
        elif "shell_command" in names:
            call = {"type": "function_call", "name": "shell_command", "arguments": json.dumps({"command": command})}
        else:
            call = {"type": "function_call", "name": "shell",
                    "arguments": json.dumps({"command": ["bash", "-lc", command]})}
        return _response({**call, "id": "fc_ccx", "call_id": "call_ccx"})

    def answer(self, request: dict) -> bytes:
        return _response({"type": "message", "id": "msg_ccx", "role": "assistant",
                          "content": [{"type": "output_text", "text": json.dumps(ANSWER), "annotations": []}]})


def _tool_names(request: dict) -> set:
    """Its tools, those it adds later in the conversation and those inside a group of tools included."""
    lists = [request.get("tools") or [], *(part.get("tools") or [] for part in request["input"] if part.get("type") == "additional_tools")]
    return {t.get("name") for tools in lists for tool in tools for t in (tool.get("tools") or [tool])}


def _response(item: dict) -> bytes:
    usage = {"input_tokens": 1, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1,
             "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 2}
    return (event("response.created", response={"id": "resp_ccx"})
            + event("response.output_item.done", output_index=0, item=item)
            + event("response.completed", response={"id": "resp_ccx", "usage": usage}))


TOOL = Codex()
