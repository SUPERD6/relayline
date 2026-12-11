"""#904: a Node that fails its own check in a later batch must not take back what this process already read.

`ccx trial report` asks `codex_events` once per delegated run, in one process. When the first call decodes some files
and a later batch's Node fails its check, the layer below says "none" from then on; the calls after that must still
use what was read (in this process or in the cache), and count only the files that were really not read.
"""
from __future__ import annotations

import time

import pytest

from ccx import rolloutcache, usage, zstdlines
from test_zstd_usage_904 import (UUID, cache_dir, fake, files_by_name, for_the_fake_node,  # noqa: F401 (fixtures)
                                 goes_bad_after_the_first_batch, node_layer, read, rollout, zst)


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
    for_the_fake_node(1, rollout(UUID.format(1)))
    goes_bad_after_the_first_batch(monkeypatch)
    read()
    since = time.time() + 3600                                # nothing in this window
    events, _ = usage.codex_events(since, set(), compressed=True)
    assert events == []
