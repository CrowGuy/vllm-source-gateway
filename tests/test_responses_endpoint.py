from __future__ import annotations

import json

import httpx
import pytest

from conftest import FakeStreamingUpstreamResponse, FakeUpstreamResponse, TestClient


def test_responses_proxies_success_and_records_usage(
    app_client,
    install_fake_async_client,
) -> None:
    recorder = install_fake_async_client(
        app_client=app_client,
        response=FakeUpstreamResponse(
            headers={
                "content-type": "application/json",
                "connection": "keep-alive",
                "keep-alive": "timeout=5",
                "transfer-encoding": "chunked",
                "content-encoding": "gzip",
            },
            payload={
                "id": "resp-123",
                "object": "response",
                "output": [{"type": "message", "role": "assistant"}],
                "usage": {"input_tokens": 8, "output_tokens": 21},
            }
        )
    )

    response = app_client.post(
        "/v1/responses",
        headers={
            "x-api-key": "key-dept-b",
            "authorization": "Bearer caller-token",
        },
        json={
            "model": "model-b",
            "input": "hello",
        },
    )

    assert response.status_code == 200
    assert response.json()["id"] == "resp-123"
    assert recorder["url"] == "http://10.0.0.2:8000/v1/responses"
    assert recorder["json"]["model"] == "model-b"
    assert recorder["headers"]["authorization"] == "Bearer upstream-token-b"
    assert "x-api-key" not in recorder["headers"]
    assert response.headers["content-type"].startswith("application/json")
    assert "connection" not in response.headers
    assert "keep-alive" not in response.headers
    assert "transfer-encoding" not in response.headers
    assert "content-encoding" not in response.headers

    metrics_response = app_client.get("/metrics")
    metrics_text = metrics_response.text

    assert 'gateway_prompt_tokens_total{department="dept-b",model_name="model-b"} 8.0' in metrics_text
    assert 'gateway_generation_tokens_total{department="dept-b",model_name="model-b"} 21.0' in metrics_text
    assert 'gateway_token_accounting_total{accounting_status="recorded",endpoint="responses"} 1.0' in metrics_text
    assert (
        'gateway_model_http_requests_total{department="dept-b",endpoint="responses",'
        'method="POST",model_name="model-b",status_class="2xx"} 1.0'
        in metrics_text
    )
    assert (
        'gateway_model_token_accounting_total{accounting_status="recorded",'
        'department="dept-b",endpoint="responses",model_name="model-b"} 1.0'
        in metrics_text
    )


def test_responses_tracks_missing_usage_without_guessing_tokens(
    app_client,
    install_fake_async_client,
) -> None:
    install_fake_async_client(
        app_client=app_client,
        response=FakeUpstreamResponse(
            payload={
                "id": "resp-usage-missing",
                "object": "response",
                "output": [{"type": "message", "role": "assistant"}],
            }
        )
    )

    response = app_client.post(
        "/v1/responses",
        headers={"x-api-key": "key-dept-b"},
        json={
            "model": "model-b",
            "input": "hello",
        },
    )

    assert response.status_code == 200

    metrics_response = app_client.get("/metrics")
    metrics_text = metrics_response.text

    assert 'gateway_token_accounting_total{accounting_status="missing_usage",endpoint="responses"} 1.0' in metrics_text
    assert (
        'gateway_model_token_accounting_total{accounting_status="missing_usage",'
        'department="dept-b",endpoint="responses",model_name="model-b"} 1.0'
        in metrics_text
    )
    assert 'gateway_prompt_tokens_total{department="dept-b",model_name="model-b"}' not in metrics_text
    assert 'gateway_generation_tokens_total{department="dept-b",model_name="model-b"}' not in metrics_text


def test_responses_returns_502_on_upstream_http_error(
    app_client,
    install_fake_async_client,
) -> None:
    install_fake_async_client(app_client=app_client, exception=httpx.ConnectError("connection failed"))

    response = app_client.post(
        "/v1/responses",
        headers={"x-api-key": "key-dept-b"},
        json={
            "model": "model-b",
            "input": "hello",
        },
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "upstream request failed"}


