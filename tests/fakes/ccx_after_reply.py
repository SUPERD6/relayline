"""Run the CLI with a stop or a full disk just after the fake module answered (`late_stop`: as it ended)."""
import errno
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parents[1]))
    from ccx import delegate, diskroom

    fault = sys.argv.pop(1)
    if fault == "stop":
        review = delegate._review

        def stop_in_review(req, p, cfg, record, cwd, run_dir, **kwargs):
            (run_dir / "stop.request").touch()
            return review(req, p, cfg, record, cwd, run_dir, **kwargs)

        delegate._review = stop_in_review
    elif fault == "late_stop":
        from ccx import runners
        execute, read_back = delegate.execute, runners.read_back

        def execute_and_stop(*args, stop_file, **kwargs):
            def stop_first(*seen):
                stop_file.touch()
                return read_back(*seen)
            runners.read_back = stop_first
            return execute(*args, stop_file=stop_file, **kwargs)

        delegate.execute = execute_and_stop
    elif fault == "no_room":
        take = diskroom.Room.take

        # The first reservation lets the writer start. It cannot reserve space again after answering.
        def once(room):
            diskroom.Room.take = lambda self: False
            return take(room)

        diskroom.Room.take = once
    elif fault == "enospc":
        write = delegate._write_record

        def full(run_dir, record):
            if record.get("attempts"):
                delegate._write_record = write
                raise OSError(errno.ENOSPC, "synthetic disk full")
            return write(run_dir, record)

        delegate._write_record = full
    else:
        raise ValueError(fault)
    runpy.run_path(str(HERE / "ccx_wait.py"), run_name="__main__")
