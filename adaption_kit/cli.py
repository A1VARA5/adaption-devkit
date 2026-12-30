"""cli.py - argparse command line for adaption-kit.

Subcommands: doctor, lint, suggest, verify, decontaminate, convert, estimate, run,
publish, card, cover.

The SDK-backed subcommands (estimate, run) import run.py lazily so that doctor,
lint, suggest, convert, card, and cover work even when the optional ``adaption``
SDK is not installed.
"""

from __future__ import annotations

import argparse
import os
import json
import math
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__, jobs
from .client import KitError, explain, is_sdk_error


def _split_csv(value: Optional[str]) -> Optional[List[str]]:
    if not value:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def _cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import doctor

    report = doctor()
    print(report.summary())
    # doctor never fails the process; WARN is advisory only.
    return 0


def _cmd_suggest(args: argparse.Namespace) -> int:
    from .suggest import suggest_mapping

    result = suggest_mapping(args.path)
    print(result.summary())
    if result.error:
        return 2
    return 0 if result.confident and result.mapping() else 1


def _cmd_lint(args: argparse.Namespace) -> int:
    from .preflight import FAIL, lint_dataset

    prompt, completion, context = args.prompt, args.completion, _split_csv(args.context)
    if not (prompt or completion or context) and Path(args.path).is_file():
        from .suggest import suggest_mapping

        guess = suggest_mapping(args.path)
        if guess.confident:
            prompt, completion, context = guess.prompt_col or guess.chat_col, guess.completion_col, guess.context_cols
            print(f"No columns given. Guessing prompt={prompt}, completion={completion}. If that is wrong, use "
                  "--prompt X --completion Y\n")
    report = lint_dataset(
        args.path,
        prompt=prompt,
        completion=completion,
        context=context,
        test=args.test,
    )
    print(report.summary())
    return 1 if report.status == FAIL else 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from .verify import FAIL, verify_dataset

    if args.kind == "code":
        print(
            "warning: 'verify --kind code' runs the dataset's code in a subprocess "
            "with your full user privileges. It contains crashes and hangs but is "
            "NOT a security sandbox. Only run it on data you trust.",
            file=sys.stderr,
        )

    report = verify_dataset(
        args.path,
        kind=args.kind,
        completion=args.completion,
        gold=args.gold,
        tests=args.tests,
        out=args.out,
    )
    print(report.summary())
    return 1 if report.status == FAIL else 0


def _cmd_compare(args: argparse.Namespace) -> int:
    from .compare import compare
    from .preflight import FAIL

    report = compare(args.path, completion=args.completion, prompt=args.prompt, test=args.test, out=args.out)
    for level, message in report.checks:
        print(f"[{level}] {message}")
    return 1 if report.status == FAIL else 0


def _cmd_decontaminate(args: argparse.Namespace) -> int:
    from .decontaminate import FAIL, decontaminate

    report = decontaminate(
        args.path,
        benchmarks=args.against,
        column=args.column,
        benchmark_column=args.benchmark_column,
        n=args.n,
        out=args.out,
    )
    print(report.summary())
    return 1 if report.status == FAIL else 0


def _cmd_convert(args: argparse.Namespace) -> int:
    from .convert import (
        OptionalDependencyMissing,
        UnsupportedFormat,
        convert_file,
    )

    try:
        count = convert_file(args.input, args.output)
    except FileNotFoundError as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2
    except UnsupportedFormat as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2
    except OptionalDependencyMissing as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print("converted " + str(count) + " row(s) -> " + args.output)
    return 0


def _cmd_estimate(args: argparse.Namespace) -> int:
    from .run import SdkNotInstalled, estimate

    try:
        est = estimate(
            args.dataset_id,
            prompt=args.prompt,
            completion=args.completion,
            context=_split_csv(args.context),
            chat=args.chat,
            prompt_rephrase=args.prompt_rephrase,
            reasoning_traces=args.reasoning_traces,
            max_rows=args.max_rows,
        )
    except SdkNotInstalled as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except ValueError as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2

    print("estimate (no run started):")
    print("  estimated_credits_consumed: "
          + str(getattr(est, "estimated_credits_consumed", "unknown")))
    print("  estimated_minutes        : "
          + str(getattr(est, "estimated_minutes", "unknown")))
    return 0


