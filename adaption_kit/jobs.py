"""jobs.py - start paid work once, and never lose it.

Every upload, adaptation and training run becomes a numbered job, one small file in ``.adaption/jobs/``.
The file is written BEFORE the request leaves, so a dead connection, a closed terminal or a crash still
leaves a trace. ``wait`` picks the job up again.

A job is: sending -> started -> succeeded / failed / cancelled. Or ``refused`` (Adaption said no, nothing
started) or ``unclear`` (no answer came back, so it may or may not be running).
"""

from __future__ import annotations

import csv
import gzip
import json
import os
import shutil
import tarfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from .client import KitError, clean, credits, explain, is_sdk_error, make_client, send_once, training_quote

FOLDER = Path(".adaption")
POLL_SECONDS = 10.0
DONE = {"succeeded", "failed", "cancelled"}
STILL_GOING = 3  # exit code: nothing is lost, nothing is finished
LISTING_DELAY = timedelta(minutes=2)
OLD_STATUS = 30.0  # seconds in which a finished status may still belong to the run before this one

Job = Dict[str, Any]


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- the job files -------------------------------------------------------
def save(job: Job) -> None:
    path = FOLDER / "jobs" / f"{job['job']}.json"
    part = path.with_suffix(".tmp")
    with part.open("w", encoding="utf-8") as file:
        file.write(json.dumps(job, indent=1, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())  # so a power cut cannot leave an empty file for a job that was sent
    for pause in (0.05, 0.1, 0.2, 0.4, 0.8, None):
        try:
            os.replace(part, path)
            return
        except PermissionError:  # Windows: a virus scanner or editor has the file open for a moment
            if pause is None:
                raise
            time.sleep(pause)


@contextmanager
def _only_one() -> Iterator[None]:
    """Hold this folder for a moment, so two windows cannot both decide to start the same job."""
    FOLDER.mkdir(exist_ok=True)
    lock = FOLDER / "lock"
    end = time.monotonic() + 10
    while True:
        try:
            lock.open("x").close()
            break
        except (FileExistsError, PermissionError):  # Windows says PermissionError while a file is being removed
            if time.monotonic() > end:
                raise KitError(f"Another adaption-kit is busy in this folder. Nothing was started. If none is running, "
                               f"delete {lock}.") from None
            time.sleep(0.05)
    try:
        yield
    finally:
        for pause in (0.05, 0.1, 0.2, 0.4, 0.8, 0.8):
            try:
                lock.unlink(missing_ok=True)
                break
            except PermissionError:  # a virus scanner. If it stays, the next command says which file to delete
                time.sleep(pause)


def new(kind: str, **fields: Any) -> Job:
    folder = FOLDER / "jobs"
    folder.mkdir(parents=True, exist_ok=True)
    ignore = FOLDER / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    number = max([int(p.stem) for p in folder.glob("*.json") if p.stem.isdigit()] or [0]) + 1
    while True:
        try:  # "x" fails if another terminal took this number first
            (folder / f"{number}.json").open("x").close()
            break
        except FileExistsError:
            number += 1
    job = {"job": number, "kind": kind, "state": "sending", "sent_at": _now().isoformat(), **fields}
    save(job)
    return job


def _read(path: Path) -> Job:
    for pause in (0.05, 0.1, 0.2, 0.4, None):
        try:
            text = path.read_text(encoding="utf-8")
            if not text and pause is None and path.stem.isdigit():
                # Stopped between taking the number and writing the file, and nothing is sent before it is written.
                made = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
                return {"job": int(path.stem), "kind": "none", "state": "refused", "sent_at": made}
            job = json.loads(text)
            job["job"], job["kind"], job["state"]
            return job
        except (ValueError, KeyError, TypeError, PermissionError) as exc:
            if pause is None:
                raise KitError(f"Cannot read {path}. Fix it or move it away, then try again.") from exc
            time.sleep(pause)  # another window may be writing it right now
    raise AssertionError("not reached")


def all_jobs() -> List[Job]:
    files = (FOLDER / "jobs").glob("*.json")
    return [_read(path) for path in sorted(files, key=lambda p: int(p.stem) if p.stem.isdigit() else 0)]


def find(ref: Optional[str]) -> Job:
    """A job by number, by Adaption ID, or the newest one."""
    jobs = all_jobs()
    if ref is None:
        if not jobs:
            raise KitError("No jobs in this folder yet.", code=2)
        return jobs[-1]
    ref = ref.lower()
    for job in reversed(jobs):
        if ref in (str(job["job"]), job.get("id")):
            return job
    if ref.isdigit():
        raise KitError(f"There is no job {ref} in this folder.", code=2)
    return {}


def source_id(ref: str) -> str:
    """A dataset ID, or the number of the job that made the dataset."""
    if not ref.isdigit():
        return ref.lower()
    job = find(ref)
    if job["kind"] == "train":
        raise KitError(f"Job {ref} is a training run, not a dataset.", code=2)
    if not job.get("id"):
        raise KitError(f"Job {ref} has no dataset yet. Run: adaption-kit wait {ref}", code=2)
    if job["state"] in ("failed", "cancelled"):
        raise KitError(f"Job {ref} {job['state']}, so its dataset is not complete.", code=2)
    if job["state"] != "succeeded":
        raise KitError(f"Job {ref} is not finished as far as this folder knows. Run: adaption-kit wait {ref}", code=2)
    return job["id"]


# ---- starting ------------------------------------------------------------
def agree(price: Optional[float], limit: Optional[float], ask: Callable[[str], bool], can_ask: bool) -> None:
    """Pass only with a price under the limit, or a person's yes."""
    if limit is not None:
        if price is None:
            raise KitError("Adaption gave no price, so --max-credits cannot be checked. Not started.", code=2)
        if price > limit:
            raise KitError(f"The price is {price:g} credits, over your limit of {limit:g}. Not started.", code=2)
        return
    if not can_ask:
        raise KitError("Nobody is here to agree to the price. Add --max-credits N. Not started.", code=2)
    if not ask("Start it?"):
        raise KitError("Not started.", code=2)


def _send(client: Any, job: Job) -> Any:
    body = dict(job["request"])
    once = send_once(client)
    if job["kind"] == "train":
        return once.autoscientist.create(dataset_id=job["source"], idempotency_key=job["key"], **body)
    body["job_specification"] = {**body.get("job_specification", {}), "idempotency_key": job["key"]}
    return once.datasets.adapt(job["source"], estimate=False, **body)


def _started(job: Job, answer: Any) -> None:
    new_id = getattr(answer, "id" if job["kind"] == "train" else "dataset_id", None)
    if not new_id:
        job["state"] = "unclear"
        save(job)
        raise KitError(f"Adaption answered without an ID. Run: adaption-kit wait {job['job']}", code=STILL_GOING)
    job.update(state="started", id=new_id, run_id=getattr(answer, "run_id", None))
    try:
        save(job)
    except OSError as exc:
        raise KitError(f"The job IS running, but its file could not be saved. Write this ID down: {new_id}") from exc


def _deliver(client: Any, job: Job, first: bool = True) -> None:
    """Send the launch and write down what happened, whatever happens."""
    try:
        answer = _send(client, job)
    except BaseException as exc:
        status = getattr(exc, "status_code", None)
        # 408 and 409 can mean the first copy is being worked on. 5xx says nothing about whether it started.
        # And a no to the second try says nothing about the first one.
        refused = first and status is not None and 400 <= status < 500 and status not in (408, 409)
        job["state"] = "refused" if refused else "unclear"
        try:
            save(job)
        except OSError:
            pass  # the file still says "sending", which is treated the same as unclear
        if refused or not isinstance(exc, Exception):
            raise
        raise KitError(explain(exc) if first else f"Still unclear: {explain(exc)}", code=STILL_GOING) from exc
    _started(job, answer)


def launch(client: Any, kind: str, source: str, request: Dict[str, Any], price: Optional[float],
           again: bool = False) -> Job:
    """Start paid work once. The caller has already agreed the price."""
    with _only_one():
        _check_twin(kind, source, request, again)  # again, because another window may have started it meanwhile
        job = new(kind, source=source, request=request, price=price, key=str(uuid.uuid4()), again=again)
    try:
        _deliver(client, job)
    except KitError as exc:
        exc.job = job["job"]  # type: ignore[attr-defined]  # another window may have made a newer one by now
        raise
    return job


def twin(kind: str, source: str, request: Dict[str, Any]) -> Optional[Job]:
    """An earlier job with the same request that started, or may have."""
    for job in reversed(all_jobs()):
        if (job["kind"], job.get("source"), job.get("request")) == (kind, source, request) \
                and job["state"] in ("sending", "unclear", "started", "succeeded"):
            if kind == "train" and job["state"] in ("started", "succeeded") and any(
                    j["kind"] == "adapt" and j["job"] > job["job"] and j.get("id") == source and j["state"] == "succeeded"
                    and j.get("source")  # not one that was only added by ID
                    for j in all_jobs()):
                return None  # the dataset has new rows since then, so this is not the same training
            return job
    return None


def recover(client: Any, job: Job, say: Callable[[str], None]) -> None:
    """Find out what became of a launch that never answered."""
    if job["kind"] == "upload":
        raise KitError(f"The upload in job {job['job']} never finished. Uploading is free, so upload the file again.")
    if job["kind"] == "adapt":
        later = [j["job"] for j in all_jobs() if j["job"] > job["job"] and j["kind"] == "adapt"
                 and j.get("source") == job["source"] and j["state"] != "refused"]
        if later:
            raise KitError(f"Job {later[-1]} was sent after this one, on the same dataset. Asking about job {job['job']} "
                           "now could start it again on top of that, so nothing was sent. Look at the dataset on "
                           "Adaption's website.")
        # If the first launch never arrived, this one starts it. So the price must still be what was agreed.
        price = credits(getattr(client.datasets.adapt(job["source"], estimate=True, **job["request"]),
                                "estimated_credits_consumed", None))
        agreed = job.get("price")
        if (price is None) != (agreed is None) or price is not None and price > agreed:
            then, now = ("unknown" if p is None else f"{p:g} credits" for p in (agreed, price))
            raise KitError(f"The price was {then} when you agreed and it is {now} now, so nothing was sent. Look "
                           "at the dataset on Adaption's website to see if it ran.", code=STILL_GOING)
        # Same key, same request: Adaption returns the first run instead of starting another.
        say("No answer came back last time. Asking again with the same key: Adaption documents that this returns the first run.")
        _deliver(client, job, first=False)
        return
    # A training key only works while the run is going. After that the same request starts, and bills, a new
    # run. So look the run up. Never send it again.
    say("No answer came back last time. Looking for the run on Adaption.")
    sent = datetime.fromisoformat(job["sent_at"])
    # Not the ones added by ID: somebody may have found this very run on the website.
    known = {j.get("id") for j in all_jobs() if j.get("source")}
    # This computer's clock may be wrong, so only runs from another day are ruled out by time.
    others = [run for run in client.autoscientist.list(dataset_id=job["source"])
              if run.id not in known and run.created_at > sent - timedelta(days=1)]
    fits = [run for run in others if abs(run.created_at - sent) < timedelta(minutes=5) and _same_settings(run, job)]
    if len(fits) == 1:
        _started(job, fits[0])
        say(f"Found it: {fits[0].id}")
        return
    if others:
        raise KitError(
            "Not sure which run is this job. On this dataset, not in your list: "
            + ", ".join(f"{r.id} ({r.status}, {r.created_at:%d %b %H:%M} UTC)" for r in others)
            + f". If one is yours: adaption-kit wait {job['job']} --id ID. If none is, start again with --again.",
            code=STILL_GOING)
    if _now() - sent < LISTING_DELAY:
        say("It is not in the list yet. Wait two minutes and run this again. Do not start it again before that.")
        raise KitError("", code=STILL_GOING)
    job["state"] = "refused"
    save(job)
    raise KitError("Adaption has no such run, so it never started. You can start it again.")


def _same_settings(run: Any, job: Job) -> bool:
    asked = job["request"]
    return (("model" not in asked or (run.model or "").lower() == asked["model"].lower())
            and all(asked.get(name) in (None, getattr(run, name, None)) for name in ("max_iterations", "target_win_rate")))


def link(client: Any, job: Job, run_id: str) -> None:
    """The person says which run an unclear training job is."""
    if job["kind"] != "train" or job["state"] not in ("sending", "unclear"):
        raise KitError(f"--id is only for a training job that is unclear. Job {job['job']} is not.", code=2)
    other = next((j for j in all_jobs() if j.get("id") == run_id.lower() and j.get("source")), None)
    if other:
        raise KitError(f"That run already is job {other['job']}.", code=2)
    run = client.autoscientist.get(run_id)
    if run.dataset_id != job["source"]:
        raise KitError("That run was trained on another dataset.", code=2)
    _started(job, run)


# ---- following -----------------------------------------------------------
def adopt(client: Any, ref: str) -> Job:
    """Follow something started elsewhere, by its Adaption ID."""
    ref = ref.lower()
    try:
        uuid.UUID(ref)
    except ValueError:
        raise KitError(f"'{ref}' is not a job number or an Adaption ID.", code=2) from None
    try:
        client.autoscientist.get(ref)
        kind = "train"
    except Exception as exc:
        if getattr(exc, "status_code", None) not in (400, 404):
            raise
        client.datasets.get_status(ref)
        kind = "adapt"
    job = new(kind, source=None, request={}, price=None)
    job.update(state="started", id=ref)
    save(job)
    return job


def _look(client: Any, job: Job) -> Any:
    return client.autoscientist.get(job["id"]) if job["kind"] == "train" else client.datasets.get_status(job["id"])


def _passing(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None)
    return is_sdk_error(exc) and (status in (408, 429) or (status or 0) >= 500
                                  or type(exc).__name__ in ("APIConnectionError", "APITimeoutError"))


def _shares_id(job: Job) -> bool:
    """Whether the run kept the ID of the dataset it started from. Then a status does not say which run it is about."""
    return job["kind"] == "adapt" and job.get("source") == job.get("id")


def wait(client: Any, job: Job, timeout: float, say: Callable[[str], None]) -> Any:
    """Follow a job to its end. Raises KitError for every end that is not success."""
    end = time.monotonic() + timeout
    shown, idle, troubled = None, 0, False
    # On a dataset that was used before, a finished status right after the launch can be the run before.
    again = _shares_id(job)
    while True:
        try:
            now = _look(client, job)
            troubled = False
        except Exception as exc:
            if not _passing(exc):
                raise
            if not troubled:
                say("Adaption is not answering right now. Still trying.")
            troubled, now = True, None
        if now is not None and now.status not in DONE:
            again = False
        old = again and _now() - datetime.fromisoformat(job["sent_at"]) < timedelta(seconds=OLD_STATUS)
        if now is not None and not (old and now.status in DONE):
            error = getattr(now, "error_data", None)
            why = getattr(error, "message", None) or getattr(now, "error", None)
            if job["kind"] == "train":
                line = f"{now.status}, {now.iterations_completed:g} of {now.max_iterations:g} iterations done"
            else:
                percent = getattr(now.progress, "percent", None)
                line = now.status + (f", {percent}%" if percent is not None else "")
            ready = job["kind"] == "upload" and now.status == "awaiting_input"
            if line != shown and not ready:
                say(f"job {job['job']}: {line}")
                shown = line
            if ready or now.status in DONE:
                job["state"] = "succeeded" if ready else now.status
                save(job)
                if job["state"] != "succeeded":
                    raise KitError(f"Job {job['job']} {now.status}: {clean(why or 'Adaption gave no reason')}")
                return now
            idle = idle + 1 if now.status == "awaiting_input" else 0
            if idle >= 3:
                raise KitError(f"Job {job['job']}: this dataset is waiting for you to start an adaptation on it.")
        if time.monotonic() >= end:
            say(f"Job {job['job']} is still going, and stays going without this window. "
                f"Come back with: adaption-kit wait {job['job']}")
            raise KitError("", code=STILL_GOING)
        time.sleep(min(POLL_SECONDS, max(0.0, end - time.monotonic())))


def quality(client: Any, job: Job, timeout: float = 600) -> Any:
    """Adaption's own before and after scores. The status says whether there are any."""
    end = time.monotonic() + timeout
    while True:
        try:
            found = client.datasets.get_evaluation(job["id"])
        except Exception as exc:
            if not _passing(exc):
                raise
            found = None
        if (found and found.status in ("succeeded", "failed", "skipped")) or time.monotonic() >= end:
            return found
        time.sleep(POLL_SECONDS)


def newer(job: Job) -> Optional[Job]:
    """A later run on the same dataset ID that replaced its rows, or may have."""
    if job["kind"] == "train" or not job.get("id"):
        return None
    later = [j for j in all_jobs() if j["job"] > job["job"] and j["kind"] == "adapt" and j.get("source")
             and (j["state"] in ("sending", "unclear") and j["source"] == job["id"]
                  or j["state"] != "refused" and j.get("id") == job["id"])]
    return later[-1] if later else None


def _refuse_replaced(job: Job) -> None:
    later = newer(job)
    if later and later["state"] in ("sending", "unclear"):
        raise KitError(f"Job {later['job']} may have replaced the rows of job {job['job']}. Find out first: "
                       f"adaption-kit wait {later['job']}", code=STILL_GOING)
    if later and later["state"] in ("failed", "cancelled"):
        raise KitError(f"Job {later['job']} {later['state']} on the same dataset after job {job['job']}, so what Adaption "
                       f"has now is not the finished result of job {job['job']}. Look at it on Adaption's website.")
    if later:
        raise KitError(f"Job {later['job']} ran on the same dataset after job {job['job']}, so Adaption no longer has "
                       f"the rows of job {job['job']}. Use job {later['job']}.")


# ---- files ---------------------------------------------------------------
def fetch(client: Any, job: Job, out: Optional[str]) -> Path:
    """Download the finished result. Checks the live status first: a failed dataset still downloads,
    but holds only the rows that were finished."""
    _refuse_replaced(job)
    if _shares_id(job) and job["state"] != "succeeded":  # the rows there now may be from the run before
        raise KitError(f"Job {job['job']} is not finished as far as this folder knows. Run: adaption-kit wait {job['job']}")
    now = _look(client, job)
    if now.status != "succeeded":
        raise KitError(f"Job {job['job']} is {now.status}, not finished. Run: adaption-kit wait {job['job']}")
    train = job["kind"] == "train"
    if train and not now.download_available:
        raise KitError("Adaption has no model file for this run.")
    target = Path(out or (f"model-{job['job']}.tar" if train else f"adapted-{job['job']}.jsonl"))
    if target.exists():
        raise KitError(f"{target} already exists. Choose another name with --out.")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    if train:
        stream = client.autoscientist.with_streaming_response.download(job["id"])
    else:
        kind = {".csv": "csv", ".json": "json", ".jsonl": "jsonl"}.get(target.suffix.lower())
        if kind is None:
            raise KitError("Name the output .jsonl, .csv or .json.", code=2)
        stream = client.datasets.with_streaming_response.download(job["id"], file_format=kind)
    import httpx  # comes with the adaption SDK

    try:
        with stream as answer:
            answer.stream_to_file(part)
    except (httpx.HTTPError, OSError) as exc:
        part.unlink(missing_ok=True)
        raise KitError(f"The download stopped halfway ({clean(exc) or type(exc).__name__}). Nothing was saved. "
                       f"Try again: adaption-kit fetch {job['job']}") from exc
    try:
        _check_model(part) if train else _check_rows(part, kind)
    except (KitError, ValueError, csv.Error) as exc:
        part.unlink()
        raise KitError(f"The download is broken ({clean(exc)}), so it was not saved. Try again.") from exc
    os.replace(part, target)
    return target


def _check_rows(path: Path, kind: str) -> int:
    """How many rows the file holds. Raises if it is empty, cut off or not data."""
    csv.field_size_limit(2**31 - 1)
    with path.open(encoding="utf-8-sig", newline="") as file:
        if file.read(200).lstrip().lower().startswith(("<!doctype", "<html")):
            raise ValueError("a web page, not rows")
        file.seek(0)
        if kind == "json":
            data = json.load(file)
            rows = len(data) if isinstance(data, list) else 0
        elif kind == "jsonl":
            rows = sum(isinstance(json.loads(line), dict) for line in file if line.strip())
        else:
            reader = csv.reader(file, strict=True)
            width, rows = len(next(reader, [])), 0
            for row in reader:
                if row and len(row) != width:
                    raise ValueError(f"line {reader.line_num} is cut off")
                rows += bool(row)
    if not rows:
        raise ValueError("no rows in it")
    return rows


def _check_model(path: Path) -> None:
    with path.open("rb") as file:
        start = file.read(512)
    if not (start.startswith((b"\x28\xb5\x2f\xfd", b"\x1f\x8b")) or start[257:262] == b"ustar"):
        raise ValueError("not a model archive")


class _Tail:
    """Reads a stream and remembers its last kilobyte. A whole tar ends in at least that many zeros."""

    def __init__(self, stream: Any) -> None:
        self.stream, self.last = stream, b""

    def read(self, size: int = -1) -> bytes:
        data = self.stream.read(size)
        self.last = (self.last + data)[-1024:]
        return data


def unpack(archive: Path, folder: Path) -> List[str]:
    """Unpack a downloaded model. Goes by the first bytes, because the archive's name and its
    content type have both been seen to say gzip when it is zstd."""
    if folder.exists():
        raise KitError(f"{folder} already exists. Move it away first.")
    with archive.open("rb") as raw:
        magic = raw.read(4)
        raw.seek(0)
        stream: Any = raw
        if magic[:2] == b"\x1f\x8b":
            stream = gzip.open(raw)
        elif magic == b"\x28\xb5\x2f\xfd":
            try:
                from compression import zstd  # Python 3.14
                stream = zstd.open(raw)
            except ImportError:
                try:
                    import zstandard
                except ImportError:
                    raise KitError("This model is packed with zstd. Run: pip install zstandard", code=2) from None
                stream = zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True)
        # A full path matters: with a relative one, a Windows name like "C:x" would leave the folder.
        part = folder.resolve().with_name(folder.name + f".{uuid.uuid4().hex[:8]}.part")
        tail = _Tail(stream)
        try:
            with tarfile.open(fileobj=tail, mode="r|") as tar:  # type: ignore[call-overload]
                tar.extractall(part, filter="data")  # refuses paths that climb out of the folder
            while tail.read(1 << 20):  # to the end, so the packer's own checksum is checked
                pass
            if len(tail.last) < 1024 or tail.last.strip(b"\0"):
                raise ValueError("it is cut off")
            files = sorted(str(p.relative_to(part)) for p in part.rglob("*") if p.is_file())
            if not files:
                raise ValueError("there are no files in it")
            os.replace(part, folder)
        except OSError as exc:
            shutil.rmtree(part, ignore_errors=True)
            if isinstance(exc, gzip.BadGzipFile):
                raise KitError(f"Could not unpack {archive}: {clean(exc)}") from exc
            raise KitError(f"Could not unpack {archive}: {clean(exc)}. The download itself is kept.", code=2) from exc
        except Exception as exc:  # each packer has its own error types, and all mean the same here
            shutil.rmtree(part, ignore_errors=True)
            raise KitError(f"Could not unpack {archive}: {clean(exc) or type(exc).__name__}") from exc
    return files


