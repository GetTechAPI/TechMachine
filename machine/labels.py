"""Compare a repository's labels with the organisation's label set.

The label set is `labels.yml` at the root of the `.github` repository's
`main` branch: a list of labels, each with a `name`, a `color` and a
`description`. Without options this only reads and prints the difference for
every repository in `machine/repos.json`.

With `--apply` and one `--repo`, it creates the missing labels and corrects
the colour and description of the differing ones, one change at a time and
at least 60 seconds apart. It never deletes a label: one that is not in the
set is listed and left alone. Nothing runs this on its own; a person starts it.

Run with:
    python -m machine.labels                                   # report, every repository
    python -m machine.labels --repo GetTechAPI/game-catalog    # report, one repository
    GITHUB_TOKEN=... python -m machine.labels --repo GetTechAPI/game-catalog --apply
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

API = "https://api.github.com"
CONFIG = Path(__file__).with_name("repos.json")
LABELS_REPO = "GetTechAPI/.github"
LABELS_FILE = "labels.yml"
LABELS_BRANCH = "main"
WRITE_INTERVAL = 60  # seconds between two writes to GitHub


@dataclass(frozen=True)
class Label:
    name: str
    color: str
    description: str


@dataclass(frozen=True)
class Change:
    """One label that differs from the set. `kind` is create, update or extra."""
    kind: str
    name: str
    detail: str
    wanted: Label | None = None
    current: Label | None = None


# --- labels.yml ---------------------------------------------------------------

_KEY = re.compile(r"^(-\s+)?([A-Za-z_]+)\s*:\s*(.*)$")


def _scalar(text: str) -> str:
    text = text.strip()
    if text[:1] in {'"', "'"}:
        quote = text[0]
        end = text.find(quote, 1)
        while quote == "'" and end != -1 and text[end + 1:end + 2] == "'":
            end = text.find(quote, end + 2)  # '' is an escaped quote
        while quote == '"' and end != -1 and (len(text[:end]) - len(text[:end].rstrip("\\"))) % 2:
            end = text.find(quote, end + 1)  # \" is an escaped quote
        if end == -1:
            raise ValueError(f"unterminated string: {text}")
        inner = text[1:end]
        if quote == "'":
            return inner.replace("''", "'")
        return json.loads(f'"{inner}"')
    return re.sub(r"\s+#.*$", "", text).strip()


def parse_labels(text: str) -> list[Label]:
    """Read the label list from labels.yml.

    Accepts the plain shape the file uses: a top-level list (or a list under
    `labels:`) of mappings with scalar `name`, `color` and `description`.
    The standard library has no YAML parser, and this file needs no more.
    """
    items: list[dict[str, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped == "---" or re.fullmatch(r"labels:\s*(#.*)?", stripped):
            continue
        match = _KEY.match(stripped)
        if not match:
            raise ValueError(f"labels.yml line {number}: cannot read {raw!r}")
        starts_item, key, value = match.groups()
        if starts_item:
            items.append({})
        if not items:
            raise ValueError(f"labels.yml line {number}: {key} outside a list item")
        items[-1][key] = _scalar(value)
    labels = []
    for item in items:
        if "name" not in item or "color" not in item:
            raise ValueError(f"labels.yml: label without name or color: {item}")
        color = item["color"].lstrip("#").lower()
        if not re.fullmatch(r"[0-9a-f]{6}", color):
            raise ValueError(f"labels.yml: {item['name']}: colour {item['color']!r} is not six hex digits")
        labels.append(Label(item["name"], color, item.get("description", "")))
    names = [label.name.lower() for label in labels]
    if len(names) != len(set(names)):
        raise ValueError("labels.yml: a label name appears twice")
    return labels


# --- the difference ------------------------------------------------------------

def diff(wanted: list[Label], current: list[Label]) -> list[Change]:
    """What would make `current` match `wanted`, without deleting anything.

    GitHub compares label names without case, so a different case is an
    update (a rename), not a missing label.
    """
    have = {label.name.lower(): label for label in current}
    changes: list[Change] = []
    for label in wanted:
        existing = have.get(label.name.lower())
        if existing is None:
            changes.append(Change("create", label.name, "missing", wanted=label))
            continue
        parts = []
        if existing.name != label.name:
            parts.append(f"name {existing.name!r} → {label.name!r}")
        if existing.color.lower() != label.color:
            parts.append(f"colour {existing.color.lower()} → {label.color}")
        if existing.description != label.description:
            parts.append(f"description {existing.description!r} → {label.description!r}")
        if parts:
            changes.append(Change("update", label.name, "; ".join(parts), wanted=label, current=existing))
    names = {label.name.lower() for label in wanted}
    for label in current:
        if label.name.lower() not in names:
            changes.append(Change("extra", label.name, "not in labels.yml (left alone)", current=label))
    return changes


def describe(change: Change) -> str:
    return f"{change.kind:<6} {change.name}: {change.detail}"


# --- GitHub ----------------------------------------------------------------------

def _request(method: str, url: str, token: str | None, body: dict[str, Any] | None = None,
             accept: str = "application/vnd.github+json") -> Any:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Accept": accept})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = response.read().decode("utf-8")
    if accept.endswith("raw+json"):
        return payload
    return json.loads(payload) if payload else None


def fetch_label_set(token: str | None) -> list[Label]:
    url = f"{API}/repos/{LABELS_REPO}/contents/{LABELS_FILE}?ref={LABELS_BRANCH}"
    return parse_labels(_request("GET", url, token, accept="application/vnd.github.raw+json"))


def fetch_labels(repo: str, token: str | None) -> list[Label]:
    labels: list[Label] = []
    page = 1
    while True:
        batch = _request("GET", f"{API}/repos/{repo}/labels?per_page=100&page={page}", token)
        labels.extend(Label(item["name"], item["color"].lower(), item.get("description") or "")
                       for item in batch)
        if len(batch) < 100:
            return labels
        page += 1


def apply(repo: str, changes: list[Change], token: str,
          request: Callable[..., Any] = _request, sleep: Callable[[float], None] = time.sleep,
          interval: float = WRITE_INTERVAL, out=sys.stdout) -> int:
    """Create and update labels one at a time, `interval` seconds apart. Never deletes."""
    writes = [change for change in changes if change.kind in {"create", "update"}]
    for index, change in enumerate(writes):
        if index:
            sleep(interval)
        label = change.wanted
        assert label is not None
        if change.kind == "create":
            request("POST", f"{API}/repos/{repo}/labels", token,
                    {"name": label.name, "color": label.color, "description": label.description})
        else:
            assert change.current is not None
            name = urllib.parse.quote(change.current.name, safe="")
            request("PATCH", f"{API}/repos/{repo}/labels/{name}", token,
                    {"new_name": label.name, "color": label.color, "description": label.description})
        print(f"done   {describe(change)}", file=out, flush=True)
    return len(writes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", help="OWNER/NAME; default: every repository in repos.json")
    parser.add_argument("--labels-file", type=Path, help="read the label set from this file, not from .github")
    parser.add_argument("--apply", action="store_true",
                        help="create and update labels in --repo, one write every 60 seconds; never deletes")
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN")
    if args.apply and not args.repo:
        parser.error("--apply changes one repository at a time: name it with --repo")
    if args.apply and not token:
        parser.error("--apply needs GITHUB_TOKEN with write access to the repository's issues")

    try:
        wanted = (parse_labels(args.labels_file.read_text(encoding="utf-8")) if args.labels_file
                  else fetch_label_set(token))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print(f"{LABELS_FILE} is not on {LABELS_REPO}@{LABELS_BRANCH} yet; nothing to compare.")
            return 1
        raise

    if args.repo:
        repos = [args.repo]
    else:
        repos = [repo["name"] for repo in json.loads(CONFIG.read_text(encoding="utf-8"))["repos"]]

    for repo in repos:
        changes = diff(wanted, fetch_labels(repo, token))
        print(f"## {repo}: " + ("matches labels.yml" if not changes else f"{len(changes)} difference(s)"))
        for change in changes:
            print(f"  {describe(change)}")
        if args.apply:
            pending = sum(change.kind != "extra" for change in changes)
            if pending:
                print(f"applying {pending} change(s), {WRITE_INTERVAL} s apart")
                apply(repo, changes, token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
