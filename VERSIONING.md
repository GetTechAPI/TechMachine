# Versioning

TechMachine follows [semantic versioning](https://semver.org/). A release is a
tag `vX.Y.Z` on the `main` commit it describes, with a GitHub release whose
notes list each change with its pull request. Releases are made by hand.

## The public surface

These are what a version number promises:

1. **The four commands** and their options:
   `python -m machine.health`, `python -m machine.labels`,
   `python -m machine.release_notes` and `python -m machine.new_satellite`.
   That includes what each prints (the report's sections and the release
   notes' headings) and what each writes: `machine.labels --apply` changes
   labels and nothing else, `machine.new_satellite` writes files into the
   folder it is given and nothing else, and the other two write nothing.
2. **The satellite template**: the list of files a new satellite starts with,
   the placeholders the scaffolder fills, and the shape of the generated
   `summary.json` (`count`, `version`, `release`, `generated_at`).

## What each part of the number means

- **Major** (`X`): a command or option is removed or renamed, a command
  starts writing something it did not write before, a report section or
  release-note heading is removed or renamed, or a generated file is removed,
  renamed or changes its shape.
- **Minor** (`Y`): something is added: a command, an option, a check in the
  health report, a generated file, a field in `summary.json`.
- **Patch** (`Z`): a fix that keeps the surface as it was.

A new health finding can turn a clean report into one with problems. That is
a minor change: the report describes the organisation, and the organisation
standard is what it checks.

## Not part of the surface

`machine/repos.json` (which repositories are checked) is configuration, the
Python functions inside `machine/` may change in any release, and so may
this repository's own workflows and tests.
