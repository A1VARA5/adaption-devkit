# Changelog

All notable changes to adaption-devkit are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

adaption-devkit is a community, unofficial project. It is not affiliated with or
endorsed by Adaption Labs.

## [Unreleased]

### Changed

- `run.download` now takes an `out_path` and streams the file to disk, returning
  the path. `adaption` 0.9.0 changed `datasets.download` from a presigned URL to
  the file itself, and the old helper returned that response object as if it
  were a string. `file_format="parquet"` is a gzipped tar of shards.
- The `sdk` extra now pins `adaption>=0.9.0`.
- Prose no longer assumes the reader is in the AutoScientist Challenge (the
  hackathon ended in August 2026); the kit is for anyone using Adaptive Data.

## [0.2.0] - 2026-07-17

### Added

- `verify` command (`adaption-kit verify`) to prove rows are correct before you
  adapt them: math answers are checked for equivalence against a gold column
  (normalized string, then numeric, then symbolic via sympy if installed), and
  code solutions are executed against their unit tests in a sandboxed subprocess
  and kept only if every test passes. With `--out` it writes only the verified
  rows. Symbolic math needs the optional `verify` extra (sympy); without it, math
  falls back to string and numeric checks and says so. Code verification is pure
  standard library.
- `decontaminate` command (`adaption-kit decontaminate`) to remove any training
  row that overlaps a benchmark test set by an n-gram (default 13), so the
  improvement number is not inflated by benchmark overlap. With `--out` it writes
  the cleaned rows.
- Optional `verify` extra (`pip install -e ".[verify]"`) that adds sympy for the
  symbolic math equivalence check.
- `doctor` command (`adaption-kit doctor`) for an offline environment healthcheck
  of Python, the SDK, your env vars, and the host.
- `suggest` command (`adaption-kit suggest`) that reads your file and recommends
  the column mapping to use.

### Fixed

- `decontaminate`: a benchmark prompt shorter than the n-gram size that appeared
  verbatim *inside* a longer training row was silently not flagged. Short
  benchmark texts are now indexed at their own length and matched against
  same-size windows, so embedded contamination is caught.
- `verify --kind math`: whole-number answers now require exact equality. The old
  relative tolerance accepted off-by-one errors once the answer magnitude reached
  ~1e6.
- `verify --kind code`: the pass/fail tally is read from a unique sentinel and the
  last match, so a candidate that prints a `PASSED n` line can no longer spoof its
  own result. Empty test entries no longer count as passes.
- `decontaminate`: an n-gram size below 1 now fails loudly instead of flagging and
  deleting every row.

### Security

- `verify --kind code` executes dataset code in a subprocess, which is NOT a
  security sandbox — it runs with your full user privileges. The misleading "never
  your machine" wording was corrected, and the CLI now prints a warning before it
  runs. Only verify code from datasets you trust.

### Tests

- Test coverage for the SDK-backed helpers (`run.py`), the CLI router (`cli.py`),
  and the publish helper (`publish.py`), using the `client=` injection hooks so no
  network or real SDK is required.
- Regression tests for each of the correctness fixes above.

## [0.1.0] - 2026-06-07

### Added

- Preflight dataset linter (`adaption-kit lint`) that catches the always on
  deduplication collapse, encoding issues, and empty anchors before you spend
  credits.
- Estimate first run helpers (`adaption-kit estimate` and `adaption-kit run`),
  with a pilot mode and the option to wait and print `improvement_percent`.
- Publish helper (`adaption-kit publish`) that packages a release for Hugging
  Face and Kaggle, a workaround for the platform publish endpoint returning 501.
- Card generators (`adaption-kit card`) for dataset cards, model cards, and
  Kaggle metadata.
- Cover generator (`adaption-kit cover`) to render a release cover image.
- Five guides: quickstart, gotchas, column mapping, recipes and controls, and the
  release checklist.
- A cookbook of runnable notebooks covering the full lifecycle.
- Templates for dataset schemas, dataset and model cards, a cover, and Kaggle
  metadata.

[Unreleased]: https://github.com/A1VARA5/adaption-devkit/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/A1VARA5/adaption-devkit/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/A1VARA5/adaption-devkit/releases/tag/v0.1.0
