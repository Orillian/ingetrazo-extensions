#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeTrazo contributors.
"""Go over the open pull requests, from ``main``, on a schedule.

GitHub blocks ``pull_request_target`` in public repositories by default, so
nothing with write access starts from a pull request any more. Instead,
``.github/workflows/automerge.yml`` runs this every half hour:

- a new version from the author of an entry already here (the rules are
  ``automerge.decide``'s) whose check is clean is merged;
- a pull request that adds an entry gets one word of welcome.

SAFETY: the code that runs is always ``main``'s. From the pull request it
takes the entry and its screenshot, as data, after ``decide`` has accepted
every path; ``catalog.py check`` reads the extension's code and never runs
it. The merge names the commit that was checked: if the author pushes in
between, GitHub refuses it and the next round looks again.

Usage::

    sweep.py OWNER/REPO [--dry-run]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import automerge  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
#: Marks the welcome, so that it is said once.
MARK = "<!-- catalog-welcome -->"
#: Older pull requests are not greeted: someone has seen them by now.
WELCOME_DAYS = 2
_TEAM = ("OWNER", "MEMBER", "COLLABORATOR")
_NEW_ENTRY = re.compile(r"^extensions/[a-z0-9_]+\.toml$")
_SHA = re.compile(r"^[0-9a-f]{40}$")

MERGED = (
    "New version of `{id}` from its author, and the automatic check is "
    "clean: merged automatically. It shows as «Community» until a "
    "maintainer reads the new file. / Nueva versión de `{id}` de su autor y "
    "la revisión automática no encontró nada: fusionada sola. Sale como "
    "«Comunidad» hasta que alguien lea el archivo nuevo.")


def run(*args, binary=False):
    """A command's output; raises CalledProcessError when it fails."""
    r = subprocess.run(args, cwd=ROOT, check=True, stdout=subprocess.PIPE,
                       text=not binary)
    return r.stdout


def open_pulls(repo):
    out = run("gh", "api", f"repos/{repo}/pulls?state=open&base=main&per_page=100",
              "--paginate", "--jq", ".[] | {number, draft, sha: .head.sha, "
              "author: .user.login, created: .created_at, "
              "association: .author_association} | tojson")
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def changed_files(repo, number):
    out = run("gh", "api", f"repos/{repo}/pulls/{number}/files", "--paginate",
              "--jq", ".[] | [.status, .filename] | tojson")
    return [tuple(json.loads(line)) for line in out.splitlines() if line.strip()]


def clean_check(ident, sha, changes) -> bool:
    """The entry as the pull request leaves it, checked over ``main``'s tree,
    which is put back afterwards."""
    if not _SHA.match(sha):
        return False
    run("git", "fetch", "--no-tags", "--depth=1", "origin", sha)
    paths = [path for _status, path in changes]
    try:
        for path in paths:
            target = ROOT / path
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(run("git", "show", f"{sha}:{path}", binary=True))
        r = subprocess.run([sys.executable, "tools/catalog.py", "check", ident],
                           cwd=ROOT, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
        print(r.stdout)
        return r.returncode == 0 and "for the reviewer to read" not in r.stdout
    finally:
        run("git", "checkout", "-q", "HEAD", "--", "extensions", "screenshots")
        run("git", "clean", "-fdq", "--", *paths)


def is_new_entry(changes) -> bool:
    return any(status == "added" and _NEW_ENTRY.match(path)
               for status, path in changes)


def wants_welcome(pull, changes, now) -> bool:
    if pull["association"] in _TEAM or not is_new_entry(changes):
        return False
    created = datetime.fromisoformat(pull["created"].replace("Z", "+00:00"))
    return now - created < timedelta(days=WELCOME_DAYS)


def greet(repo, number):
    said = run("gh", "api", f"repos/{repo}/issues/{number}/comments",
               "--paginate", "--jq", ".[].body")
    if MARK in said:
        return False
    text = (ROOT / "tools" / "welcome.md").read_text(encoding="utf-8")
    run("gh", "pr", "comment", str(number), "-R", repo, "--body", MARK + "\n" + text)
    return True


def sweep(repo, dry_run=False, now=None) -> tuple[list[str], int]:
    """``(ids merged, pull requests that failed)``. One that fails does not
    stop the others."""
    now = now or datetime.now(timezone.utc)
    merged, failed = [], 0
    for pull in open_pulls(repo):
        number = pull["number"]
        if pull["draft"]:
            continue
        try:
            changes = changed_files(repo, number)
            ident, why = automerge.decide(pull["author"], changes)
            if ident is None:
                print(f"#{number}: left for a maintainer: {why}.")
                if wants_welcome(pull, changes, now) and not dry_run:
                    greet(repo, number)
                continue
            if not clean_check(ident, pull["sha"], changes):
                print(f"#{number}: {ident}: the check has something to read.")
                continue
            print(f"#{number}: {ident}: {'would be ' if dry_run else ''}merged.")
            if dry_run:
                continue
            run("gh", "pr", "merge", str(number), "-R", repo, "--squash",
                "--match-head-commit", pull["sha"])
            merged.append(ident)
            run("gh", "pr", "comment", str(number), "-R", repo,
                "--body", MERGED.format(id=ident))
        except (subprocess.CalledProcessError, OSError, ValueError) as e:
            print(f"#{number}: {e}", file=sys.stderr)
            failed += 1
    if merged:
        # A merge made with the workflow's token starts no other workflow.
        run("gh", "workflow", "run", "publish.yml", "-R", repo, "--ref", "main")
    return merged, failed


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    dry = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    if len(args) != 1:
        print(__doc__.split("Usage::")[1], file=sys.stderr)
        return 2
    _merged, failed = sweep(args[0], dry)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
