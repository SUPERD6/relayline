"""#904: a Node that fails its own check in a later batch must not take back what this process already read.

`ccx trial report` asks `codex_events` once per delegated run, in one process. When the first call decodes some files
and a later batch's Node fails its check, the layer below says "none" from then on; the calls after that must still
use what was read (in this process or in the cache), and count only the files that were really not read.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from ccx import cli, rolloutcache, trial, usage, zstdlines
from ccx.config import Paths
from test_zstd_usage_904 import (UUID, cache_dir, delegated, fake, files_by_name, for_the_fake_node,  # noqa: F401 (fixtures)
                                 goes_bad_after_the_first_batch, next_command, node_layer, read, rollout, run, zst)


def test_what_this_process_read_still_counts_after_the_node_went_bad(node_layer, monkeypatch):
    files = [for_the_fake_node(n, rollout(UUID.format(n))) for n in (1, 2, 3)]
    goes_bad_after_the_first_batch(monkeypatch)
    events, _, unread, skipped = read()
    assert [e["session"] for e in events] == [UUID.format(1)]
    assert zstdlines.decoder_available() == "none"            # the Node of the later batch failed its check
    # the next call in the same process: the first file is remembered, the other two were not read
    events, _, unread, skipped = read()
    assert [e["session"] for e in events] == [UUID.format(1)]
    assert unread == [f.name for f in files[1:]] == [f.name for f, _ in skipped]


def test_what_the_cache_holds_still_counts_after_a_later_node_went_bad(node_layer, monkeypatch):
    """Nothing decoded in this process, only taken from the cache: a new file's bad Node must not hide it."""
    for_the_fake_node(1, rollout(UUID.format(1)))
    read()
    assert len(list(cache_dir().glob("*.json"))) == 1
    rolloutcache.forget()                                     # the next command
    new = for_the_fake_node(2, rollout(UUID.format(2)))
    files_by_name(monkeypatch)
    monkeypatch.setenv("FAKE_NODE_MODE", "nozstd")
    events, _, unread, skipped = read()
    assert [e["session"] for e in events] == [UUID.format(1)]
    assert unread == [new.name] == [f.name for f, _ in skipped]
    events, _, unread, skipped = read()                       # and again, same process
    assert [e["session"] for e in events] == [UUID.format(1)]
    assert unread == [new.name] == [f.name for f, _ in skipped]


def test_a_node_bad_from_the_start_still_leaves_the_commands_as_they_were(node_layer, monkeypatch):
    """Nothing was ever read: as with no decoder, the files are counted and not listed as skipped."""
    monkeypatch.setenv("FAKE_NODE_MODE", "nozstd")
    f = zst(1)
    for _ in range(2):
        events, _, unread, skipped = read()
        assert events == [] and unread == [f.name] and skipped == []


def test_the_window_is_still_applied_to_remembered_files(node_layer, monkeypatch):
    now = time.time()
    for_the_fake_node(1, rollout(UUID.format(1), ts=now - 60))
    goes_bad_after_the_first_batch(monkeypatch)
    read()
    # the file is in the window (changed after `since`), but its events (at now - 60) are not
    events, _ = usage.codex_events(now - 30, set(), compressed=True)
    assert events == []


def test_an_old_lead_file_the_decoder_could_not_read_is_unmeasured_even_after_a_cache_hit(fake, capsys):
    """The cache served another file in this command; the lead's own old file gets no decoder: not a zero spend."""
    p = Paths(Path(os.environ["CCX_HUB"]))
    t = trial.start(p, 7)
    zst(1)
    read()                                                        # into the cache
    next_command()
    f = zst(2, age_days=2)
    delegated(p, t, "r1", UUID.format(2))
    fake.outcomes[f.name] = ("fail", "no_decoder")
    [u] = run(capsys, "trial", "report")["unmeasured"]
    assert u["why"].startswith("no lead turns found and no session file for it")
    assert usage.has_codex_session(UUID.format(2), True) is False


def test_the_notes_say_could_not_be_read_in_full_once_something_was_read(fake, capsys):
    """A Node too old from the start, but the cache has older results: the notes no longer say "were not read"."""
    p = Paths(Path(os.environ["CCX_HUB"]))
    t = trial.start(p, 7)
    zst(1)
    read()
    next_command()
    new = zst(2)
    delegated(p, t, "r1", UUID.format(1))
    fake.outcomes[new.name] = ("fail", "no_decoder")
    next_command()
    assert cli.main(["trial", "report", "--markdown"]) in (0, None)
    out = capsys.readouterr().out
    assert "could not be read in full" in out and "were not read" not in out


def test_an_old_lead_file_is_unmeasured_when_the_node_went_bad_after_a_good_batch(node_layer, capsys, monkeypatch):
    """Something was decoded in this process, then the Node failed its check: the lead's old file cannot be read."""
    p = Paths(Path(os.environ["CCX_HUB"]))
    t = trial.start(p, 7)
    for_the_fake_node(1, rollout(UUID.format(1)))
    for_the_fake_node(2, rollout(UUID.format(2)))
    old = for_the_fake_node(3, rollout(UUID.format(3)))
    ts = time.time() - 2 * 86400
    os.utime(old, (ts, ts))
    delegated(p, t, "r1", UUID.format(3))
    goes_bad_after_the_first_batch(monkeypatch)
    [u] = run(capsys, "trial", "report")["unmeasured"]
    assert u["why"].startswith("no lead turns found and no session file for it")
    assert usage.has_codex_session(UUID.format(3), True) is False
