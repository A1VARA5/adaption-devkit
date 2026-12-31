# Changelog

All notable changes to adaption-devkit are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

adaption-devkit is a community, unofficial project. It is not affiliated with or
endorsed by Adaption Labs.

## [Unreleased]

I did the first real paid run with this tool: 20 rows, 1 credit. The run worked, and `compare` said PASS to rows that were bad. These are the things it missed.

### Added

- `compare` fails when the AI's own notes about its drafts are in an answer.
- `compare` warns when an answer became several versions to choose from, grew to more than ten times the length, lost a name such as LedgerLoop, has a blank like `[Name]` to fill in, or claims something like "trusted by 10,000+" that is nowhere else in the row.

## [0.3.0] - 2026-12-31

The short version: it shows you the price and asks before it spends, it doesn't start the same paid job twice, it remembers your jobs, and `compare` shows what the rewrite did to your answers. I tested the paid commands against a pretend server, not with a real paid run yet.

### Removed

- The three walkthroughs, the notebooks, the diagrams, the FAQ and the repo map. They were long, and parts of them were wrong: they told you to send answers without prompts, and Adaption's API refuses that. `examples/` has small files you can run now, and the guides are shorter.

### Added

- `lint` warns when a mark or a word gives a label away, and when a group such as a language or a source has almost only one answer.
- `guides/what-i-learned.md` has the results of training a model on data I broke on purpose.
- `compare` shows what a finished run did to your answers: lost labels, broken JSON, missing numbers, links that came from nowhere.
- `guides/what-i-learned.md`, and `AGENTS.md` for people who let a coding agent use this.
- `upload`, `train`, `jobs`, `wait` and `fetch`. Every job is written to `.adaption/jobs` before the request leaves, so it can be found again after a crash, a dropped line or a closed window.
- `lint --test FILE` finds test questions that are copies or near copies of training rows.
- `lint` finds filler answers, the same prompt with different answers, one answer repeated everywhere, and garbled text. With no column names it guesses them. It reads Parquet.
- `train` shows the price and the number of usable rows first.
- `wait JOB --id ID` tells the tool which run an unclear training job is.

### Changed

- `run` shows the price and asks. In scripts, pass `--max-credits N`. `--wait` and `--idempotency-key` are gone: use `adaption-kit wait`.
- Paid requests are sent once. The SDK's own two resends are switched off for them.
- `card` needs `--license`. It used to write Apache-2.0 on everybody's data.
- `run.download` takes an `out_path` and writes the file to disk.
- The `sdk` extra is `adaption>=0.14.0,<0.22`.

### Fixed

- `train` refuses the rows of a job that failed, is still running or was replaced by a later one.
- `wait` could take the failure or the rows of an earlier run for the new one, when both use the same dataset ID.
- `verify` called right answers wrong over a missing percent sign, and took the first answer on a line for the last.
- `convert` wrote pictures as text nobody can open. It now stops and says so.
- A wrong `--out` name is refused before the work, not after.
- `publish` without `--public` no longer adds files to a Kaggle dataset that is already public.
- `publish` could put private data into a Hugging Face repo that was already public, and called a refused Kaggle upload a success.
- `verify` accepted code whose tests never ran, and maths that was close but wrong. Rows it can't check are now counted on their own and not as wrong.
- A CSV with unquoted commas passed `lint` with its answers in the wrong column.
- `verify --kind math` without a gold column compared answers with themselves and called them all correct. It fails now.
- `verify`, `decontaminate` and `convert` could overwrite the input file. They refuse.
- `verify --kind code`: code could print its own pass mark and could read your API key.
- A mistyped column name in `lint` was ignored. It fails now.
- Answers without prompts passed `lint`, and the API refuses them. They fail now.
- `suggest` picked the mostly empty `input` column in instruction, input, output files.
- `decontaminate` could not read any alphabet except English, and a shared instruction deleted every row. It fails now if a big part of the file would go.
- A missing benchmark file gave a clean result. It fails now.
- Files that are not UTF-8, broken JSON and unknown types gave a traceback. They give one line.
- `--no-deduplication` is gone, because Adaption refuses it.
- `publish` stops when the folder holds a file such as `.env`.
- Cards called Adaption's score a held out test. It isn't one.
- Guides: the 503 host advice, answers without prompts, and the safety filter were out of date.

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

[Unreleased]: https://github.com/A1VARA5/adaption-devkit/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/A1VARA5/adaption-devkit/releases/tag/v0.3.0
