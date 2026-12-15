"""No workflow runs on a schedule or opens, approves or merges a pull request.

Pull requests in the organisation are opened by hand. The rule holds for this
repository's workflows and for the ones the satellite template generates.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_DIRS = (
    ROOT / ".github" / "workflows",
    ROOT / "machine" / "satellite_template" / ".github" / "workflows",
)

FORBIDDEN = {
    "a schedule": re.compile(r"^\s*(?:-\s*)?schedule\s*:", re.MULTILINE),
    "a token that can write pull requests, issues or contents": re.compile(
        r"^\s*(?:pull-requests|issues|contents)\s*:\s*write\b|^\s*permissions\s*:\s*write-all\b",
        re.MULTILINE),
    "a command that opens, approves or merges a pull request, or opens an issue": re.compile(
        r"\bgh\s+pr\s+(?:create|merge|review)\b|\bgh\s+issue\s+create\b"),
    "an API call that opens, approves or merges a pull request, or opens an issue": re.compile(
        r"\bpulls\.(?:create|merge|createReview)\b|\bissues\.create\b(?!Comment)"),
    "an action that opens a pull request": re.compile(r"create-pull-request", re.IGNORECASE),
    "a call to the label tool, which writes when asked": re.compile(r"machine[./]labels"),
}


def automation(workflow_text: str) -> list[str]:
    """What a workflow does that only a person may do."""
    return [what for what, pattern in FORBIDDEN.items() if pattern.search(workflow_text)]


def workflow_files() -> list[Path]:
    return sorted(path for folder in WORKFLOW_DIRS
                  for pattern in ("*.yml", "*.yaml") for path in folder.glob(pattern))


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_workflow_leaves_pull_requests_and_schedules_to_people(path: Path):
    assert automation(path.read_text(encoding="utf-8")) == []


def test_the_rule_catches_each_kind_of_automation():
    assert automation("on:\n  schedule:\n    - cron: '0 3 * * *'\n") == ["a schedule"]
    assert len(automation("permissions:\n  pull-requests: write\n")) == 1
    assert len(automation("permissions: write-all\n")) == 1
    assert len(automation("      run: gh pr create --fill\n")) == 1
    assert len(automation("      run: gh pr merge 3 --squash\n")) == 1
    assert len(automation("            await github.rest.pulls.create({ owner, repo })\n")) == 1
    assert len(automation("            await github.rest.issues.create({ owner, repo })\n")) == 1
    assert len(automation("      - uses: peter-evans/create-pull-request@v7\n")) == 1
    assert len(automation("      run: python -m machine.labels --repo o/r --apply\n")) == 1


def test_the_rule_allows_what_the_workflows_do():
    allowed = (
        "on:\n  workflow_dispatch:\n  pull_request:\n    types: [labeled]\n"
        "permissions:\n  contents: read\n  pages: write\n  id-token: write\n"
        "            await github.rest.issues.createComment({ owner, repo, issue_number, body })\n"
        "            await github.rest.issues.updateComment({ owner, repo, comment_id, body })\n"
    )
    assert automation(allowed) == []
