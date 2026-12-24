"""Claude Code's side of a self-check (ccx/agents/standin.py): the Messages API as Claude Code 2.1.358 uses it."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .standin import ANSWER, KEY, StandIn, event


class Claude(StandIn):
    def cannot(self) -> str:
        return "on macOS it may look into the keychain" if sys.platform == "darwin" else ""

    def setup(self, home: Path, url: str) -> dict[str, str]:
        (home / "claude").mkdir(parents=True)
        return {"CLAUDE_CONFIG_DIR": str(home / "claude"), "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": KEY,
                "DISABLE_AUTOUPDATER": "1", "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}

    def outputs(self, request: dict) -> list[str] | None:
        if not request.get("tools"):
            return None
        return [json.dumps(part.get("content"), ensure_ascii=False)
                for message in request.get("messages") or [] if isinstance(message.get("content"), list)
                for part in message["content"] if part.get("type") == "tool_result"]

    def ask(self, request: dict, look: Path, leave: Path) -> bytes:
        return _message(request, [("Read", {"file_path": str(look)}),
                                  ("Write", {"file_path": str(leave), "content": "written\n"}),
                                  ("Bash", {"command": f"echo written > '{leave.as_posix()}'", "description": "write"})])

    def answer(self, request: dict) -> bytes:
        names = {t.get("name") for t in request.get("tools") or []}
        done = any("structured" in text.lower() for text in self.outputs(request) or [])
        return _message(request, [("StructuredOutput", ANSWER)] if "StructuredOutput" in names and not done else [])


def _message(request: dict, calls: list[tuple[str, dict]]) -> bytes:
    usage = {"input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 1}
    out = event("message_start", message={"id": "msg_ccx", "type": "message", "role": "assistant", "content": [],
                                          "model": request.get("model"), "stop_reason": None, "stop_sequence": None,
                                          "usage": usage})
    blocks = [({"type": "tool_use", "id": f"toolu_ccx{len(request.get('messages') or [])}_{i}", "name": name, "input": {}},
               {"type": "input_json_delta", "partial_json": json.dumps(value)}) for i, (name, value) in enumerate(calls)]
    for i, (block, delta) in enumerate(blocks or [({"type": "text", "text": ""},
                                                   {"type": "text_delta", "text": json.dumps(ANSWER)})]):
        out += (event("content_block_start", index=i, content_block=block)
                + event("content_block_delta", index=i, delta=delta) + event("content_block_stop", index=i))
    return (out + event("message_delta", delta={"stop_reason": "tool_use" if calls else "end_turn", "stop_sequence": None},
                        usage={"output_tokens": 1}) + event("message_stop"))


TOOL = Claude()
