# TechMachine

Repository tooling for the GetTechAPI organisation: a read-only health check of every repository against the organisation standard, release-note drafts and label sync for the data repositories, and a scaffolder for new satellite data repositories.

![release](https://img.shields.io/github/release-date/GetTechAPI/TechMachine?label=last%20release)
[![test](https://github.com/GetTechAPI/TechMachine/actions/workflows/test.yml/badge.svg)](https://github.com/GetTechAPI/TechMachine/actions/workflows/test.yml)

## Quick start

Python 3.11 or later, standard library only:

```bash
git clone https://github.com/GetTechAPI/TechMachine.git && cd TechMachine
python -m machine.new_satellite --repo demo-catalog --category demo \
    --title "Demo catalog" --plural demos --out /tmp/demo-catalog   # writes a satellite, no network
GITHUB_TOKEN=$(gh auth token) python -m machine.health               # the report for every repository
```

The health check reads GitHub's API; a `GITHUB_TOKEN` (here, from the GitHub
CLI) lifts the anonymous rate limit and turns on the closed-milestone search.
Every command here only reads, except `machine.labels --apply` and the
scaffolder writing into the folder it is given.

## What is in it

| Command | What it does |
| --- | --- |
| `python -m machine.health` | Reports, for every repository in [`machine/repos.json`](machine/repos.json), failing or cancelled workflow runs, workflows that use a personal token, broken public endpoints, and where the repository departs from the organisation standard. |
| `python -m machine.labels` | Prints how each repository's labels differ from the organisation's `labels.yml`. With `--apply --repo OWNER/NAME` it makes the changes, one every 60 seconds, and never deletes a label. |
| `python -m machine.release_notes <clone> <old> <new>` | Drafts a data release's notes (Additions, Removals, Corrections, Statistics) from the data difference between two commits of a local clone. |
| `python -m machine.new_satellite ...` | Writes a new satellite data repository from [`machine/satellite_template/`](machine/satellite_template). |

The organisation's repositories:

| Repository | What it is |
| --- | --- |
| [TechAPI](https://github.com/GetTechAPI/TechAPI) | The dataset and the site |
| [TechEngine](https://github.com/GetTechAPI/TechEngine) | The engine that processes the data; TechAPI pins it as a submodule |
| [game-catalog](https://github.com/GetTechAPI/game-catalog) | Satellite data repository: games |
| [cpu-engineering-samples](https://github.com/GetTechAPI/cpu-engineering-samples) | Satellite data repository: CPU engineering samples |
| [.github](https://github.com/GetTechAPI/.github) | The organisation profile and shared community files |
| [GetTechAPI.github.io](https://github.com/GetTechAPI/GetTechAPI.github.io) | The organisation homepage |
| TechMachine | This repository |

## Stability and versioning

TechMachine follows semantic versioning with tags `vX.Y.Z` on `main`. The
public surface is the four commands above (their options and what they
print or write) and the files the satellite template generates; `repos.json`
is configuration, not interface. Details: [VERSIONING.md](VERSIONING.md).

## Found a mistake?

[Report a bug](https://github.com/GetTechAPI/TechMachine/issues/new?template=bug_report.yml)
or [suggest a feature](https://github.com/GetTechAPI/TechMachine/issues/new?template=feature_request.yml).

## Licence

MIT ([LICENSE](LICENSE)).

## Contributing

Read the [organisation's contributing guide](https://github.com/GetTechAPI/.github/blob/main/CONTRIBUTING.md).
Here, pull requests target `develop`, and a change to the template or to a
workflow keeps `python -m pytest -q` green: the tests generate a satellite and
run its own tests, check that every action is pinned by commit SHA, and fail
on any workflow that runs on a schedule or opens a pull request.

```bash
python -m pytest -q
```

### Health check

`machine/health.py` runs when a person starts it: the `health` workflow's
*Run workflow* button, or locally. It reads [`machine/repos.json`](machine/repos.json)
and reports four kinds of problem.

1. **The latest completed run of each active workflow, per tracked branch.**
   Anything other than `success`, `skipped` or `neutral` is reported,
   `cancelled` and `timed_out` included. That is deliberate: a job killed at
   GitHub's six-hour limit reports itself as *cancelled*, and several
   automations here failed that way for days without anyone noticing. Each
   workflow is queried separately rather than scanning "the last N runs",
   because weekly jobs scroll out of any fixed window behind the daily ones,
   and the weekly jobs are the ones that go quiet. Disabled workflows are
   skipped, and so is GitHub's own *Dependabot Updates* workflow in a
   repository that no longer has a `.github/dependabot.yml` (or `.yaml`).
2. **Secrets.** It reads each active workflow file on each tracked branch and
   reports any that uses a secret other than `GITHUB_TOKEN` or the
   repository's `allowed_secrets`. Automation here acts as
   `github-actions[bot]`, never as a person. The one allowed secret is
   `TECHENGINEBOT_TOKEN`, which the label-triggered final check uses to post
   its comment. Disabling a workflow in the Actions settings clears its
   finding.
3. **Endpoints.** It fetches each public URL listed under `endpoints` and
   reports one that is unreachable, is not JSON, or lacks its `expect` field.
   These are the files the TechAPI homepage depends on.
4. **Standard.** One line per departure from the organisation standard:
   - the default branch differs from `default_branch` in `repos.json`;
   - a label is missing or differs from `labels.yml` in the `.github`
     repository's `main` (if that file is not there yet, this is said once and
     the label check is skipped);
   - a required file is missing: README, LICENSE, CODEOWNERS and
     VERSIONING.md, looked for where GitHub looks for them, unless the entry
     lists its own `required_files`;
   - no description, a Pages site without a homepage URL, or fewer than five
     topics;
   - an open issue or pull request in a closed milestone, and a file or open
     issue that names a closed milestone (GitHub's search, which needs a
     token and covers default branches only);
   - for an entry with `release`, no release yet, a tag not named
     `data-YYYY.MM.DD` (data) or `vX.Y.Z` (code), or a latest release that is
     not the head of the release branch, which means a release is due.

   `--skip-standard` leaves this section out.

A repository that cannot be read is reported too, rather than passed over.

It only reads. The report goes to stdout and the run's step summary; it
writes nothing to GitHub, mentions nobody, and runs on no schedule. The run
itself always ends green: the report is the output.

Adding a repository or endpoint is one entry in `machine/repos.json`: a
`name`, its `default_branch`, the `branches` to watch, `release` with its
`kind` (`data` or `code`) and `branch` where it makes releases and, where the
final check runs, `"allowed_secrets": ["TECHENGINEBOT_TOKEN"]`. A repository
with no workflows (the `.github` profile repository) is listed with its
branch only.

### Labels

```bash
python -m machine.labels                                     # every repository, read-only
python -m machine.labels --repo GetTechAPI/game-catalog      # one repository, read-only
GITHUB_TOKEN=$(gh auth token) python -m machine.labels --repo GetTechAPI/game-catalog --apply
```

`--apply` creates missing labels and corrects the name case, colour and
description of differing ones, one write at a time and at least 60 seconds
apart. A label that is not in `labels.yml` is listed and left alone. It needs
`--repo`, so it changes one repository per run. No workflow runs it.
`--labels-file` reads a local copy of the label set instead of the one on
`.github`.

### Release notes

```bash
python -m machine.release_notes ../TechAPI data-2026.12.11 origin/main > notes.md
```

A collection is a folder directly under `data/` (folders starting with `_`,
such as `data/_verify`, are not); a record is a `.json` file in it, and its
slug is the file name. Additions and Removals list slugs per collection; a
group of more than 30 additions is given as a count, while removals are
always listed in full (folded away when long), because every removed slug is
a promise. A record that moves to another folder of the same collection is
neither. Statistics are records and `"verified": true` records per
collection, with the change. Corrections is left for the maintainer, and
each line still needs its pull request number. It reads the clone with
`git ls-tree` and one streamed `git cat-file` pass, checks nothing out, and
writes nothing: TechAPI's 227,283 records take a few seconds.

### Final check

Adding the `final-check` label to a pull request asks
[TechEngineBot](https://github.com/TechEngineBot) for a last look. The check
job runs the tests (including a generated satellite repository), validates
`repos.json`, and checks syntax and that every action is GitHub-owned and
pinned by full commit SHA, both in this repository's workflows and in the
ones the template generates (`tests/test_pinned_actions.py`). TechEngineBot
then leaves **one** comment with the verdict; adding the label again edits it.

The check job runs the PR's code with no secrets and a read-only token. Only
the comment job sees `TECHENGINEBOT_TOKEN`, and it posts nothing unless that is
a fine-grained token belonging to TechEngineBot. This is the only thing a
workflow does with the bot account: it speaks when a person asks, once per
PR. Same design as TechAPI's final check.

### Satellite repositories

Categories that do not belong in TechAPI live in their own repository
([game-catalog](https://github.com/GetTechAPI/game-catalog),
[cpu-engineering-samples](https://github.com/GetTechAPI/cpu-engineering-samples)).
The split criterion is identity, not size: software and websites are tech
data and stay in TechAPI.

`machine/new_satellite.py` writes a new one from
[`machine/satellite_template/`](machine/satellite_template):

```bash
python -m machine.new_satellite --repo game-catalog --category game \
    --title "Game catalog" --plural games --date-field release_date \
    --range rating:0:5 --range metacritic:0:100 --out ../game-catalog
```

#### What it generates

```
.github/CODEOWNERS                    # * @Seungpyo1007
.github/pull_request_template.md
.github/workflows/validate-data.yml   # validator + tests on PRs and pushes to develop/main
.github/workflows/deploy-pages.yml    # builds and publishes the site from main
.github/workflows/final-check.yml     # the label-triggered check and TechEngineBot's comment
.editorconfig                         # UTF-8, LF, final newline; the satellites' indent sizes
.gitattributes                        # every text file stored with LF
.gitignore
DATA_LICENSE.md                       # CC BY-SA 4.0 for the records
LICENSE                               # MIT for the code
README.md                             # in the organisation standard's order
VERSIONING.md                         # releases, slugs, fields: what stays stable
app/__init__.py
app/validate.py                       # required fields, slug, dates, ranges, duplicates
pyproject.toml
site/.nojekyll
site/build.py                         # summary.json (count, version, release, generated_at) + history.json
site/index.html                       # with a schema.org Dataset block
site/llms.txt
site/robots.txt
tests/test_validate.py
data/<category>/                      # empty; records go in <bucket>/<slug>.json
```

The workflows follow the organisation's rules: GitHub-owned actions pinned
by full commit SHA, least-privilege `permissions:`, no schedules, nothing
that opens pull requests or issues, and no secret except
`TECHENGINEBOT_TOKEN` in the final check's comment job. There are no issue
templates; those are shared from the `.github` repository.

The tests generate a repository, compare its tree with the list above, and
run *its* test suite, validator and site build, so a template change that
breaks or reshapes generated repositories fails here.

#### Creating a satellite

The scaffolder only writes files. Everything else changes the organisation,
so it is left to a person; the same list is printed after generating.

1. Generate the files with the command above.
2. Create the repository: `gh repo create GetTechAPI/<repo> --public`.
3. Push the scaffold to `develop`, then `develop` to `main`.
4. Turn Pages on with the workflow as its source:
   `gh api -X POST repos/GetTechAPI/<repo>/pages -f build_type=workflow`.
5. Add `main` to the Pages environment's deployment branches:
   `gh api -X POST repos/GetTechAPI/<repo>/environments/github-pages/deployment-branch-policies -f name=main`.
   Without it every deploy fails and leaves no log.
6. Add the repository to `machine/repos.json` here, with its
   `default_branch`, `"release": {"kind": "data", "branch": "main"}` and
   `"allowed_secrets": ["TECHENGINEBOT_TOKEN"]`, and its `summary.json` URL
   to `endpoints`.
7. Add it to `SATELLITES` in TechAPI's `site/src/scripts/techapi.js` so the
   homepage counts it.
8. For the final check, set the `TECHENGINEBOT_TOKEN` secret to a
   fine-grained token of TechEngineBot with *Pull requests: read and write*
   on that repository only.
9. Bring the labels in line: `python -m machine.labels --repo GetTechAPI/<repo>`,
   then again with `--apply`. This creates `final-check` too.
10. Set a description, the homepage URL and at least five topics.
11. Make the first release by hand: tag `data-YYYY.MM.DD` on `main` and draft
    its notes with `python -m machine.release_notes`.

### Branching

`develop` is the default branch; `main` is the released state. Pull requests
target `develop`.

Pull requests are opened by hand. The maintainer's are opened from the
TechEngineBot account with `gh pr create`, after the maintainer has pushed
the branch; no workflow opens, approves or merges a pull request, here or in
a generated satellite (`tests/test_no_automation.py`).
