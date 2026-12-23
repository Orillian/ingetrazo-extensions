# SPDX-License-Identifier: GPL-3.0-or-later
"""The round over the open pull requests: what it merges, what it greets,
and what it leaves alone. No network: ``gh`` is a stand-in."""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import automerge  # noqa: E402
import sweep  # noqa: E402

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
SHA = "a" * 40
UPDATE = [("modified", "extensions/escalera.toml")]
NEW = [("added", "extensions/nueva.toml")]


def _pull(number, **kw):
    return {"number": number, "draft": False, "sha": SHA, "author": "ana-lima",
            "created": "2026-12-21T10:00:00Z", "association": "CONTRIBUTOR", **kw}


@pytest.fixture
def world(tmp_path, monkeypatch):
    entries = tmp_path / "extensions"
    entries.mkdir()
    (entries / "escalera.toml").write_text(
        'id = "escalera"\nauthor_url = "https://github.com/Ana-Lima"\n',
        encoding="utf-8")
    monkeypatch.setattr(automerge, "ENTRIES", entries)

    class World:
        pulls, files, clean, calls, comments, broken = [], {}, True, [], "", ()

    w = World()
    w.calls = []

    def run(*args, binary=False):
        w.calls.append(args)
        if args[:3] == ("gh", "pr", "merge") and int(args[3]) in w.broken:
            raise subprocess.CalledProcessError(1, args)
        return w.comments
    monkeypatch.setattr(sweep, "run", run)
    monkeypatch.setattr(sweep, "open_pulls", lambda repo: w.pulls)
    monkeypatch.setattr(sweep, "changed_files", lambda repo, n: w.files[n])
    monkeypatch.setattr(sweep, "clean_check", lambda *a: w.clean)
    w.did = lambda *what: [c for c in w.calls if c[:len(what)] == what]
    return w


def test_a_clean_new_version_is_merged_and_published(world):
    world.pulls, world.files = [_pull(1)], {1: UPDATE}
    assert sweep.sweep("o/r", now=NOW) == (["escalera"], 0)
    merge, = world.did("gh", "pr", "merge")
    assert merge[-2:] == ("--match-head-commit", SHA)   # the commit checked
    assert len(world.did("gh", "workflow", "run")) == 1


def test_a_check_with_something_to_read_waits(world):
    world.pulls, world.files, world.clean = [_pull(1)], {1: UPDATE}, False
    assert sweep.sweep("o/r", now=NOW) == ([], 0)
    assert not world.calls


@pytest.mark.parametrize("pull, files", [
    (_pull(1, draft=True), UPDATE),
    (_pull(1, author="other"), UPDATE),
    (_pull(1), UPDATE + [("modified", ".github/workflows/check.yml")]),
    (_pull(1), UPDATE + [("modified", "tools/sweep.py")]),
])
def test_the_rest_is_not_merged(world, pull, files):
    world.pulls, world.files = [pull], {1: files}
    assert sweep.sweep("o/r", now=NOW) == ([], 0)
    assert not world.calls


def test_a_new_entry_is_greeted_once_and_never_merged(world):
    world.pulls, world.files = [_pull(1)], {1: NEW}
    sweep.sweep("o/r", now=NOW)
    said, = world.did("gh", "pr", "comment")
    assert sweep.MARK in said[-1] and "Gracias" in said[-1]
    assert not world.did("gh", "pr", "merge")
    world.calls.clear()
    world.comments = said[-1]
    sweep.sweep("o/r", now=NOW)
    assert not world.did("gh", "pr", "comment")


@pytest.mark.parametrize("kw", [{"association": "MEMBER"},
                                {"created": "2026-12-01T10:00:00Z"}])
def test_the_team_and_old_ones_are_not_greeted(world, kw):
    world.pulls, world.files = [_pull(1, **kw)], {1: NEW}
    sweep.sweep("o/r", now=NOW)
    assert not world.calls


def test_one_that_fails_does_not_stop_the_others(world):
    world.pulls = [_pull(1), _pull(2)]
    world.files, world.broken = {1: UPDATE, 2: UPDATE}, (1,)
    assert sweep.sweep("o/r", now=NOW) == (["escalera"], 1)
    assert len(world.did("gh", "pr", "comment")) == 1


def test_a_dry_run_touches_nothing(world):
    world.pulls, world.files = [_pull(1), _pull(2)], {1: UPDATE, 2: NEW}
    assert sweep.sweep("o/r", dry_run=True, now=NOW) == ([], 0)
    assert not world.calls


def test_no_workflow_starts_from_a_pull_request_with_write_access():
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        assert "\n  pull_request_target" not in path.read_text(encoding="utf-8")
