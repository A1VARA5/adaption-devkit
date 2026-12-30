"""Exercise the real SDK serializer over a mock HTTP transport; no live calls."""
import json
from types import SimpleNamespace

import pytest

from adaption_kit.run import estimate, run_full, wait_for_result


def test_current_sdk_uses_adapt_endpoint_and_same_capped_payload():
    adaption = pytest.importorskip("adaption")
    httpx = pytest.importorskip("httpx")
    requests = []

    def handle(request):
        requests.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"run_id": "r1", "estimatedCreditsConsumed": 2,
                                         "estimatedMinutes": 1, "estimate": False,
                                         "multimodalPricingApplied": False})

    with adaption.Adaption(api_key="test-only", max_retries=0,
                          http_client=httpx.Client(transport=httpx.MockTransport(handle))) as client:
        estimate("ds-test", prompt="question", max_rows=25, client=client)
        run_full("ds-test", prompt="question", max_rows=25, client=client)
    assert requests[0][0] == requests[1][0] == "/api/v1/datasets/ds-test/adapt"
    quote, run = requests[0][1], requests[1][1]
    assert quote.pop("estimate") is True
    assert run.pop("estimate") is False
    assert run["job_specification"].pop("idempotency_key")  # a launch always carries a key
    assert quote == run
    assert run["job_specification"]["max_rows"] == 25


def test_failure_does_not_wait_for_an_evaluation_that_never_started():
    datasets = SimpleNamespace(
        get_status=lambda _: SimpleNamespace(status="failed", error_data=SimpleNamespace(message="bad input")),
        get_evaluation=lambda _: SimpleNamespace(status="pending"),
    )
    result = wait_for_result("ds", timeout=1, client=SimpleNamespace(datasets=datasets))
    assert result.error == "bad input"
    assert result.run_status == "failed"


@pytest.mark.parametrize("rows", [0, -1, True, 1.5])
def test_invalid_row_budget_is_rejected_before_request(rows):
    client = SimpleNamespace(datasets=SimpleNamespace())
    with pytest.raises(ValueError):
        estimate("ds", prompt="question", max_rows=rows, client=client)
