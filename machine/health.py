"""Org health check: the newest run of every workflow, plus the public endpoints.

Why this exists: automations here fail quietly. A job that hits GitHub's 6-hour
ceiling is reported as *cancelled*, not failed; a workflow that does all its
work and dies at `git push` looks like nothing happened; a Pages deploy blocked
by an environment rule leaves no log at all. Each of those went unnoticed for
days. This treats anything other than success/skipped as a problem.

One exception: GitHub's dynamic "Dependabot Updates" workflow cannot be
disabled, and its old runs outlive the `.github/dependabot.yml` (or `.yaml`)
that started them. Without that file no version update can run, so in a
repository that has neither the workflow is skipped as a leftover.

A second section, "standard", checks each repository against the
organisation standard: default branch, labels against `labels.yml` in the
`.github` repository, the files every repository keeps, description,
homepage and topics, references to closed milestones, and whether the latest
release tag is the head of the release branch.

It only reads. The report goes to stdout and the run's step summary; nothing
is written to GitHub and nobody is mentioned, so it runs only when a person
starts it.

Run with: python -m machine.health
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

from machine import labels as labelset

API = "https://api.github.com"
CONFIG = Path(__file__).with_name("repos.json")

# Conclusions that mean the run did its job. Everything else is surfaced —
# `cancelled` and `timed_out` included, because that is how silent failures look.
HEALTHY = {"success", "skipped", "neutral"}

# Automation must act as github-actions[bot], never as a person. Any other
# secret in an active workflow is usually a personal token, and automation
# must never run under one.
SECRET = re.compile(r"secrets\.(\w+)")
BUILTIN_TOKEN = "GITHUB_TOKEN"

# GitHub's own workflow for Dependabot, present even after its config is gone.
DEPENDABOT_WORKFLOW = "dynamic/dependabot/"
DEPENDABOT_CONFIGS = ("dependabot.yml", "dependabot.yaml")


@dataclass
class Finding:
    where: str
    what: str
    url: str = ""
    section: str = "runs"  # "runs" (workflows and endpoints) or "standard"


def _get(url: str, token: str | None) -> Any:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    if token and url.startswith(API):
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _get_text(url: str, token: str | None) -> str:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw+json"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def foreign_secrets(workflow_text: str, allowed: set[str] = frozenset()) -> list[str]:
    """Secrets a workflow uses other than the built-in token (and any allowed)."""
    return sorted(set(SECRET.findall(workflow_text)) - {BUILTIN_TOKEN} - allowed)


def token_finding(where: str, workflow_text: str, url: str, allowed: set[str] = frozenset()) -> Finding | None:
    names = foreign_secrets(workflow_text, allowed)
    if not names:
        return None
    return Finding(where, f"uses {', '.join(names)} — automation must not run as a person", url)


def latest_runs(runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Newest completed run per workflow name. `runs` arrive newest first."""
    newest: dict[str, dict[str, Any]] = {}
    for run in runs:
        if run.get("status") != "completed":
            continue
        newest.setdefault(run["name"], run)
    return newest


def run_findings(repo: str, branch: str, runs: list[dict[str, Any]]) -> list[Finding]:
    return [
        Finding(f"{repo}@{branch} · {name}", run.get("conclusion") or "unknown", run.get("html_url", ""))
        for name, run in sorted(latest_runs(runs).items())
        if run.get("conclusion") not in HEALTHY
    ]


def endpoint_finding(name: str, url: str, expect: str, body: Any) -> Finding | None:
    if not isinstance(body, dict) or expect not in body:
        return Finding(name, f"response has no `{expect}` field", url)
    return None


def workflow_token_findings(repo: str, branch: str, workflow: dict[str, Any],
                            token: str | None, allowed: set[str]) -> list[Finding]:
    """Flag an active workflow that reads a secret other than GITHUB_TOKEN.

    Only active workflows count: disabling one in the Actions settings is
    enough to stop it acting, and clears the finding.
    """
    path = workflow.get("path", "")
    if not path.startswith(".github/workflows/"):
        return []  # dynamic workflows such as pages-build-deployment have no file
    where = f"{repo}@{branch} · {workflow['name']}"
    try:
        text = _get_text(f"{API}/repos/{repo}/contents/{path}?ref={branch}", token)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []  # the file is not on this branch
        return [Finding(where, f"could not read workflow file: {exc}")]
    except urllib.error.URLError as exc:
        return [Finding(where, f"could not read workflow file: {exc}")]
    finding = token_finding(where, text, f"https://github.com/{repo}/blob/{branch}/{path}", allowed)
    return [finding] if finding else []


