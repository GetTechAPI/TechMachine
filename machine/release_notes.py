"""Draft the release notes of a data repository from two of its commits.

Reads a local clone and prints Markdown in the organisation's release format:

    ### Additions    slugs that exist in NEW and not in OLD, per collection
    ### Removals     slugs that existed in OLD and not in NEW, per collection
    ### Corrections  left for the maintainer to fill in
    ### Statistics   records and verified records per collection, with the change

A collection is a folder directly under `data/`; folders that start with `_`
(working state such as `data/_verify`) are not collections. A record is a
`.json` file in a collection, and its slug is the file name. A record that
moves to another folder of the same collection keeps its slug, so it is
neither added nor removed. A record is verified when its `verified` field is
`true`.

It only reads: no checkout, no fetch, nothing written. Pull request numbers
are not known from the data; add them to each line by hand.

Run with:
    python -m machine.release_notes ../TechAPI data-2026.12.11 origin/main
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

DATA = "data"
LIST_LIMIT = 30  # more additions than this in one collection are given as a count


@dataclass
class Stats:
    records: int = 0
    verified: int = 0


@dataclass
class Snapshot:
    """Every record of one commit: collection -> slug -> blob id."""
    records: dict[str, dict[str, str]] = field(default_factory=dict)


def git(repo: Path, *args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], input=stdin,
                          check=True, capture_output=True).stdout


def record_key(path: str) -> tuple[str, str] | None:
    """(collection, slug) for a record path, or None for anything else."""
    parts = path.split("/")
    if len(parts) < 3 or parts[0] != DATA or not parts[-1].endswith(".json"):
        return None
    if parts[1].startswith(("_", ".")):
        return None
    return parts[1], parts[-1][: -len(".json")]


def snapshot(repo: Path, ref: str) -> Snapshot:
    snap = Snapshot()
    out = git(repo, "ls-tree", "-r", "-z", "--full-tree", ref, "--", f"{DATA}/")
    for entry in out.split(b"\0"):
        if not entry:
            continue
        meta, path = entry.decode("utf-8").split("\t", 1)
        _, kind, blob = meta.split()
        key = record_key(path)
        if kind == "blob" and key:
            snap.records.setdefault(key[0], {})[key[1]] = blob
    return snap


def verified_blobs(repo: Path, blobs: set[str]) -> set[str]:
    """The blobs whose JSON has `"verified": true`, read in one `cat-file` pass."""
    if not blobs:
        return set()
    verified: set[str] = set()
    # Streamed: a large catalog (game-catalog has ~1M records) does not fit in
    # memory as one cat-file output. A thread feeds the ids while this reads.
    process = subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert process.stdin is not None and process.stdout is not None

    def feed(stdin=process.stdin) -> None:
        try:
            for blob in blobs:
                stdin.write(blob.encode() + b"\n")
        finally:
            stdin.close()

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    for _ in range(len(blobs)):
        header = process.stdout.readline().split()
        if len(header) != 3:
            raise RuntimeError(f"git cat-file: unexpected answer {header!r}")
        blob, size = header[0].decode(), int(header[2])
        body = process.stdout.read(size)
        process.stdout.read(1)  # the newline after each body
        if b'"verified"' not in body:
            continue
        try:
            record = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(record, dict) and record.get("verified") is True:
            verified.add(blob)
    writer.join()
    process.stdout.close()
    if process.wait() != 0:
        raise RuntimeError("git cat-file failed")
    return verified


def statistics(snap: Snapshot, verified: set[str]) -> dict[str, Stats]:
    return {collection: Stats(len(slugs), sum(blob in verified for blob in slugs.values()))
            for collection, slugs in snap.records.items()}


def changes(old: Snapshot, new: Snapshot) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    added: dict[str, list[str]] = {}
    removed: dict[str, list[str]] = {}
    for collection in sorted(set(old.records) | set(new.records)):
        before = set(old.records.get(collection, {}))
        after = set(new.records.get(collection, {}))
        if after - before:
            added[collection] = sorted(after - before)
        if before - after:
            removed[collection] = sorted(before - after)
    return added, removed


def _signed(number: int) -> str:
    return f"+{number:,}" if number > 0 else f"{number:,}" if number < 0 else "0"


def render(added: dict[str, list[str]], removed: dict[str, list[str]],
           before: dict[str, Stats], after: dict[str, Stats], old: str, new: str) -> str:
    lines = [f"<!-- Draft from {old}..{new}. Add the pull request number to each line. -->", ""]

    if added:
        lines += ["### Additions", ""]
        for collection, slugs in added.items():
            if len(slugs) > LIST_LIMIT:
                lines.append(f"- `{collection}`: {len(slugs):,} records")
            else:
                lines.append(f"- `{collection}`: " + ", ".join(f"`{slug}`" for slug in slugs))
        lines.append("")

    if removed:
        # Removals are a promise to the people who link to a slug: every one is
        # listed, folded away when the list is long.
        lines += ["### Removals", ""]
        for collection, slugs in removed.items():
            names = ", ".join(f"`{slug}`" for slug in slugs)
            if len(slugs) > LIST_LIMIT:
                lines += [f"- `{collection}`: {len(slugs):,} records",
                          "", f"  <details><summary>Every removed `{collection}` slug</summary>", "",
                          f"  {names}", "", "  </details>"]
            else:
                lines.append(f"- `{collection}`: {names}")
        lines.append("")

    lines += ["### Corrections", "", "<!-- One line per correction, with its pull request number. -->", ""]

    lines += ["### Statistics", "",
              "| Collection | Records | Change | Verified | Change |",
              "| --- | ---: | ---: | ---: | ---: |"]
    total_before, total_after = Stats(), Stats()
    for collection in sorted(set(before) | set(after)):
        b, a = before.get(collection, Stats()), after.get(collection, Stats())
        lines.append(f"| `{collection}` | {a.records:,} | {_signed(a.records - b.records)} "
                     f"| {a.verified:,} | {_signed(a.verified - b.verified)} |")
        total_before.records += b.records
        total_before.verified += b.verified
        total_after.records += a.records
        total_after.verified += a.verified
    lines.append(f"| **Total** | **{total_after.records:,}** | **{_signed(total_after.records - total_before.records)}** "
                 f"| **{total_after.verified:,}** | **{_signed(total_after.verified - total_before.verified)}** |")
    return "\n".join(lines) + "\n"


def draft(repo: Path, old: str, new: str) -> str:
    before_snap, after_snap = snapshot(repo, old), snapshot(repo, new)
    blobs = {blob for snap in (before_snap, after_snap)
             for slugs in snap.records.values() for blob in slugs.values()}
    verified = verified_blobs(repo, blobs)  # a blob unchanged between the two is read once
    added, removed = changes(before_snap, after_snap)
    return render(added, removed, statistics(before_snap, verified),
                  statistics(after_snap, verified), old, new)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", type=Path, help="path to a local clone of a data repository")
    parser.add_argument("old", help="the previous release: a tag or a commit")
    parser.add_argument("new", help="this release: a tag or a commit")
    args = parser.parse_args(argv)
    try:
        print(draft(args.repo, args.old, args.new), end="")
    except subprocess.CalledProcessError as exc:
        print(f"git failed: {exc.stderr.decode('utf-8', 'replace').strip()}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