def _cmd_publish(args: argparse.Namespace) -> int:
    from .publish import publish

    try:
        result = publish(
            args.folder,
            hf_repo=args.hf_repo,
            kaggle_slug=args.kaggle_slug,
            private=not args.public,
        )
    except (ValueError, RuntimeError) as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2
    print(result.summary())
    return 0


def _cmd_card(args: argparse.Namespace) -> int:
    from .cards import (
        InvalidKaggleTag,
        generate_dataset_card,
        generate_kaggle_metadata,
        generate_model_card,
    )

    tags = _split_csv(args.tags)
    out = Path(args.out) if args.out else None

    if args.kind == "dataset":
        text = generate_dataset_card(
            title=args.title,
            summary=args.summary or "",
            tags=tags,
            source=args.source,
            improvement_percent=args.improvement_percent,
            row_count=args.row_count,
            license=args.license,
        )
        _write_or_print(text, out, "README.md")
        return 0

    if args.kind == "model":
        text = generate_model_card(
            title=args.title,
            summary=args.summary or "",
            base_model=args.base_model,
            tags=tags,
            dataset=args.dataset,
            improvement_percent=args.improvement_percent,
            license=args.license,
        )
        _write_or_print(text, out, "README.md")
        return 0

    # kaggle metadata
    if not args.kaggle_slug:
        print("error: --kaggle-slug is required for 'card kaggle'", file=sys.stderr)
        return 2
    try:
        meta = generate_kaggle_metadata(
            title=args.title,
            kaggle_slug=args.kaggle_slug,
            subtitle=args.summary or "",
            tags=tags,
            licenses=[args.license],
        )
    except InvalidKaggleTag as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2
    text = json.dumps(meta, indent=2, ensure_ascii=False) + "\n"
    _write_or_print(text, out, "dataset-metadata.json")
    return 0


def _cmd_cover(args: argparse.Namespace) -> int:
    from .cover import generate_cover

    html = None
    if args.html:
        html_path = Path(args.html)
        if not html_path.exists():
            print("error: html file not found: " + str(html_path), file=sys.stderr)
            return 2
        html = html_path.read_text(encoding="utf-8-sig")

    result = generate_cover(
        html,
        args.out,
        title=args.title or "Adaption dataset",
        subtitle=args.subtitle or "",
    )
    print(result.summary())
    return 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_or_print(text: str, out: Optional[Path], default_name: str) -> None:
    if out is None:
        sys.stdout.write(text)
        return
    target = out
    if out.is_dir():
        target = out / default_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print("wrote " + str(target))


def _limit(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value >= 0):
        raise argparse.ArgumentTypeError("needs a number of credits, 0 or more")
    return value