# ---- the commands --------------------------------------------------------
def _say(text: str) -> None:
    print(text, flush=True)


def _ask(question: str) -> bool:
    try:
        return input(question + " [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _check_twin(kind: str, source: str, request: Dict[str, Any], again: bool) -> None:
    old = None if again else twin(kind, source, request)
    if old:
        raise KitError(f"You already sent exactly this as job {old['job']} ({old['state']}). Follow it with: "
                       f"adaption-kit wait {old['job']}. To pay for it a second time, add --again.", code=2)


def _launch_and_report(client: Any, kind: str, source: str, request: Dict[str, Any], price: Optional[float],
                       limit: Optional[float], again: bool) -> int:
    import sys

    agree(price, limit, _ask, sys.stdin.isatty())
    try:
        job = launch(client, kind, source, request, price, again)
    except KitError as exc:
        if exc.code != STILL_GOING:
            raise
        number = exc.job  # type: ignore[attr-defined]
        _say(f"No clear answer from Adaption ({exc}), so this may or may not be running. Do NOT start it again.\n"
             f"Find out with: adaption-kit wait {number}")
        return STILL_GOING
    _say(f"Started job {job['job']} ({job['id']}). You can close this window.\n"
         f"Follow it with: adaption-kit wait {job['job']}")
    return 0


def cmd_upload(args: Any) -> int:
    path = Path(args.file)
    if not path.is_file():
        raise KitError(f"No such file: {path}", code=2)
    if args.raw and not (args.prompt and args.completion):
        raise KitError("--raw sends rows straight to training, so it needs --prompt and --completion.", code=2)
    extra: Dict[str, Any] = {}
    if args.raw:
        extra = {"processing_mode": "raw", "column_mapping": {"prompt": args.prompt, "completion": args.completion}}
    client = make_client()
    job = new("upload", source=path.name, request={})
    try:
        answer = client.datasets.upload_file(path, name=args.name, **extra)
    except BaseException:
        job["state"] = "unclear"
        save(job)
        raise
    job.update(state="started", id=answer.dataset_id)
    save(job)
    _say(f"Uploaded as job {job['job']} ({job['id']}).")
    wait(client, job, args.timeout, _say)
    _say(f"Ready. Next: adaption-kit {'train' if args.raw else 'run'} {job['job']} ...")
    return 0


def cmd_run(args: Any) -> int:
    from .run import adapt_request, estimate

    source = source_id(args.dataset_id)
    if args.pilot and args.max_rows is not None:
        raise KitError("Use --pilot (200 rows) or --max-rows N, not both.", code=2)
    rows = 200 if args.pilot else args.max_rows
    asked = dict(prompt=args.prompt, completion=args.completion, chat=args.chat, max_rows=rows,
                 context=[c.strip() for c in args.context.split(",") if c.strip()] if args.context else None,
                 prompt_rephrase=args.prompt_rephrase, reasoning_traces=args.reasoning_traces)
    try:
        request = adapt_request(**asked)
    except ValueError as exc:
        raise KitError(str(exc), code=2) from exc
    _check_twin("adapt", source, request, args.again)
    client = make_client()
    quote = estimate(source, client=client, **asked)
    price = credits(quote.estimated_credits_consumed)
    minutes = credits(quote.estimated_minutes)
    _say(f"Price: {'unknown' if price is None else f'{price:g} credits'}, "
         + (f"about {minutes:g} minutes, " if minutes is not None else "")
         + (f"up to {rows} rows." if rows else "ALL rows. Use --pilot to try 200 first."))
    held = [j["job"] for j in all_jobs() if j["kind"] == "adapt" and j.get("id") == source and j["state"] == "succeeded"]
    if held:
        _say(f"This replaces the rows of job {held[-1]}. If you still need them, first run: adaption-kit fetch {held[-1]}")
    return _launch_and_report(client, "adapt", source, request, price, args.max_credits, args.again)


def cmd_train(args: Any) -> int:
    source = source_id(args.dataset_id)
    if args.dataset_id.isdigit():
        _refuse_replaced(find(args.dataset_id))
    request = {k: v for k, v in {
        "model": args.model, "max_iterations": args.iterations, "training_method": args.method,
        "target_win_rate": args.target_win_rate, "augmentation_domain_rows": args.domain_rows,
        "augmentation_general_rows": args.general_rows}.items() if v is not None}
    _check_twin("train", source, request, args.again)
    client = make_client()
    quote = training_quote(client, {"dataset_id": source, **request})
    price, balance = credits(quote.get("estimated_credits")), credits(quote.get("available_credits"))
    _say(f"Price: {'unknown' if price is None else f'{price:g} credits'}"
         + (f". You have {balance:g}." if balance is not None else "."))
    if price == 0:
        _say("Adaption says 0 credits. That is not proof it is free: check your balance afterwards.")
    if quote.get("usable_rows") is not None:
        _say(f"Rows it can train on: {quote['usable_rows']} of {quote.get('total_rows')}")
    if quote.get("can_afford") is False:
        raise KitError("Your balance does not cover this run. Not started.", code=2)
    return _launch_and_report(client, "train", source, request, price, args.max_credits, args.again)


def cmd_jobs(args: Any) -> int:
    jobs = all_jobs()
    if not jobs:
        _say("No jobs in this folder yet.")
    for j in jobs:
        price = f"{j['price']:g} cr" if j.get("price") is not None else "-"
        _say(f"{j['job']:>3}  {j['kind']:<7} {j['state']:<10} {price:>8}  {j['sent_at'][:16].replace('T', ' ')}  "
             f"{j.get('id') or 'no ID yet'}")
    return 0


def cmd_wait(args: Any) -> int:
    job = find(args.job)
    client = make_client()
    if not job:
        job = adopt(client, args.job)
    if args.id:
        link(client, job, args.id)
    _refuse_replaced(job)
    if job["state"] == "refused":
        raise KitError(f"Job {job['job']} never started.")
    if job["state"] in ("sending", "unclear"):
        try:
            recover(client, job, _say)
        except KitError as exc:
            if exc.code == STILL_GOING and not str(exc):
                _say(f"Still unclear. Try again in a few minutes: adaption-kit wait {job['job']}")
            raise
    done = wait(client, job, args.timeout, _say)
    if job["kind"] == "train":
        if done.best_win_rate is not None:
            _say(f"Win rate {done.best_win_rate:.0%}: its answers were preferred over the untrained model's that often. "
                 "It is not accuracy, and cannot be compared between different base models.\n"
                 "Test both models on your own unseen examples before you trust it.")
        _say(f"Get the model: adaption-kit fetch {job['job']}")
    elif job["kind"] == "adapt":
        try:
            score = quality(client, job)
        except Exception as exc:
            if not is_sdk_error(exc):
                raise
            _say(f"Your rows are ready, but the quality score is not available: {explain(exc)}\n"
                 f"Get the rows: adaption-kit fetch {job['job']}")
            return 0
        if score is None or score.quality is None:
            why = {"failed": "Scoring failed on Adaption's side", "skipped": "Adaption skipped scoring"}
            _say(why.get(getattr(score, "status", ""), "The quality score is not ready yet") + ". Your rows are ready.")
        else:
            score = score.quality
            _say(f"Quality score {score.score_before} -> {score.score_after} ({score.improvement_percent}%). "
                 "This is Adaption grading its own rewrite. Read 20 rows yourself.")
            before = [j["job"] for j in all_jobs() if j["job"] < job["job"] and j["kind"] == "adapt"
                      and j.get("id") == job["id"] and j["state"] == "succeeded"]
            if before:
                _say(f"The score does not say which run it is about, and job {before[-1]} ran on the same dataset. "
                     f"If it is the same as the score of job {before[-1]}, look again later.")
        _say(f"Get the rows: adaption-kit fetch {job['job']}")
    return 0


def cmd_fetch(args: Any) -> int:
    job = find(args.job)
    client = make_client()
    if not job:
        job = adopt(client, args.job)
    if not job.get("id"):
        raise KitError(f"Job {job['job']} has no ID yet. Run: adaption-kit wait {job['job']}")
    folder = None
    if job["kind"] == "train" and not args.keep_packed:
        name = Path(args.out or f"model-{job['job']}.tar")
        folder = name.with_suffix("") if name.suffix else name.with_name(name.name + "-files")
        if folder.exists():
            raise KitError(f"{folder} already exists. Move it away, or choose another name with --out.")
    path = Path(f"model-{job['job']}.tar")
    if folder and not args.out and path.exists() and job["state"] == "succeeded":
        _say(f"{path} is already here, so it is only unpacked.")
        _say(f"Unpacked {len(unpack(path, folder))} files into {folder}")
        return 0
    path = fetch(client, job, args.out)
    size = f"{path.stat().st_size:,} bytes"
    if job["kind"] != "train":
        size = f"{_check_rows(path, path.suffix.lower()[1:]):,} rows, {size}"
    _say(f"Saved {path} ({size})")
    if folder:
        try:
            files = unpack(path, folder)
        except KitError as exc:
            if exc.code == 2:  # only a missing package. The file itself is fine
                raise
            path.unlink()
            raise KitError(f"{exc}. The file was broken, so it is gone again. Try once more: "
                           f"adaption-kit fetch {job['job']}") from exc
        _say(f"Unpacked {len(files)} files into {folder}")
    return 0
