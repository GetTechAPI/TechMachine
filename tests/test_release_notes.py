"""Release notes drafted from a small data repository with two releases."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from machine import release_notes
from machine.release_notes import LIST_LIMIT, draft, record_key


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                   cwd=repo, check=True, capture_output=True)


def _record(repo: Path, path: str, verified: bool = False) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"slug": target.stem, "verified": verified}), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """old: 3 cpus, 1 gpu. new: one cpu removed, one moved, one verified; 2 gpus added."""
    repo = tmp_path / "data-repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _record(repo, "data/cpu/amd/2020/desktop/ryzen-5-3600.json", verified=True)
    _record(repo, "data/cpu/amd/2020/desktop/ryzen-7-3700x.json")
    _record(repo, "data/cpu/intel/2019/mobile/core-i5-8250u.json")
    _record(repo, "data/gpu/nv/rtx-3080.json")
    _record(repo, "data/_verify/state.json")          # working state, not a collection
    (repo / "data" / "README.md").write_text("notes", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "data: first release")
    _git(repo, "tag", "data-2026.12.01")

    (repo / "data/cpu/intel/2019/mobile/core-i5-8250u.json").unlink()
    moved = repo / "data/cpu/amd/2020/desktop/ryzen-7-3700x.json"
    moved.unlink()
    _record(repo, "data/cpu/amd/2019/desktop/ryzen-7-3700x.json", verified=True)  # moved and verified
    _record(repo, "data/gpu/nv/rtx-4090.json", verified=True)
    _record(repo, "data/gpu/am/rx-7900-xtx.json")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "data: second release")
    _git(repo, "tag", "data-2026.12.16")
    return repo


def test_additions_removals_and_statistics(repo: Path):
    text = draft(repo, "data-2026.12.01", "data-2026.12.16")
    sections = [line for line in text.splitlines() if line.startswith("### ")]
    assert sections == ["### Additions", "### Removals", "### Corrections", "### Statistics"]
    assert "- `gpu`: `rtx-4090`, `rx-7900-xtx`" in text
    assert "- `cpu`: `core-i5-8250u`" in text
    # A record that moved folders keeps its slug: neither added nor removed.
    assert "ryzen-7-3700x`" not in text.split("### Corrections")[0]
    assert "| `cpu` | 2 | -1 | 2 | +1 |" in text
    assert "| `gpu` | 3 | +2 | 1 | +1 |" in text
    assert "| **Total** | **5** | **+1** | **3** | **+2** |" in text
    assert "_verify" not in text and "README" not in text


def test_empty_sections_are_left_out_but_corrections_stays(repo: Path):
    text = draft(repo, "data-2026.12.16", "data-2026.12.16")
    assert "### Additions" not in text and "### Removals" not in text
    assert "### Corrections" in text and "| **Total** | **5** | **0** | **3** | **0** |" in text


def test_a_long_group_is_a_count_and_removals_stay_listed(repo: Path):
    for index in range(LIST_LIMIT + 1):
        _record(repo, f"data/soc/x/soc-{index:02d}.json")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "data: many socs")
    added = draft(repo, "data-2026.12.16", "HEAD")
    assert f"- `soc`: {LIST_LIMIT + 1} records" in added and "`soc-00`" not in added

    for path in (repo / "data" / "soc").rglob("*.json"):
        path.unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "data: drop the socs")
    removed = draft(repo, "HEAD~1", "HEAD")
    removals = removed.split("### Removals")[1].split("### Corrections")[0]
    assert f"- `soc`: {LIST_LIMIT + 1} records" in removals
    assert all(f"`soc-{index:02d}`" in removals for index in range(LIST_LIMIT + 1))


def test_record_key():
    assert record_key("data/cpu/amd/2020/desktop/x.json") == ("cpu", "x")
    assert record_key("data/_verify/state/cache.json") is None
    assert record_key("data/README.md") is None
    assert record_key("data/x.json") is None
    assert record_key("site/data/cpu/x.json") is None


def test_command_reports_a_bad_ref(repo: Path, capsys):
    assert release_notes.main([str(repo), "data-1999.01.01", "HEAD"]) == 2
    assert "git failed" in capsys.readouterr().err


def test_command_writes_nothing(repo: Path):
    before = subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=repo,
                            capture_output=True, text=True).stdout
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout
    assert release_notes.main([str(repo), "data-2026.12.01", "data-2026.12.16"]) == 0
    assert subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=repo,
                          capture_output=True, text=True).stdout == before
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout == head
