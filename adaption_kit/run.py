"""run.py - thin, friendly helpers over the ``adaption`` SDK.

Covers the adapt -> evaluate loop: estimate, pilot, run_full, and a
wait_for_result that polls BOTH the run status AND the evaluation, returning the
headline improvement_percent.

Configuration is env-based only. Nothing here hardcodes a host or a key.
    ADAPTION_API_KEY   - bearer key
    ADAPTION_BASE_URL  - REST base (optional; SDK default used if unset)

The ``adaption`` SDK is an OPTIONAL dependency. Importing this module never
imports it; each entry point imports lazily and raises a friendly error if it
is missing (install with ``pip install adaption-kit[sdk]``).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence

from .client import SdkNotInstalled, make_client as _client, send_once  # noqa: F401

DEFAULT_PILOT_ROWS = 200


def _build_column_mapping(
    prompt: Optional[str] = None,
    completion: Optional[str] = None,
    context: Optional[Sequence[str]] = None,
    chat: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble a valid column_mapping. Enforces the anchor + exclusivity rules
    locally so we fail before reserving credits."""
    mapping: Dict[str, Any] = {}
    if chat:
        if prompt or completion or context:
            raise ValueError(
                "'chat' is mutually exclusive with prompt/completion/context"
            )
        mapping["chat"] = chat
        return mapping
    if not prompt:
        raise ValueError(
            "Adaption needs a prompt column (or a chat column). An answer column alone is refused by the "
            "API; only the web app can write prompts for bare answers."
        )
    mapping["prompt"] = prompt
    if completion:
        mapping["completion"] = completion
    if context:
        mapping["context"] = list(context)
    return mapping


