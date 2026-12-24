"""Files the person gives the chat page: a pasted screenshot, a dragged file. They wait in memory. When a job starts, they go to
.ccx/attached/ of its project, and the task names them there: every AI that works on it, also one that takes over, finds them
at the same place. Git does not see that folder."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from . import transcript

FILE_MAX = 20_000_000        # bytes of one file
KEPT_MAX = 100_000_000       # bytes that wait here; the oldest go first
SCAN_MAX = 2_000_000         # bytes of a text that are looked through for a key
HEAD = {"zh": "附上的文件：", "en": "Attached files:"}
SAID = {"gone": {"zh": "附件合计最多 100 MB，最早加的已经不在这里了。去掉几个再试。", "en": "All files together can have 100 MB, so the first one is no longer here. Take some out and try again."},
        "secret": {"zh": "这个文件里好像有密码或密钥，先没收。", "en": "That file looks like it holds a password or a key, so it was not taken."},
        "size": {"zh": "单个文件最多 20 MB，空文件也收不了。", "en": "One file can have 20 MB at most, and must not be empty."},
        "write": {"zh": "附件放不进这个项目，没有开工。", "en": "The files could not be put into the project, so nothing was started."}}


class Trouble(Exception):
    def __init__(self, code: str, what: str):
        super().__init__(what)
        self.code, self.what = code, what


class Files:
    def __init__(self):
        self.kept: dict[str, tuple[str, bytes]] = {}

    def take(self, name: str, data: bytes, sure: bool = False) -> str:
        """Its id. A text that looks like it holds a key is refused until the person says it holds none."""
        if not 0 < len(data) <= FILE_MAX:
            raise Trouble("bad_request", "size")
        wide = data[:2] in (b"\xff\xfe", b"\xfe\xff")                # UTF-16, as Windows PowerShell writes it
        if not sure and (wide or b"\0" not in data[:8000]):
            text = data[:SCAN_MAX].decode("utf-16" if wide else "utf-8", "replace")
            if transcript.redact(text, *transcript.COMMAND_SECRETS) != text:
                raise Trouble("secret", "secret")
        ident = hashlib.sha256(data).hexdigest()[:12]
        stem, dot, ending = re.sub(r"[^\w.-]+", "-", Path(name.replace("\\", "/")).name).strip("-. ").rpartition(".")
        self.kept.pop(ident, None)
        self.kept[ident] = f"{ident}-{(stem or ending)[:60]}" + (f".{ending[:12]}" if stem and dot else ""), data
        while sum(len(d) for _, d in list(self.kept.values())) > KEPT_MAX:
            self.kept.pop(next(iter(self.kept)), None)
        return ident

    def places(self, ids: list[str], folder: str | None) -> list[tuple[Path, bytes]]:
        got = [self.kept.get(i) for i in dict.fromkeys(ids)]
        if None in got:
            raise Trouble("not_found", "gone")
        return [(Path(folder or "") / ".ccx" / "attached" / name, data) for name, data in got]

    @staticmethod
    def named(text: str, places: list[tuple[Path, bytes]], lang: str) -> str:
        return "\n".join([text, "", HEAD[lang], *(f"- {path}" for path, _ in places)]) if places else text

    @staticmethod
    def put(places: list[tuple[Path, bytes]]) -> None:
        """Into the project. Not where a link there leads somewhere else."""
        try:
            for path, data in places:
                room = path.parent
                if room.resolve() != room.parents[1].resolve() / ".ccx" / "attached":
                    raise OSError("a link leads out of the project")
                room.mkdir(parents=True, exist_ok=True)
                try:
                    with open(room / ".gitignore", "xb") as f:
                        f.write(b"*\n")
                except FileExistsError:
                    pass
                if path.is_symlink() or not path.exists() or path.read_bytes() != data:
                    part = path.with_name(f".{path.name}.{os.getpid()}")
                    part.write_bytes(data)
                    os.replace(part, path)
        except OSError as exc:
            raise Trouble("cannot", "write") from exc