def dependabot_configured(repo: str, token: str | None) -> bool:
    """Whether the repository has `.github/dependabot.yml` or `.yaml` on its default branch.

    GitHub accepts either name, so `.yaml` is tried only when `.yml` is a 404,
    and only two 404s mean there is none. Any other failure counts as
    configured, so a lookup that went wrong never hides a real Dependabot failure.
    """
    for name in DEPENDABOT_CONFIGS:
        try:
            _get(f"{API}/repos/{repo}/contents/.github/{name}", token)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            return True
        except urllib.error.URLError:
            return True
        return True
    return False


def leftover_workflow(workflow: dict[str, Any], has_dependabot_config: bool) -> bool:
    """Dependabot's dynamic workflow in a repository with no Dependabot config."""
    return workflow.get("path", "").startswith(DEPENDABOT_WORKFLOW) and not has_dependabot_config


def check(config: dict[str, Any], token: str | None) -> list[Finding]:
    findings: list[Finding] = []
    for repo in config["repos"]:
        name = repo["name"]
        allowed = set(repo.get("allowed_secrets", []))
        try:
            workflows = _get(f"{API}/repos/{name}/actions/workflows?per_page=100", token)
        except urllib.error.URLError as exc:
            findings.append(Finding(name, f"could not list workflows: {exc}"))
            continue
        # One lookup per repository, and only if Dependabot's workflow is there.
        has_dependabot_config = not any(
            w.get("path", "").startswith(DEPENDABOT_WORKFLOW) for w in workflows.get("workflows", [])
        ) or dependabot_configured(name, token)
        for branch in repo["branches"]:
            # One query per workflow, not "the last N runs": a weekly job would
            # scroll out of any fixed window behind the daily ones, and weekly
            # jobs are exactly the ones that fail unnoticed.
            runs: list[dict[str, Any]] = []
            for workflow in workflows.get("workflows", []):
                if workflow.get("state") != "active" or leftover_workflow(workflow, has_dependabot_config):
                    continue
                url = (f"{API}/repos/{name}/actions/workflows/{workflow['id']}/runs"
                       f"?branch={branch}&status=completed&per_page=1")
                try:
                    runs.extend(_get(url, token).get("workflow_runs", []))
                except urllib.error.URLError as exc:
                    findings.append(Finding(f"{name} · {workflow['name']}", f"could not read runs: {exc}"))
                findings.extend(workflow_token_findings(name, branch, workflow, token, allowed))
            findings.extend(run_findings(name, branch, runs))

    for endpoint in config["endpoints"]:
        try:
            body = _get(endpoint["url"], None)
        except (urllib.error.URLError, json.JSONDecodeError) as exc:
            findings.append(Finding(endpoint["name"], f"unreachable: {exc}", endpoint["url"]))
            continue
        finding = endpoint_finding(endpoint["name"], endpoint["url"], endpoint["expect"], body)
        if finding:
            findings.append(finding)
    return findings


# --- the organisation standard -------------------------------------------------

# Files every repository keeps, and where GitHub looks for each of them.
REQUIRED_FILES = ("README", "LICENSE", "CODEOWNERS", "VERSIONING.md")
FILE_PLACES = {
    "README": ("", ".github", "docs", "profile"),
    "LICENSE": ("",),
    "CODEOWNERS": ("", ".github", "docs"),
}
MIN_TOPICS = 5
TAG_PATTERNS = {
    "data": re.compile(r"data-\d{4}\.\d{2}\.\d{2}"),
    "code": re.compile(r"v\d+\.\d+\.\d+"),
}
SEARCH_PAUSE = 2.0  # seconds between two search calls; search has its own, lower limit


def _standard(where: str, what: str, url: str = "") -> Finding:
    return Finding(where, what, url, section="standard")


def _file_matches(required: str, path: str) -> bool:
    folder, _, name = path.rpartition("/")
    if required in FILE_PLACES:
        if folder not in FILE_PLACES[required]:
            return False
        stem = name.split(".", 1)[0].upper()
        if required == "LICENSE":
            return stem in {"LICENSE", "LICENCE", "COPYING"}
        if required == "README":
            return stem == "README"
        return name == required
    return path == required


def missing_files(paths: set[str], required: tuple[str, ...] | list[str] = REQUIRED_FILES) -> list[str]:
    """The required files that none of `paths` provides."""
    return [name for name in required if not any(_file_matches(name, path) for path in paths)]


def settings_findings(repo: str, info: dict[str, Any]) -> list[Finding]:
    findings = []
    if not (info.get("description") or "").strip():
        findings.append(_standard(repo, "no description"))
    if info.get("has_pages") and not (info.get("homepage") or "").strip():
        findings.append(_standard(repo, "has a Pages site but no homepage URL"))
    topics = info.get("topics") or []
    if len(topics) < MIN_TOPICS:
        findings.append(_standard(repo, f"{len(topics)} topic(s); the standard asks for at least {MIN_TOPICS}"))
    return findings


