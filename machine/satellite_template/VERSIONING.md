# Versioning

What {{repo}} promises to the people and programs that use its data.

## Releases

A release is a tag `data-YYYY.MM.DD` on the `main` commit it describes, with a
GitHub release whose notes list, one line per change with its pull request:

- **Additions**: new records.
- **Removals**: every slug that stops existing.
- **Corrections**: changed values.
- **Statistics**: records and verified records, with the change.

Releases are made by hand by the maintainer. Nothing is released on a schedule.

## What stays

- **The `v1` shape.** The files and URLs this repository publishes keep their
  names and structure for as long as the version is `v1`.
- **Slugs.** A record's slug names one thing. It is never reused for a
  different thing. A slug that is removed or renamed is listed under
  Removals in the release that removes it.
- **Fields.** A field can be added at any time, so read records in a way that
  ignores fields you do not know. A field is removed, renamed or changes
  meaning only in a new major version (`v2`), announced in a release first.
- **Unknown values are `null`.** A missing value never becomes a guess.

## What can change at any time

- The values of fields, when a source shows they were wrong (listed under
  Corrections).
- Which records are `verified`.
- The validator, the site and the workflows; they are not part of the data.