def _add_recipe_flags(p: argparse.ArgumentParser) -> None:
    # Not given means Adaption's default. There is no --no-deduplication: Adaption always removes duplicates.
    for name in ("prompt-rephrase", "reasoning-traces"):
        dest = name.replace("-", "_")
        p.add_argument("--" + name, dest=dest, action="store_true", default=None)
        p.add_argument("--no-" + name, dest=dest, action="store_false", default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="adaption-kit",
        description=(
            "Community, unofficial toolkit for Adaption Adaptive Data and "
            "AutoScientist. Not affiliated with Adaption Labs."
        ),
    )
    parser.add_argument(
        "--version", action="version", version="adaption-kit " + __version__
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # doctor
    p_doc = sub.add_parser(
        "doctor", help="offline environment healthcheck (no network, no required deps)"
    )
    p_doc.set_defaults(func=_cmd_doctor)

    # suggest
    p_sug = sub.add_parser(
        "suggest", help="suggest a column mapping for a CSV or JSONL"
    )
    p_sug.add_argument("path", help="CSV, JSONL, or JSON file")
    p_sug.set_defaults(func=_cmd_suggest)

    # lint
    p_lint = sub.add_parser("lint", help="preflight a dataset before a run")
    p_lint.add_argument("path", help="CSV, JSONL, or JSON file")
    p_lint.add_argument("--prompt", help="prompt/instruction column (anchor)")
    p_lint.add_argument("--completion", help="completion column (anchor)")
    p_lint.add_argument("--context", help="comma-separated context column(s)")
    p_lint.add_argument("--test", help="your test file: fail if its prompts are also in the training file")
    p_lint.set_defaults(func=_cmd_lint)

    # verify
    p_ver = sub.add_parser(
        "verify",
        help="prove rows are correct (math answers / code tests) before you spend",
    )
    p_ver.add_argument("path", help="CSV, JSONL, or JSON file")
    p_ver.add_argument(
        "--kind", choices=["math", "code"], required=True, help="domain to verify"
    )
    p_ver.add_argument("--completion", help="worked-solution / code column")
    p_ver.add_argument("--gold", help="(math) gold-answer column")
    p_ver.add_argument("--tests", help="(code) unit-tests column")
    p_ver.add_argument("--out", help="write only verified rows here (.csv/.jsonl)")
    p_ver.set_defaults(func=_cmd_verify)

    # decontaminate
    p_dec = sub.add_parser(
        "decontaminate",
        help="drop training rows that overlap a benchmark test set (n-gram)",
    )
    p_dec.add_argument("path", help="training CSV, JSONL, or JSON file")
    p_dec.add_argument(
        "--against", nargs="+", required=True, help="benchmark file(s) to check against"
    )
    p_dec.add_argument("--column", help="anchor column in the training data")
    p_dec.add_argument(
        "--benchmark-column", dest="benchmark_column",
        help="anchor column in the benchmark files",
    )
    p_dec.add_argument("--n", type=int, default=13, help="n-gram size (default 13)")
    p_dec.add_argument("--out", help="write cleaned rows here (.csv/.jsonl)")
    p_dec.set_defaults(func=_cmd_decontaminate)

    # compare
    p_cmp = sub.add_parser("compare", help="see what a finished run did to your answers, before you train on them")
    p_cmp.add_argument("path", help="the file from 'fetch'")
    p_cmp.add_argument("--completion", help="column with the old answers (guessed if left out)")
    p_cmp.add_argument("--prompt", help="column with the old prompts (guessed if left out)")
    p_cmp.add_argument("--test", help="your test file, to see if its questions are now in the new prompts")
    p_cmp.add_argument("--out", help="write the rows worth reading here (.csv/.jsonl)")
    p_cmp.set_defaults(func=_cmd_compare)

    # convert
    p_conv = sub.add_parser(
        "convert",
        help="convert a dataset between .csv, .jsonl, and .parquet (BOM-safe)",
    )
    p_conv.add_argument("input", help="input file (.csv, .jsonl, or .parquet)")
    p_conv.add_argument("output", help="output file (.csv, .jsonl, or .parquet)")
    p_conv.set_defaults(func=_cmd_convert)

    # estimate
    p_est = sub.add_parser("estimate", help="quote credits/time, no run started")
    p_est.add_argument("dataset_id")
    p_est.add_argument("--prompt")
    p_est.add_argument("--completion")
    p_est.add_argument("--context")
    p_est.add_argument("--chat")
    p_est.add_argument("--max-rows", type=int, default=None)
    _add_recipe_flags(p_est)
    p_est.set_defaults(func=_cmd_estimate)

    # the job commands
    def paid(p: argparse.ArgumentParser) -> None:
        p.add_argument("dataset_id", metavar="DATASET", help="dataset ID, or the number of the job that made it")
        p.add_argument("--max-credits", dest="max_credits", type=_limit, default=None,
                       help="start without asking if the price is at most this")
        p.add_argument("--again", action="store_true", help="pay for the same request a second time")

    p_up = sub.add_parser("upload", help="upload a file and get a dataset (free)")
    p_up.add_argument("file")
    p_up.add_argument("--name")
    p_up.add_argument("--raw", action="store_true", help="skip adaptation, send the rows straight to training")
    p_up.add_argument("--prompt")
    p_up.add_argument("--completion")
    p_up.add_argument("--timeout", type=float, default=1800.0)
    p_up.set_defaults(func=jobs.cmd_upload)

    p_run = sub.add_parser("run", help="adapt a dataset: price, your yes, start once")
    paid(p_run)
    p_run.add_argument("--prompt")
    p_run.add_argument("--completion")
    p_run.add_argument("--context", help="comma separated columns")
    p_run.add_argument("--chat")
    p_run.add_argument("--pilot", action="store_true", help="only 200 rows")
    p_run.add_argument("--max-rows", dest="max_rows", type=int, default=None)
    _add_recipe_flags(p_run)
    p_run.set_defaults(func=jobs.cmd_run)

    p_train = sub.add_parser("train", help="train a model with AutoScientist: price, your yes, start once")
    paid(p_train)
    p_train.add_argument("--model")
    p_train.add_argument("--iterations", type=int, help="1 to 5")
    p_train.add_argument("--method", choices=["instruction", "alignment"])
    p_train.add_argument("--target-win-rate", dest="target_win_rate", type=float, help="0.5 to 1")
    p_train.add_argument("--domain-rows", dest="domain_rows", type=int, help="extra rows on your topic")
    p_train.add_argument("--general-rows", dest="general_rows", type=int, help="extra general rows, up to 50000")
    p_train.set_defaults(func=jobs.cmd_train)

    p_jobs = sub.add_parser("jobs", help="list everything started from this folder")
    p_jobs.set_defaults(func=jobs.cmd_jobs)

    p_wait = sub.add_parser("wait", help="follow a job to its end, or pick it up again")
    p_wait.add_argument("job", nargs="?", help="job number or Adaption ID (default: the newest job)")
    p_wait.add_argument("--id", help="for an unclear training job: this is the run it belongs to")
    p_wait.add_argument("--timeout", type=float, default=4 * 3600.0, help="seconds, default 4 hours")
    p_wait.set_defaults(func=jobs.cmd_wait)

    p_fetch = sub.add_parser("fetch", help="download the finished rows or model")
    p_fetch.add_argument("job", nargs="?", help="job number or Adaption ID (default: the newest job)")
    p_fetch.add_argument("--out")
    p_fetch.add_argument("--keep-packed", action="store_true", help="do not unpack a model")
    p_fetch.set_defaults(func=jobs.cmd_fetch)

    # publish
    p_pub = sub.add_parser(
        "publish", help="push a folder to Hugging Face and/or Kaggle"
    )
    p_pub.add_argument("folder")
    p_pub.add_argument("--hf-repo", dest="hf_repo", help="owner/name on Hugging Face")
    p_pub.add_argument(
        "--kaggle-slug", dest="kaggle_slug", help="owner/dataset-name on Kaggle"
    )
    p_pub.add_argument(
        "--public",
        action="store_true",
        help="create public (default private; Kaggle still needs UI toggle)",
    )
    p_pub.set_defaults(func=_cmd_publish)

    # card
    p_card = sub.add_parser("card", help="generate a dataset/model card or Kaggle metadata")
    p_card.add_argument("kind", choices=["dataset", "model", "kaggle"])
    p_card.add_argument("--title", required=True)
    p_card.add_argument("--license", required=True, help="the licence of YOUR data, such as cc-by-4.0")
    p_card.add_argument("--summary")
    p_card.add_argument("--tags", help="comma-separated tags")
    p_card.add_argument("--source")
    p_card.add_argument("--base-model", dest="base_model")
    p_card.add_argument("--dataset", help="linked dataset id for a model card")
    p_card.add_argument("--kaggle-slug", dest="kaggle_slug")
    p_card.add_argument(
        "--improvement-percent",
        dest="improvement_percent",
        type=float,
        default=None,
    )
    p_card.add_argument("--row-count", dest="row_count", type=int, default=None)
    p_card.add_argument("--out", help="output file or directory (default stdout)")
    p_card.set_defaults(func=_cmd_card)

    # cover
    p_cov = sub.add_parser("cover", help="render an HTML cover to PNG (Playwright)")
    p_cov.add_argument("out", help="output PNG path")
    p_cov.add_argument("--html", help="HTML file to render (omit for built-in template)")
    p_cov.add_argument("--title")
    p_cov.add_argument("--subtitle")
    p_cov.set_defaults(func=_cmd_cover)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # a Windows pipe uses a code page that cannot print Chinese
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except KitError as exc:
        if str(exc):
            print("error: " + str(exc), file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        print("\nStopped here. Anything already started keeps running: adaption-kit jobs", file=sys.stderr)
        return 130
    except Exception as exc:
        if os.environ.get("ADAPTION_KIT_TRACE"):
            raise
        known = is_sdk_error(exc) or isinstance(exc, (OSError, ValueError))
        print("error: " + ("" if known else f"unexpected {type(exc).__name__}: ") + explain(exc), file=sys.stderr)
        if not known:
            print("This looks like a bug in adaption-kit. Set ADAPTION_KIT_TRACE=1 and run it again to see where.",
                  file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