def label_findings(repo: str, wanted: list[labelset.Label], current: list[labelset.Label]) -> list[Finding]:
    url = f"https://github.com/{repo}/labels"
    return [_standard(repo, f"label `{change.name}`: {change.detail}", url)
            for change in labelset.diff(wanted, current)]


def release_finding(repo: str, kind: str, tag: str | None, tag_sha: str | None,
                    branch: str, head_sha: str) -> Finding | None:
    releases = f"https://github.com/{repo}/releases"
    if tag is None:
        return _standard(repo, "no release yet", releases)
    if not TAG_PATTERNS[kind].fullmatch(tag):
        example = "data-YYYY.MM.DD" if kind == "data" else "vX.Y.Z"
        return _standard(repo, f"latest release tag `{tag}` is not named {example}", releases)
    if tag_sha != head_sha:
        return _standard(repo, f"latest release `{tag}` is not the head of `{branch}` "
                               f"({(tag_sha or '?')[:7]} vs {head_sha[:7]}); a release is due", releases)
    return None


def _get_all(url: str, token: str | None) -> list[Any]:
    items: list[Any] = []
    page = 1
    while True:
        batch = _get(f"{url}{'&' if '?' in url else '?'}per_page=100&page={page}", token)
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


def _listing(repo: str, folder: str, token: str | None) -> list[dict[str, Any]]:
    try:
        return _get(f"{API}/repos/{repo}/contents/{folder}", token)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise


def _repo_paths(repo: str, token: str | None) -> set[str]:
    """Top-level paths, plus the files in the folders GitHub searches for community files."""
    root = _listing(repo, "", token)
    paths = {item["path"] for item in root}
    for item in root:
        if item["type"] == "dir" and item["path"] in {".github", "docs", "profile"}:
            paths |= {sub["path"] for sub in _listing(repo, item["path"], token)}
    return paths


def _sha(repo: str, ref: str, token: str | None) -> str | None:
    try:
        return _get(f"{API}/repos/{repo}/commits/{urllib.parse.quote(ref, safe='')}", token)["sha"]
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 422}:
            return None
        raise


def load_label_set(token: str | None) -> list[labelset.Label] | None:
    """The organisation label set, or None when `.github` has no labels.yml yet."""
    url = (f"{API}/repos/{labelset.LABELS_REPO}/contents/{labelset.LABELS_FILE}"
           f"?ref={labelset.LABELS_BRANCH}")
    try:
        return labelset.parse_labels(_get_text(url, token))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def repo_standard_findings(entry: dict[str, Any], token: str | None,
                           label_set: list[labelset.Label] | None) -> tuple[list[Finding], list[str]]:
    """Findings for one repository, and the titles of its closed milestones."""
    repo = entry["name"]
    findings: list[Finding] = []
    info = _get(f"{API}/repos/{repo}", token)

    expected = entry.get("default_branch")
    if expected and info.get("default_branch") != expected:
        findings.append(_standard(repo, f"default branch is `{info.get('default_branch')}`, "
                                        f"repos.json says `{expected}`"))

    if label_set is not None:
        current = [labelset.Label(item["name"], item["color"].lower(), item.get("description") or "")
                   for item in _get_all(f"{API}/repos/{repo}/labels", token)]
        findings.extend(label_findings(repo, label_set, current))

    for name in missing_files(_repo_paths(repo, token), entry.get("required_files", REQUIRED_FILES)):
        findings.append(_standard(repo, f"no {name}", f"https://github.com/{repo}"))

    findings.extend(settings_findings(repo, info))

    closed = _get_all(f"{API}/repos/{repo}/milestones?state=closed", token)
    for milestone in closed:
        issues = _get_all(f"{API}/repos/{repo}/issues?milestone={milestone['number']}&state=open", token)
        for issue in issues:
            kind = "pull request" if "pull_request" in issue else "issue"
            findings.append(_standard(repo, f"open {kind} #{issue['number']} is in closed milestone "
                                            f"“{milestone['title']}”", issue.get("html_url", "")))

    release = entry.get("release")
    if release:
        branch = release.get("branch", "main")
        try:
            latest = _get(f"{API}/repos/{repo}/releases/latest", token)
            tag = latest["tag_name"]
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            tag = None
        head = _sha(repo, branch, token)
        if head is None:
            findings.append(_standard(repo, f"release branch `{branch}` does not exist"))
        else:
            finding = release_finding(repo, release.get("kind", "data"), tag,
                                      _sha(repo, tag, token) if tag else None, branch, head)
            if finding:
                findings.append(finding)
    return findings, [milestone["title"] for milestone in closed]