def _build_recipe_spec(
    deduplication: Optional[bool] = None,
    prompt_rephrase: Optional[bool] = None,
    reasoning_traces: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    recipes: Dict[str, bool] = {}
    if deduplication is not None:
        recipes["deduplication"] = deduplication
    if prompt_rephrase is not None:
        recipes["prompt_rephrase"] = prompt_rephrase
    if reasoning_traces is not None:
        recipes["reasoning_traces"] = reasoning_traces
    if not recipes:
        return None
    return {"recipes": recipes}


@dataclass
class RunResult:
    """Outcome of a wait_for_result poll."""

    dataset_id: str
    run_id: Optional[str]
    run_status: str
    evaluation_status: str
    improvement_percent: Optional[float] = None
    score_before: Optional[float] = None
    score_after: Optional[float] = None
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------


def adapt_request(
    prompt: Optional[str] = None,
    completion: Optional[str] = None,
    context: Optional[Sequence[str]] = None,
    chat: Optional[str] = None,
    brand_controls: Optional[Dict[str, Any]] = None,
    deduplication: Optional[bool] = None,
    prompt_rephrase: Optional[bool] = None,
    reasoning_traces: Optional[bool] = None,
    max_rows: Optional[int] = None,
) -> Dict[str, Any]:
    """The settings of an adaptation, the same for its price and its launch."""
    request: Dict[str, Any] = {"column_mapping": _build_column_mapping(prompt, completion, context, chat)}
    if brand_controls:
        request["brand_controls"] = brand_controls
    recipe_spec = _build_recipe_spec(deduplication, prompt_rephrase, reasoning_traces)
    if recipe_spec:
        request["recipe_specification"] = recipe_spec
    if max_rows is not None:
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
            raise ValueError("max_rows must be a positive integer")
        request["job_specification"] = {"max_rows": max_rows}
    return request


def estimate(dataset_id: str, client: Any = None, **settings: Any) -> Any:
    """Quote credits and time without starting a run. Takes the settings of adapt_request."""
    request = adapt_request(**settings)
    return (client or _client()).datasets.adapt(dataset_id, estimate=True, **request)


def pilot(dataset_id: str, max_rows: int = DEFAULT_PILOT_ROWS, **settings: Any) -> Any:
    """Start a capped real run (default 200 rows). See run_full."""
    return run_full(dataset_id, max_rows=max_rows, **settings)


def run_full(dataset_id: str, idempotency_key: Optional[str] = None, client: Any = None, **settings: Any) -> Any:
    """Start a real adaptation run, sent once. Takes the settings of adapt_request.

    The SDK's hidden retries are off and a key always goes along. If no answer comes back, call again with
    the same ``idempotency_key`` to get the first run instead of a second one, so pass and keep your own.
    The ``adaption-kit run`` command does all of that for you.
    """
    request = adapt_request(**settings)
    request["job_specification"] = {**request.get("job_specification", {}),
                                    "idempotency_key": idempotency_key or str(uuid.uuid4())}
    return send_once(client or _client()).datasets.adapt(dataset_id, estimate=False, **request)


def _improvement_from_eval(ev: Any) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {
        "improvement_percent": None,
        "score_before": None,
        "score_after": None,
    }
    quality = getattr(ev, "quality", None)
    if quality is not None:
        out["improvement_percent"] = getattr(quality, "improvement_percent", None)
        out["score_before"] = getattr(quality, "score_before", None)
        out["score_after"] = getattr(quality, "score_after", None)
    return out


def wait_for_result(
    dataset_id: str,
    timeout: float = 1800.0,
    poll_interval: float = 5.0,
    client: Any = None,
) -> RunResult:
    """Poll run status AND evaluation, returning improvement_percent.

    The run can be ``succeeded`` before evaluation finishes, so evaluation is
    polled separately. Stops when both the run is terminal and the evaluation is
    terminal (or on timeout).
    """
    cli = client or _client()
    deadline = time.monotonic() + timeout

    run_status = "unknown"
    eval_status = "unknown"
    run_error: Optional[str] = None
    run_id: Optional[str] = None

    run_terminal = {"succeeded", "failed", "cancelled", "canceled"}
    eval_terminal = {"succeeded", "failed", "skipped"}

    while True:
        status_obj = cli.datasets.get_status(dataset_id)
        run_status = str(getattr(status_obj, "status", "unknown"))
        run_id = getattr(status_obj, "run_id", run_id)
        err = getattr(status_obj, "error_data", None) or getattr(status_obj, "error", None)
        if err is not None:
            run_error = getattr(err, "message", str(err))

        ev = cli.datasets.get_evaluation(dataset_id)
        eval_status = str(getattr(ev, "status", "unknown"))

        if run_status in {"failed", "cancelled", "canceled"}:
            return RunResult(dataset_id, run_id, run_status, eval_status,
                             error=run_error or f"adaptation {run_status}")
        if eval_status == "failed":
            run_error = run_error or "dataset evaluation failed"

        run_done = run_status in run_terminal
        eval_done = eval_status in eval_terminal
        if run_done and eval_done:
            metrics = _improvement_from_eval(ev)
            return RunResult(
                dataset_id=dataset_id,
                run_id=run_id,
                run_status=run_status,
                evaluation_status=eval_status,
                error=run_error,
                **metrics,
            )

        if time.monotonic() >= deadline:
            metrics = _improvement_from_eval(ev)
            return RunResult(
                dataset_id=dataset_id,
                run_id=run_id,
                run_status=run_status,
                evaluation_status=eval_status,
                error=run_error or "timed out waiting for run/evaluation",
                **metrics,
            )

        time.sleep(poll_interval)


def download(
    dataset_id: str,
    out_path: str,
    file_format: Optional[str] = None,
    client: Any = None,
) -> str:
    """Download the processed dataset to ``out_path`` and return that path.

    Since ``adaption`` 0.9.0 ``datasets.download`` streams the file itself rather
    than returning a presigned URL. ``file_format="parquet"`` yields a gzipped tar
    of Parquet shards, so name ``out_path`` accordingly (``.tar.gz``).
    """
    cli = client or _client()
    kwargs = {"file_format": file_format} if file_format else {}
    with cli.datasets.with_streaming_response.download(dataset_id, **kwargs) as resp:
        resp.stream_to_file(out_path)
    return out_path
