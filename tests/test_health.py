"""The checks that matter: silent failures surface, stale failures do not."""

from __future__ import annotations

import urllib.error

from machine import health

from machine.health import endpoint_finding, latest_runs, leftover_workflow, render, run_findings


def _run(name: str, conclusion: str | None, status: str = "completed") -> dict:
    return {"name": name, "status": status, "conclusion": conclusion, "html_url": f"https://x/{name}"}


def test_cancelled_is_a_problem():
    # A job killed at GitHub's 6-hour limit reports `cancelled`, not `failure`.
    findings = run_findings("org/repo", "main", [_run("dump-refresh", "cancelled")])
    assert [f.what for f in findings] == ["cancelled"]


def test_timed_out_is_a_problem():
    assert run_findings("org/repo", "main", [_run("deploy", "timed_out")])


def test_success_and_skipped_are_healthy():
    runs = [_run("a", "success"), _run("b", "skipped")]
    assert run_findings("org/repo", "main", runs) == []


def test_only_the_newest_run_per_workflow_counts():
    # Newest first, as the API returns them: a fixed failure is not reported.
    runs = [_run("deploy", "success"), _run("deploy", "failure")]
    assert run_findings("org/repo", "main", runs) == []


def test_a_new_failure_after_a_success_is_reported():
    runs = [_run("deploy", "failure"), _run("deploy", "success")]
    assert len(run_findings("org/repo", "main", runs)) == 1


def test_in_progress_runs_are_ignored():
    runs = [_run("dump", None, status="in_progress"), _run("dump", "success")]
    assert latest_runs(runs)["dump"]["conclusion"] == "success"


def test_dependabot_workflow_without_config_is_a_leftover():
    # TechAPI removed dependabot.yml; GitHub keeps the workflow and its old runs.
    dependabot = {"name": "Dependabot Updates", "path": "dynamic/dependabot/dependabot-updates"}
    assert leftover_workflow(dependabot, has_dependabot_config=False)
    assert not leftover_workflow(dependabot, has_dependabot_config=True)


def _contents(present: set[str]):
    """A stand-in for `_get` where only the named .github files exist."""
    def get(url: str, token: str | None) -> dict:
        if url.rsplit("/", 1)[1] not in present:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        return {}
    return get


def test_either_dependabot_file_counts_as_configured(monkeypatch):
    monkeypatch.setattr(health, "_get", _contents({"dependabot.yml"}))
    assert health.dependabot_configured("org/repo", None)
    monkeypatch.setattr(health, "_get", _contents({"dependabot.yaml"}))
    assert health.dependabot_configured("org/repo", None)
    monkeypatch.setattr(health, "_get", _contents(set()))
    assert not health.dependabot_configured("org/repo", None)


def test_a_failed_lookup_keeps_dependabot_checked(monkeypatch):
    def forbidden(url: str, token: str | None) -> dict:
        raise urllib.error.HTTPError(url, 403, "Forbidden", None, None)
    monkeypatch.setattr(health, "_get", forbidden)
    assert health.dependabot_configured("org/repo", None)


def test_other_workflows_are_never_leftovers():
    pages = {"name": "pages-build-deployment", "path": "dynamic/pages/pages-build-deployment"}
    ci = {"name": "test", "path": ".github/workflows/test.yml"}
    assert not leftover_workflow(pages, has_dependabot_config=False)
    assert not leftover_workflow(ci, has_dependabot_config=False)


def test_a_repo_without_workflows_or_endpoints_is_clean(monkeypatch):
    # The org profile repo (.github) holds community files only: no workflows,
    # no Pages. One listing call, nothing else, and no finding.
    calls = []

    def get(url: str, token: str | None) -> dict:
        calls.append(url)
        return {"total_count": 0, "workflows": []}
    monkeypatch.setattr(health, "_get", get)
    config = {"repos": [{"name": "org/.github", "branches": ["main"]}], "endpoints": []}
    assert health.check(config, None) == []
    assert calls == [f"{health.API}/repos/org/.github/actions/workflows?per_page=100"]
    assert "Checked .github and 0 public endpoints" in render([], config)


def test_a_repo_that_cannot_be_listed_is_reported(monkeypatch):
    def missing(url: str, token: str | None) -> dict:
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
    monkeypatch.setattr(health, "_get", missing)
    config = {"repos": [{"name": "org/gone", "branches": ["main"]}], "endpoints": []}
    findings = health.check(config, None)
    assert [f.where for f in findings] == ["org/gone"]
    assert "could not list workflows" in findings[0].what


def test_repos_json_is_well_formed():
    import json
    config = json.loads(health.CONFIG.read_text(encoding="utf-8"))
    names = [repo["name"] for repo in config["repos"]]
    assert len(names) == len(set(names))
    for repo in config["repos"]:
        assert repo["name"].startswith("GetTechAPI/") and repo["branches"], repo
    for endpoint in config["endpoints"]:
        assert endpoint["url"].startswith("https://") and endpoint["expect"], endpoint