def test_responses_returns_422_when_model_is_missing(app_client) -> None:
    response = app_client.post(
        "/v1/responses",
        headers={"x-api-key": "key-dept-b"},
        json={"input": "hello"},
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "missing model"}
    metrics_text = app_client.get("/metrics").text
    assert (
        'gateway_http_request_failures_total{department="dept-b",endpoint="responses",failure_origin="gateway",method="POST",status_class="4xx"} 1.0'
        in metrics_text
    )
    assert "gateway_model_http_requests_total{" not in metrics_text
    assert "gateway_model_token_accounting_total{" not in metrics_text


def test_responses_streams_sse_and_tracks_missing_usage(
    app_client,
    install_fake_async_client,
) -> None:
    recorder = install_fake_async_client(
        app_client=app_client,
        stream_response=FakeStreamingUpstreamResponse(
            chunks=[
                b'data: {"id":"resp-1","output":[{"type":"output_text","text":"hel"}]}\n\n',
                b'data: {"id":"resp-1","output":[{"type":"output_text","text":"lo"}]}\n\n',
                b"data: [DONE]\n\n",
            ]
        )
    )

    with app_client.stream(
        "POST",
        "/v1/responses",
        headers={"x-api-key": "key-dept-b"},
        json={
            "model": "model-b",
            "input": "hello",
            "stream": True,
        },
    ) as response:
        body = b"".join(response.iter_bytes())

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert b'"text":"hel"' in body
    assert recorder["headers"]["authorization"] == "Bearer upstream-token-b"

    metrics_text = app_client.get("/metrics").text

    assert 'gateway_token_accounting_total{accounting_status="missing_usage",endpoint="responses"} 1.0' in metrics_text
    assert 'gateway_prompt_tokens_total{department="dept-b",model_name="model-b"}' not in metrics_text
    assert 'gateway_generation_tokens_total{department="dept-b",model_name="model-b"}' not in metrics_text


def _sse_event(payload: dict[str, object]) -> bytes:
    return f"event: {payload['type']}\ndata: {json.dumps(payload)}\n\n".encode()


def _stream_responses(
    app_client,
    install_fake_async_client,
    *,
    chunks: list[bytes],
    status_code: int = 200,
) -> tuple[bytes, str]:
    install_fake_async_client(
        app_client=app_client,
        stream_response=FakeStreamingUpstreamResponse(chunks=chunks, status_code=status_code),
    )

    with app_client.stream(
        "POST",
        "/v1/responses",
        headers={"x-api-key": "key-dept-b"},
        json={"model": "model-b", "input": "hello", "stream": True},
    ) as response:
        body = b"".join(response.iter_bytes())

    assert response.status_code == status_code
    return body, app_client.get("/metrics").text


def _assert_recorded_once(metrics_text: str, *, prompt: float, generation: float) -> None:
    labels = 'department="dept-b",model_name="model-b"'
    assert f"gateway_prompt_tokens_total{{{labels}}} {prompt}" in metrics_text
    assert f"gateway_generation_tokens_total{{{labels}}} {generation}" in metrics_text
    assert (
        'gateway_model_token_accounting_total{accounting_status="recorded",'
        'department="dept-b",endpoint="responses",model_name="model-b"} 1.0'
        in metrics_text
    )
    assert 'accounting_status="missing_usage"' not in metrics_text


def _assert_missing_usage(metrics_text: str) -> None:
    assert (
        'gateway_model_token_accounting_total{accounting_status="missing_usage",'
        'department="dept-b",endpoint="responses",model_name="model-b"} 1.0'
        in metrics_text
    )
    assert "gateway_prompt_tokens_total{" not in metrics_text
    assert "gateway_generation_tokens_total{" not in metrics_text


def test_responses_stream_records_usage_from_completed_event(
    app_client,
    install_fake_async_client,
) -> None:
    chunks = [
        _sse_event({"type": "response.output_text.delta", "delta": "hello"}),
        _sse_event(
            {
                "type": "response.completed",
                "response": {"id": "resp-1", "usage": {"input_tokens": 8, "output_tokens": 21}},
            }
        ),
    ]

    body, metrics_text = _stream_responses(app_client, install_fake_async_client, chunks=chunks)

    assert body == b"".join(chunks)
    _assert_recorded_once(metrics_text, prompt=8.0, generation=21.0)


