"""The label set is read correctly, compared without deleting, and applied slowly."""

from __future__ import annotations

import io

import pytest

from machine import labels
from machine.labels import Label, apply, diff, parse_labels

SET = """\
# The organisation's labels.
- name: bug
  color: d73a4a
  description: Something isn't working
- name: data
  color: "#FBCA04"
  description: "Dataset changes"
- name: final-check   # asked for by a maintainer
  color: '0e8a16'
  description: 'Maintainer: ask TechEngineBot for a final validation comment'
"""


def test_parse_reads_plain_quoted_and_commented_values():
    assert parse_labels(SET) == [
        Label("bug", "d73a4a", "Something isn't working"),
        Label("data", "fbca04", "Dataset changes"),
        Label("final-check", "0e8a16", "Maintainer: ask TechEngineBot for a final validation comment"),
    ]


def test_parse_accepts_a_list_under_labels_and_escaped_quotes():
    text = 'labels:\n  - name: q\n    color: d876e3\n    description: "Say \\"why\\""\n'
    assert parse_labels(text) == [Label("q", "d876e3", 'Say "why"')]


@pytest.mark.parametrize("text", [
    "- name: bug\n  color: red\n",                       # not a hex colour
    "- name: bug\n",                                     # no colour
    "- name: a\n  color: 000000\n- name: A\n  color: 000000\n",  # same name twice
    "name: bug\n",                                       # not a list
])
def test_parse_rejects_what_it_cannot_trust(text):
    with pytest.raises(ValueError):
        parse_labels(text)


def test_diff_creates_updates_and_never_deletes():
    wanted = parse_labels(SET)
    current = [
        Label("Bug", "d73a4a", "Something isn't working"),      # case differs: rename
        Label("data", "fbca04", "Data"),                         # description differs
        Label("wontfix", "ffffff", "This will not be worked on"),  # not in the set
    ]
    changes = diff(wanted, current)
    assert [(c.kind, c.name) for c in changes] == [
        ("update", "bug"), ("update", "data"), ("create", "final-check"), ("extra", "wontfix")]
    assert "name 'Bug' → 'bug'" in changes[0].detail


def test_diff_is_empty_when_labels_match():
    wanted = parse_labels(SET)
    current = [Label(l.name, l.color.upper(), l.description) for l in wanted]  # GitHub may return upper case
    assert diff(wanted, current) == []


def test_apply_writes_one_at_a_time_sixty_seconds_apart_and_never_deletes():
    calls, pauses = [], []
    changes = diff(parse_labels(SET), [Label("Bug", "000000", ""), Label("old", "ffffff", "")])
    count = apply("org/repo", changes, "token",
                  request=lambda method, url, token, body=None: calls.append((method, url, body)),
                  sleep=pauses.append, out=io.StringIO())
    assert count == 3
    assert [method for method, _, _ in calls] == ["PATCH", "POST", "POST"]
    assert calls[0][1].endswith("/repos/org/repo/labels/Bug") and calls[0][2]["new_name"] == "bug"
    assert pauses == [labels.WRITE_INTERVAL] * 2 and labels.WRITE_INTERVAL >= 60
    assert all(method != "DELETE" for method, _, _ in calls)


def test_apply_needs_one_named_repo(monkeypatch, tmp_path, capsys):
    path = tmp_path / "labels.yml"
    path.write_text(SET, encoding="utf-8")
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    with pytest.raises(SystemExit):
        labels.main(["--labels-file", str(path), "--apply"])
    assert "--repo" in capsys.readouterr().err


def test_apply_needs_a_token(monkeypatch, tmp_path, capsys):
    path = tmp_path / "labels.yml"
    path.write_text(SET, encoding="utf-8")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        labels.main(["--labels-file", str(path), "--repo", "org/repo", "--apply"])
    assert "GITHUB_TOKEN" in capsys.readouterr().err


def test_report_only_reads(monkeypatch, tmp_path, capsys):
    path = tmp_path / "labels.yml"
    path.write_text(SET, encoding="utf-8")
    methods = []

    def request(method, url, token, body=None, accept=None):
        methods.append(method)
        return [{"name": "bug", "color": "d73a4a", "description": "Something isn't working"}]
    monkeypatch.setattr(labels, "_request", request)
    assert labels.main(["--labels-file", str(path), "--repo", "org/repo"]) == 0
    assert set(methods) == {"GET"}
    out = capsys.readouterr().out
    assert "## org/repo: 2 difference(s)" in out and "create data" in out