def test_endpoint_without_expected_field_is_a_problem():
    assert endpoint_finding("summary", "https://x", "count", {"other": 1})
    assert endpoint_finding("summary", "https://x", "count", "<html>404</html>")
    assert endpoint_finding("summary", "https://x", "count", {"count": 147}) is None


def test_render_all_clear_and_problem_table():
    config = {"repos": [{"name": "org/repo"}], "endpoints": [{}]}
    assert "all clear" in render([], config)
    problems = render(run_findings("org/repo", "main", [_run("deploy", "cancelled")]), config)
    assert "1 problem" in problems and "| cancelled |" in problems


# --- automation must not run as a person -----------------------------------

from pathlib import Path  # noqa: E402

from machine.health import foreign_secrets, token_finding  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def test_personal_token_is_a_problem():
    text = "token: ${{ secrets.TECHENGINEBOT_TOKEN || secrets.TECHAPI_TOKEN }}"
    finding = token_finding("org/repo@main · weekly-ingest", text, "https://x")
    assert finding and "TECHAPI_TOKEN" in finding.what and "TECHENGINEBOT_TOKEN" in finding.what


def test_builtin_token_is_fine():
    assert token_finding("w", "GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}", "https://x") is None


def test_allowed_secret_is_fine():
    assert foreign_secrets("${{ secrets.SOME_API_KEY }}", {"SOME_API_KEY"}) == []


# TechEngineBot's token is allowed in one place: the label-triggered final check.
BOT_SECRET = {"final-check.yml": {"TECHENGINEBOT_TOKEN"}}


def test_techmachine_itself_uses_only_the_builtin_token():
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        allowed = BOT_SECRET.get(path.name, set())
        assert foreign_secrets(path.read_text(encoding="utf-8"), allowed) == [], path


# --- the organisation standard ---------------------------------------------

import json  # noqa: E402

from machine.health import (  # noqa: E402
    check_standard, mention_findings, missing_files, release_finding, settings_findings)

LABELS_YML = "- name: bug\n  color: d73a4a\n  description: Something isn't working\n"


def test_required_files_where_github_looks_for_them():
    assert missing_files({"README.md", "LICENSE", ".github/CODEOWNERS", "VERSIONING.md"}) == []
    assert missing_files({"profile/README.md", "LICENSE.md", "docs/CODEOWNERS", "VERSIONING.md"}) == []
    assert missing_files({"README.md", "site/LICENSE", "data/CODEOWNERS"}) == [
        "LICENSE", "CODEOWNERS", "VERSIONING.md"]
    assert missing_files({"README.md"}, ["README"]) == []


def test_settings_need_description_homepage_for_a_site_and_five_topics():
    assert settings_findings("o/r", {"description": "x", "homepage": "https://x", "has_pages": True,
                                     "topics": list("abcde")}) == []
    whats = [f.what for f in settings_findings("o/r", {"description": "", "homepage": None,
                                                       "has_pages": True, "topics": ["a"]})]
    assert whats == ["no description", "has a Pages site but no homepage URL",
                     "1 topic(s); the standard asks for at least 5"]
    # No site, no homepage needed.
    assert settings_findings("o/r", {"description": "x", "has_pages": False, "topics": list("abcde")}) == []


def test_release_tag_must_be_named_and_be_the_branch_head():
    assert release_finding("o/r", "data", None, None, "main", "a" * 40).what == "no release yet"
    assert "not named data-YYYY.MM.DD" in release_finding("o/r", "data", "v1.0.0", "a" * 40, "main", "a" * 40).what
    assert "not named vX.Y.Z" in release_finding("o/r", "code", "data-2026.12.16", "a" * 40, "main", "a" * 40).what
    behind = release_finding("o/r", "data", "data-2026.12.16", "b" * 40, "main", "a" * 40)
    assert "not the head of `main`" in behind.what
    assert release_finding("o/r", "code", "v1.2.3", "a" * 40, "main", "a" * 40) is None


