"""A generated satellite must pass its own checks, not just render."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from machine.new_satellite import PLACEHOLDER, main, render

ARGS = ["--repo", "demo-catalog", "--category", "demo", "--title", "Demo catalog",
        "--plural", "demos", "--date-field", "release_date", "--range", "rating:0:5"]


@pytest.fixture
def generated(tmp_path: Path) -> Path:
    out = tmp_path / "demo-catalog"
    assert main([*ARGS, "--out", str(out)]) == 0
    return out


# Everything a new satellite starts with. A template change shows up here, so
# adding, renaming or dropping a generated file is a deliberate edit.
EXPECTED_FILES = [
    ".github/CODEOWNERS",
    ".github/pull_request_template.md",
    ".github/workflows/deploy-pages.yml",
    ".github/workflows/final-check.yml",
    ".github/workflows/validate-data.yml",
    ".editorconfig",
    ".gitattributes",
    ".gitignore",
    "DATA_LICENSE.md",
    "LICENSE",
    "README.md",
    "VERSIONING.md",
    "app/__init__.py",
    "app/validate.py",
    "pyproject.toml",
    "site/.nojekyll",
    "site/build.py",
    "site/index.html",
    "site/llms.txt",
    "site/robots.txt",
    "tests/test_validate.py",
]


def test_generated_tree_is_the_expected_file_list(generated: Path):
    files = sorted(p.relative_to(generated).as_posix() for p in generated.rglob("*") if p.is_file())
    assert files == sorted(EXPECTED_FILES)
    assert (generated / "data" / "demo").is_dir()


def test_generated_metadata_is_filled_in(generated: Path):
    assert "* @Seungpyo1007" in (generated / ".github" / "CODEOWNERS").read_text(encoding="utf-8")
    template = (generated / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
    assert "data(demo):" in template and "{{" not in template
    assert "root = true" in (generated / ".editorconfig").read_text(encoding="utf-8")
    assert "* text=auto eol=lf" in (generated / ".gitattributes").read_text(encoding="utf-8")
    assert ".pytest_cache/" in (generated / ".gitignore").read_text(encoding="utf-8")


def test_no_placeholder_survives(generated: Path):
    for path in generated.rglob("*"):
        if path.is_file() and path.suffix in {".py", ".md", ".toml", ".yml", ".html", ".txt"}:
            # Actions expressions (${{ ... }}) are legitimate; template ones are not.
            assert not PLACEHOLDER.search(path.read_text(encoding="utf-8")), path


def test_generated_repo_passes_its_own_tests(generated: Path, tmp_path: Path):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "--basetemp", str(tmp_path / "inner")],
        cwd=generated, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_generated_validator_enforces_configured_range(generated: Path):
    record = {"slug": "x", "name": "X", "verified": False,
              "source_urls": ["https://example.org"], "rating": 9, "release_date": "2020"}
    folder = generated / "data" / "demo" / "x_"
    folder.mkdir(parents=True)
    (folder / "x.json").write_text(json.dumps(record), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "app.validate"], cwd=generated,
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert "rating" in result.stdout and "release_date" in result.stdout


def test_refuses_to_overwrite(generated: Path):
    with pytest.raises(SystemExit):
        main([*ARGS, "--out", str(generated)])


def test_unknown_placeholder_is_an_error():
    with pytest.raises(KeyError):
        render("{{nope}}", {})


# TechEngineBot's token is allowed in one place: the label-triggered final check.
BOT_SECRET = {"final-check.yml": {"TECHENGINEBOT_TOKEN"}}


def test_generated_workflows_use_the_bot_token_only_in_final_check(generated: Path):
    from machine.health import foreign_secrets
    workflows = sorted((generated / ".github" / "workflows").glob("*.yml"))
    assert workflows
    for path in workflows:
        text = path.read_text(encoding="utf-8")
        assert foreign_secrets(text, BOT_SECRET.get(path.name, set())) == [], path
    final_check = (generated / ".github" / "workflows" / "final-check.yml").read_text(encoding="utf-8")
    assert foreign_secrets(final_check) == ["TECHENGINEBOT_TOKEN"]


def test_generated_final_check_is_named_after_the_repo(generated: Path):
    text = (generated / ".github" / "workflows" / "final-check.yml").read_text(encoding="utf-8")
    assert text.count("<!-- demo-catalog-final-check -->") == 2
    assert "data/demo " in text


def test_checklist_registers_the_repo_with_the_bot_secret():
    from machine.new_satellite import checklist
    text = checklist({"repo": "demo-catalog", "plural": "demos"})
    assert '"allowed_secrets": ["TECHENGINEBOT_TOKEN"]' in text
    assert "final-check" in text


# --- the organisation standard ------------------------------------------------

README_ORDER = ["## Quick start", "## What is in it", "## Downloads", "## Stability and versioning",
                "## Found a mistake?", "## Projects using the data", "## Licence", "## Contributing"]


def test_readme_follows_the_standard_order(generated: Path):
    text = (generated / "README.md").read_text(encoding="utf-8")
    positions = [text.index(heading) for heading in README_ORDER]
    assert positions == sorted(positions)
    head = text.split("## Quick start")[0]
    assert "summary.json&query=%24.count" in head and "release-date" in head  # count and last release
    assert "curl -s https://gettechapi.github.io/demo-catalog/summary.json" in text
    assert "issues/new?template=data_correction.yml" in text
    assert "Data from GetTechAPI / demo-catalog" in text
    # The maintainer notes moved down, not out.
    assert text.index("### Self-check") > text.index("## Contributing")
    assert "### Branching" in text


def test_versioning_states_the_data_promises(generated: Path):
    text = (generated / "VERSIONING.md").read_text(encoding="utf-8")
    for promise in ("data-YYYY.MM.DD", "never reused", "Removals", "`v2`", "`null`"):
        assert promise in text


def test_site_has_robots_llms_and_a_dataset_block(generated: Path):
    site = generated / "site"
    assert "User-agent: *" in (site / "robots.txt").read_text(encoding="utf-8")
    llms = (site / "llms.txt").read_text(encoding="utf-8")
    assert llms.startswith("# Demo catalog\n") and "summary.json" in llms and "cache" in llms
    page = (site / "index.html").read_text(encoding="utf-8")
    block = page.split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
    dataset = json.loads(block)
    assert dataset["@type"] == "Dataset" and dataset["name"] == "Demo catalog"


def test_dataset_block_survives_quotes_in_the_description(tmp_path: Path):
    out = tmp_path / "quoted"
    assert main([*ARGS, "--description", 'Games "as released"', "--out", str(out)]) == 0
    page = (out / "site" / "index.html").read_text(encoding="utf-8")
    block = page.split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
    assert json.loads(block)["description"] == 'Games "as released"'


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                   cwd=cwd, check=True, capture_output=True)


def test_summary_carries_version_release_and_time(generated: Path):
    folder = generated / "data" / "demo" / "ex"
    folder.mkdir(parents=True)
    (folder / "example.json").write_text(json.dumps({"slug": "example"}), encoding="utf-8")
    _git(generated, "init", "-q", "-b", "main")
    _git(generated, "add", "-A")
    _git(generated, "commit", "-q", "-m", "data: first record")
    _git(generated, "tag", "data-2026.12.16")
    result = subprocess.run([sys.executable, "site/build.py"], cwd=generated, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    summary = json.loads((generated / "site" / "summary.json").read_text(encoding="utf-8"))
    assert summary["count"] == 1 and summary["version"] == "v1"
    assert summary["release"] == "data-2026.12.16" and summary["generated_at"].endswith("Z")


def test_summary_release_is_null_before_the_first_release(generated: Path):
    _git(generated, "init", "-q", "-b", "main")
    _git(generated, "add", "-A")
    _git(generated, "commit", "-q", "-m", "chore: scaffold")
    subprocess.run([sys.executable, "site/build.py"], cwd=generated, check=True, capture_output=True)
    summary = json.loads((generated / "site" / "summary.json").read_text(encoding="utf-8"))
    assert summary["release"] is None and summary["count"] == 0