def mention_findings(titles: list[str], org: str, token: str | None,
                     sleep: Callable[[float], None] = time.sleep) -> list[Finding]:
    """Files on default branches and open issues that name a closed milestone.

    GitHub's search needs a token and indexes default branches only.
    """
    if not titles:
        return []
    if not token:
        return [_standard(org, "closed-milestone search skipped: GitHub search needs GITHUB_TOKEN")]
    findings: list[Finding] = []
    calls = 0
    for title in sorted(set(titles)):
        for kind, query in (("code", f'"{title}" org:{org}'),
                            ("issues", f'"{title}" org:{org} is:open')):
            if calls:
                sleep(SEARCH_PAUSE)
            calls += 1
            url = f"{API}/search/{kind}?q={urllib.parse.quote(query)}&per_page=100"
            for item in _get(url, token).get("items", []):
                if kind == "code":
                    repo = item["repository"]["full_name"]
                    findings.append(_standard(repo, f"`{item['path']}` names closed milestone “{title}”",
                                              item.get("html_url", "")))
                else:
                    repo = item["repository_url"].split("/repos/", 1)[1]
                    noun = "pull request" if "pull_request" in item else "issue"
                    findings.append(_standard(repo, f"open {noun} #{item['number']} names closed "
                                                    f"milestone “{title}”", item.get("html_url", "")))
    return findings


def check_standard(config: dict[str, Any], token: str | None,
                   sleep: Callable[[float], None] = time.sleep) -> list[Finding]:
    findings: list[Finding] = []
    try:
        label_set = load_label_set(token)
    except (urllib.error.URLError, ValueError) as exc:
        label_set = None
        findings.append(_standard(labelset.LABELS_REPO, f"could not read {labelset.LABELS_FILE}: {exc}"))
    else:
        if label_set is None:
            findings.append(_standard(labelset.LABELS_REPO, f"no {labelset.LABELS_FILE} on "
                                      f"`{labelset.LABELS_BRANCH}` yet; label check skipped"))
    titles: list[str] = []
    for entry in config["repos"]:
        try:
            repo_findings, closed = repo_standard_findings(entry, token, label_set)
        except (urllib.error.URLError, KeyError, TypeError) as exc:
            findings.append(_standard(entry["name"], f"could not check the standard: {exc}"))
            continue
        findings.extend(repo_findings)
        titles.extend(closed)
    org = config["repos"][0]["name"].split("/")[0] if config["repos"] else ""
    try:
        mentions = mention_findings(titles, org, token, sleep)
    except urllib.error.URLError as exc:
        mentions = [_standard(org, f"closed-milestone search failed: {exc}")]
    # An open issue assigned to a closed milestone is already listed once.
    seen = {(f.where, f.url) for f in findings if f.url}
    findings.extend(f for f in mentions if (f.where, f.url) not in seen or not f.url)
    return findings


def _table(findings: list[Finding]) -> list[str]:
    lines = ["| Where | Result |", "|---|---|"]
    for f in findings:
        where = f"[{f.where}]({f.url})" if f.url else f.where
        lines.append(f"| {where} | {f.what} |")
    return lines


def render(findings: list[Finding], config: dict[str, Any], standard: list[Finding] | None = None) -> str:
    checked = ", ".join(repo["name"].split("/")[1] for repo in config["repos"])
    if not findings:
        lines = [f"## Org health: all clear", "",
                 f"Checked {checked} and {len(config['endpoints'])} public endpoints."]
    else:
        lines = [
            f"## Org health: {len(findings)} problem(s)",
            "",
            f"Checked {checked} and {len(config['endpoints'])} public endpoints. "
            "`cancelled` and `timed_out` are listed on purpose: that is how a job "
            "killed at a time limit reports itself.",
            "",
            *_table(findings),
        ]
    if standard is not None:
        lines += ["", f"## Standard: {len(standard)} problem(s)" if standard else "## Standard: all clear", ""]
        if standard:
            lines += ["One line per problem; settings are changed by hand.", "", *_table(standard)]
        else:
            lines.append("Every repository follows the checked parts of the organisation standard.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-standard", action="store_true",
                        help="report workflow runs, secrets and endpoints only")
    args = parser.parse_args(argv)

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    token = os.environ.get("GITHUB_TOKEN")
    findings = check(config, token)
    standard = None if args.skip_standard else check_standard(config, token)
    report = render(findings, config, standard)
    print(report)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        Path(summary).write_text(report, encoding="utf-8")
    # The report is the output; a red run would only add a second alert.
    return 0


if __name__ == "__main__":
    sys.exit(main())