class FakeGitHub:
    """Answers the standard section's reads for one repository."""

    def __init__(self, labels_yml: str | None = LABELS_YML, **repo):
        self.labels_yml = labels_yml
        self.repo = {"default_branch": "develop", "description": "d", "homepage": "", "has_pages": False,
                     "topics": list("abcde"), **repo}
        self.urls: list[str] = []

    def get(self, url: str, token):
        self.urls.append(url)
        path = url.split("api.github.com", 1)[1]
        if path.startswith("/search/"):
            return {"items": []}
        routes = {
            "/repos/o/r": self.repo,
            "/repos/o/r/contents/": [{"path": p, "type": "file"} for p in
                                     ("README.md", "LICENSE", "VERSIONING.md")] + [{"path": ".github", "type": "dir"}],
            "/repos/o/r/contents/.github": [{"path": ".github/CODEOWNERS", "type": "file"}],
            "/repos/o/r/commits/main": {"sha": "a" * 40},
            "/repos/o/r/commits/v1.0.0": {"sha": "b" * 40},
            "/repos/o/r/releases/latest": {"tag_name": "v1.0.0"},
        }
        base = path.split("?")[0]
        if base == "/repos/o/r/labels":
            return [{"name": "bug", "color": "D73A4A", "description": "Something isn't working"},
                    {"name": "extra", "color": "ffffff", "description": ""}]
        if base == "/repos/o/r/milestones":
            return [{"number": 1, "title": "Old goal"}]
        if base == "/repos/o/r/issues":
            return [{"number": 7, "html_url": "https://github.com/o/r/issues/7"}]
        if base in routes:
            return routes[base]
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

    def get_text(self, url: str, token):
        if self.labels_yml is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        return self.labels_yml


CONFIG = {"repos": [{"name": "o/r", "default_branch": "develop", "branches": ["develop"],
                     "release": {"kind": "code", "branch": "main"}}], "endpoints": []}


def _standard(monkeypatch, fake: FakeGitHub, token="t") -> list[str]:
    monkeypatch.setattr(health, "_get", fake.get)
    monkeypatch.setattr(health, "_get_text", fake.get_text)
    return [f"{f.where}: {f.what}" for f in check_standard(CONFIG, token, sleep=lambda s: None)]


def test_standard_reports_one_line_per_problem(monkeypatch):
    lines = _standard(monkeypatch, FakeGitHub(default_branch="main"))
    assert lines == [
        "o/r: default branch is `main`, repos.json says `develop`",
        "o/r: label `extra`: not in labels.yml (left alone)",
        "o/r: open issue #7 is in closed milestone “Old goal”",
        "o/r: latest release `v1.0.0` is not the head of `main` (bbbbbbb vs aaaaaaa); a release is due",
    ]


def test_without_labels_yml_the_label_check_is_skipped_once(monkeypatch):
    fake = FakeGitHub(labels_yml=None)
    lines = _standard(monkeypatch, fake)
    assert lines[0] == "GetTechAPI/.github: no labels.yml on `main` yet; label check skipped"
    assert not any("label `" in line for line in lines[1:])
    assert not any("/labels" in url for url in fake.urls)


def test_closed_milestone_search_needs_a_token():
    findings = mention_findings(["Old goal"], "o", None)
    assert [f.what for f in findings] == ["closed-milestone search skipped: GitHub search needs GITHUB_TOKEN"]


def test_closed_milestone_search_finds_files_and_issues(monkeypatch):
    def get(url, token):
        if "/search/code" in url:
            return {"items": [{"path": "scripts/open.sh", "html_url": "https://x/f",
                               "repository": {"full_name": "o/a"}}]}
        return {"items": [{"number": 3, "html_url": "https://x/i", "repository_url": "https://api.github.com/repos/o/b"}]}
    monkeypatch.setattr(health, "_get", get)
    pauses = []
    findings = mention_findings(["Old goal"], "o", "t", sleep=pauses.append)
    assert [(f.where, f.what) for f in findings] == [
        ("o/a", "`scripts/open.sh` names closed milestone “Old goal”"),
        ("o/b", "open issue #3 names closed milestone “Old goal”")]
    assert pauses == [health.SEARCH_PAUSE]


def test_standard_only_reads(monkeypatch):
    # Every call goes through _get/_get_text, which only send GET requests.
    fake = FakeGitHub()
    _standard(monkeypatch, fake)
    assert fake.urls and all(url.startswith(health.API) for url in fake.urls)


def test_render_has_a_standard_section():
    config = {"repos": [{"name": "org/repo"}], "endpoints": []}
    text = render([], config, [health.Finding("org/repo", "no VERSIONING.md", section="standard")])
    assert "## Org health: all clear" in text
    assert "## Standard: 1 problem(s)" in text and "| org/repo | no VERSIONING.md |" in text
    assert "## Standard: all clear" in render([], config, [])
    assert "## Standard" not in render([], config)


def test_repos_json_names_default_branch_and_release_kind():
    config = json.loads(health.CONFIG.read_text(encoding="utf-8"))
    for repo in config["repos"]:
        assert repo["default_branch"] in repo["branches"], repo
        if "release" in repo:
            assert repo["release"]["kind"] in {"data", "code"} and repo["release"]["branch"] in repo["branches"]
    kinds = {repo["name"]: repo.get("release", {}).get("kind") for repo in config["repos"]}
    assert kinds["GetTechAPI/TechMachine"] == kinds["GetTechAPI/TechEngine"] == "code"
    assert kinds["GetTechAPI/TechAPI"] == kinds["GetTechAPI/game-catalog"] == "data"