@pytest.mark.parametrize("event_type", ["response.in_progress", "response.failed"])
def test_responses_stream_ignores_usage_outside_successful_final_events(
    app_client,
    install_fake_async_client,
    event_type: str,
) -> None:
    chunks = [
        _sse_event(
            {
                "type": event_type,
                "response": {"id": "resp-1", "usage": {"input_tokens": 8, "output_tokens": 1}},
            }
        ),
    ]

    body, metrics_text = _stream_responses(app_client, install_fake_async_client, chunks=chunks)

    assert body == b"".join(chunks)
    _assert_missing_usage(metrics_text)


def test_responses_stream_records_usage_from_incomplete_event(
    app_client,
    install_fake_async_client,
) -> None:
    chunks = [
        _sse_event(
            {
                "type": "response.incomplete",
                "response": {"id": "resp-1", "usage": {"input_tokens": 8, "output_tokens": 21}},
            }
        ),
    ]

    _, metrics_text = _stream_responses(app_client, install_fake_async_client, chunks=chunks)

    _assert_recorded_once(metrics_text, prompt=8.0, generation=21.0)


def test_responses_stream_records_usage_once_when_events_arrive_in_fragments(
    app_client,
    install_fake_async_client,
) -> None:
    stream = b"".join(
        [
            _sse_event({"type": "response.created", "response": {"id": "resp-1", "usage": None}}),
            _sse_event(
                {
                    "type": "response.in_progress",
                    "response": {"id": "resp-1", "usage": {"input_tokens": 8, "output_tokens": 1}},
                }
            ),
            _sse_event(
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp-1",
                        "usage": {"input_tokens": 8, "output_tokens": 21},
                    },
                }
            ),
        ]
    )
    chunks = [stream[start : start + 7] for start in range(0, len(stream), 7)]

    body, metrics_text = _stream_responses(app_client, install_fake_async_client, chunks=chunks)

    assert body == stream
    _assert_recorded_once(metrics_text, prompt=8.0, generation=21.0)


def test_responses_stream_reports_missing_usage_when_completed_event_has_none(
    app_client,
    install_fake_async_client,
) -> None:
    chunks = [
        _sse_event({"type": "response.completed", "response": {"id": "resp-1", "usage": None}}),
    ]

    _, metrics_text = _stream_responses(app_client, install_fake_async_client, chunks=chunks)

    _assert_missing_usage(metrics_text)


def test_responses_stream_does_not_record_tokens_for_non_2xx(
    app_client,
    install_fake_async_client,
) -> None:
    chunks = [
        _sse_event(
            {
                "type": "response.completed",
                "response": {"id": "resp-1", "usage": {"input_tokens": 8, "output_tokens": 21}},
            }
        ),
    ]

    body, metrics_text = _stream_responses(
        app_client, install_fake_async_client, chunks=chunks, status_code=500
    )

    assert body == b"".join(chunks)
    _assert_missing_usage(metrics_text)


def test_responses_returns_413_when_request_body_exceeds_limit(
    sample_config_copy,
    write_config,
) -> None:
    from vllm_source_gateway.main import create_app

    sample_config_copy["server"]["max_request_body_bytes"] = 48
    config_path = write_config(sample_config_copy, filename="small-body-limit.yaml")
    payload = {
        "model": "model-b",
        "input": "hello from an oversized payload",
    }

    with TestClient(create_app(config_path=config_path)) as app_client:
        response = app_client.post(
            "/v1/responses",
            headers={"x-api-key": "key-dept-b", "content-type": "application/json"},
            content=json.dumps(payload).encode("utf-8"),
        )

        assert response.status_code == 413
        assert response.json() == {
            "detail": "request body too large; max_request_body_bytes=48"
        }

        metrics_text = app_client.get("/metrics").text
        assert (
            'gateway_http_requests_total{department="dept-b",endpoint="responses",method="POST",status_class="4xx"} 1.0'
            in metrics_text
        )
