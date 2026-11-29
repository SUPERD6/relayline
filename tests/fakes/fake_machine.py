"""A fake machine for the eval watcher: no process is listed, started or killed. A test sets `outside` (what other
work on the machine looks like) and swaps it in for the preflight's process snapshot, so UnitWatch samples it."""


class FakeMachine:
    def __init__(self):
        self.outside: list[str] = []

    def install(self, monkeypatch, PF):
        monkeypatch.setattr(PF, "snapshot", lambda: list(self.outside))
        monkeypatch.setattr(PF, "busy", lambda snap, ours=None, exclude=None: list(snap))
        monkeypatch.setattr(PF, "job_pids_all", lambda: set())
        return self
