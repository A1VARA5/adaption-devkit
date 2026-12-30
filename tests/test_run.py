"""Tests for adaption_kit.run - the thin SDK helpers.

Every entry point takes a ``client=`` parameter for dependency injection, so
these tests inject a fake SDK client and never import the real ``adaption`` SDK
and never touch the network. The fakes record the kwargs they are called with so
we can assert the exact wire shape (column_mapping, estimate flag,
job_specification), and return plain stub objects for status/evaluation.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from adaption_kit.run import (
    RunResult,
    _build_column_mapping,
    _build_recipe_spec,
    estimate,
    run_full,
    wait_for_result,
)


# --------------------------------------------------------------- fake SDK client
class FakeRunDatasets:
    """Records the last ``run`` call and returns a stub carrying a run_id."""

    def __init__(self, run_return=None):
        self.run_calls = []
        self._run_return = run_return or SimpleNamespace(run_id="run_123")

    def adapt(self, dataset_id, **kwargs):
        self.run_calls.append((dataset_id, kwargs))
        return self._run_return


class FakeClient:
    def __init__(self, datasets):
        self.datasets = datasets


# ------------------------------------------------------- _build_column_mapping
def test_build_column_mapping_needs_an_anchor():
    """No prompt, completion, or chat -> ValueError before any credits."""
    with pytest.raises(ValueError):
        _build_column_mapping()


def test_build_column_mapping_needs_a_prompt_because_the_api_does():
    assert _build_column_mapping(prompt="instruction") == {"prompt": "instruction"}
    with pytest.raises(ValueError, match="prompt"):
        _build_column_mapping(completion="answer")


def test_build_column_mapping_context_is_listified():
    """A context sequence is stored as a list alongside the anchor."""
    mapping = _build_column_mapping(prompt="p", context=("a", "b"))
    assert mapping == {"prompt": "p", "context": ["a", "b"]}
    assert isinstance(mapping["context"], list)


def test_build_column_mapping_chat_is_mutually_exclusive():
    """chat with any of prompt/completion/context is a ValueError."""
    assert _build_column_mapping(chat="messages") == {"chat": "messages"}
    with pytest.raises(ValueError):
        _build_column_mapping(prompt="p", chat="messages")
    with pytest.raises(ValueError):
        _build_column_mapping(completion="c", chat="messages")
    with pytest.raises(ValueError):
        _build_column_mapping(context=["ctx"], chat="messages")


# --------------------------------------------------------- _build_recipe_spec
def test_build_recipe_spec_all_none_returns_none():
    assert _build_recipe_spec() is None
    assert _build_recipe_spec(None, None, None) is None


def test_build_recipe_spec_wraps_set_flags():
    """Only the flags that are not None appear, wrapped under 'recipes'."""
    assert _build_recipe_spec(deduplication=True) == {"recipes": {"deduplication": True}}
    assert _build_recipe_spec(
        deduplication=True, prompt_rephrase=False, reasoning_traces=True
    ) == {
        "recipes": {
            "deduplication": True,
            "prompt_rephrase": False,
            "reasoning_traces": True,
        }
    }


# --------------------------------------------------------------------- estimate
def test_estimate_passes_estimate_true_and_mapping():
    datasets = FakeRunDatasets(
        run_return=SimpleNamespace(estimated_credits_consumed=10, estimated_minutes=3)
    )
    client = FakeClient(datasets)

    est = estimate("ds_1", prompt="prompt", context=["brand"], client=client)

    assert est.estimated_credits_consumed == 10
    dataset_id, kwargs = datasets.run_calls[-1]
    assert dataset_id == "ds_1"
    assert kwargs["estimate"] is True
    assert kwargs["column_mapping"] == {"prompt": "prompt", "context": ["brand"]}
    # No job_specification is ever sent on an estimate.
    assert "job_specification" not in kwargs


def test_estimate_includes_recipe_spec_and_brand_controls_when_given():
    datasets = FakeRunDatasets()
    client = FakeClient(datasets)

    estimate(
        "ds_1",
        prompt="question",
        brand_controls={"length": "short"},
        deduplication=True,
        client=client,
    )

    _, kwargs = datasets.run_calls[-1]
    assert kwargs["brand_controls"] == {"length": "short"}
    assert kwargs["recipe_specification"] == {"recipes": {"deduplication": True}}


# --------------------------------------------------------------------- run_full
def test_run_full_passes_estimate_false_and_job_spec():
    datasets = FakeRunDatasets()
    client = FakeClient(datasets)

    run_obj = run_full(
        "ds_2",
        prompt="prompt",
        max_rows=200,
        idempotency_key="key-abc",
        client=client,
    )

    assert run_obj.run_id == "run_123"
    dataset_id, kwargs = datasets.run_calls[-1]
    assert dataset_id == "ds_2"
    assert kwargs["estimate"] is False
    assert kwargs["column_mapping"] == {"prompt": "prompt"}
    assert kwargs["job_specification"] == {
        "max_rows": 200,
        "idempotency_key": "key-abc",
    }


def test_run_full_always_sends_a_key_and_a_new_one_each_time():
    """Without a key, a launch that is sent twice may be billed twice."""
    datasets = FakeRunDatasets()
    client = FakeClient(datasets)

    run_full("ds_3", prompt="q", client=client)
    run_full("ds_3", prompt="q", client=client)

    first, second = [kw["job_specification"] for _, kw in datasets.run_calls]
    assert set(first) == {"idempotency_key"}
    assert first != second


# ---------------------------------------------------------------- wait_for_result
class StatusEvalDatasets:
    """Fake datasets whose status/evaluation come from scripted step lists.

    Each poll advances by one step (the last step repeats), so a run that is
    already terminal while the evaluation is still running exercises the
    'both must be terminal' gate.
    """

    def __init__(self, statuses, evals):
        self._statuses = statuses
        self._evals = evals
        self.status_calls = 0
        self.eval_calls = 0

    def get_status(self, dataset_id):
        i = min(self.status_calls, len(self._statuses) - 1)
        self.status_calls += 1
        return self._statuses[i]

    def get_evaluation(self, dataset_id):
        i = min(self.eval_calls, len(self._evals) - 1)
        self.eval_calls += 1
        return self._evals[i]


def _eval(status, improvement=None, before=None, after=None):
    quality = None
    if improvement is not None or before is not None or after is not None:
        quality = SimpleNamespace(
            improvement_percent=improvement,
            score_before=before,
            score_after=after,
        )
    return SimpleNamespace(status=status, quality=quality)


def test_wait_for_result_returns_improvement_when_both_terminal():
    status = SimpleNamespace(status="succeeded", run_id="run_9", error=None)
    ev = _eval("succeeded", improvement=12.5, before=0.40, after=0.45)
    client = FakeClient(StatusEvalDatasets([status], [ev]))

    result = wait_for_result("ds_1", timeout=30.0, poll_interval=0.0, client=client)

    assert isinstance(result, RunResult)
    assert result.run_status == "succeeded"
    assert result.evaluation_status == "succeeded"
    assert result.run_id == "run_9"
    assert result.improvement_percent == 12.5
    assert result.score_before == 0.40
    assert result.score_after == 0.45
    assert result.error is None


def test_wait_for_result_waits_for_eval_to_become_terminal():
    """Run is terminal immediately but evaluation only settles on the 2nd poll."""
    statuses = [SimpleNamespace(status="succeeded", run_id="run_7", error=None)]
    evals = [_eval("running"), _eval("succeeded", improvement=8.0)]
    datasets = StatusEvalDatasets(statuses, evals)
    client = FakeClient(datasets)

    result = wait_for_result("ds_1", timeout=30.0, poll_interval=0.0, client=client)

    # It kept polling until the evaluation was terminal (>= 2 evaluation reads).
    assert datasets.eval_calls >= 2
    assert result.evaluation_status == "succeeded"
    assert result.improvement_percent == 8.0


def test_wait_for_result_times_out_without_improvement():
    """Neither side terminal and a non-positive timeout -> a timeout result."""
    statuses = [SimpleNamespace(status="running", run_id="run_1", error=None)]
    evals = [_eval("pending")]
    client = FakeClient(StatusEvalDatasets(statuses, evals))

    result = wait_for_result("ds_1", timeout=0.0, poll_interval=0.0, client=client)

    assert result.run_status == "running"
    assert result.evaluation_status == "pending"
    assert result.improvement_percent is None
    assert result.error is not None
    assert "timed out" in result.error


def test_wait_for_result_surfaces_run_error_message():
    err = SimpleNamespace(message="adaptation blew up")
    status = SimpleNamespace(status="failed", run_id="run_2", error=err)
    ev = _eval("failed")
    client = FakeClient(StatusEvalDatasets([status], [ev]))

    result = wait_for_result("ds_1", timeout=30.0, poll_interval=0.0, client=client)

    assert result.run_status == "failed"
    assert result.evaluation_status == "failed"
    assert result.error == "adaptation blew up"
    # No quality object -> improvement stays None.
    assert result.improvement_percent is None
