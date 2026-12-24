"""End-to-end behavior of upstreams that use `authorization_by_department`.

The platform fixture (see conftest) has:

- upstream `platform` serving `platform-model`, with one platform key per project
- upstream `self-hosted` serving `self-hosted-model`, with one shared key
- projects `project-a` (two gateway keys) and `project-b` (one gateway key)
"""

from __future__ import annotations

import json

import httpx
import pytest
from conftest import (
    PLATFORM_SECRET_MARKER,
    FakeStreamingUpstreamResponse,
    FakeUpstreamResponse,
    TestClient,
)

PLATFORM_URL = "https://platform.example.com"
SELF_HOSTED_URL = "http://10.0.0.9:8000"

ENDPOINTS = {
    "chat_completions": {
        "path": "/v1/chat/completions",
        "body": {"messages": [{"role": "user", "content": "hi"}]},
        "response": {
            "id": "chatcmpl-1",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 5},
        },
    },
    "responses": {
        "path": "/v1/responses",
        "body": {"input": "hi"},
        "response": {
            "id": "resp-1",
            "object": "response",
            "output": [{"type": "message", "role": "assistant"}],
            "usage": {"input_tokens": 3, "output_tokens": 5},
        },
    },
    "messages": {
        "path": "/v1/messages",
        "body": {"max_tokens": 64, "messages": [{"role": "user", "content": "hi"}]},
        "response": {
            "id": "msg-1",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": "ok"}],
            "usage": {"input_tokens": 3, "output_tokens": 5},
        },
    },
}

STREAM_CHUNKS = [
    b'data: {"id":"chunk-1","delta":"ok"}\n\n',
    b"data: [DONE]\n\n",
]


def _install_upstream(install_fake_async_client, app_client, endpoint_name: str):
    return install_fake_async_client(
        app_client=app_client,
        response=FakeUpstreamResponse(payload=ENDPOINTS[endpoint_name]["response"]),
        stream_response=FakeStreamingUpstreamResponse(chunks=STREAM_CHUNKS),
    )


def _call(
    app_client: TestClient,
    *,
    endpoint_name: str,
    model: str,
    stream: bool,
    headers: dict[str, str],
) -> tuple[int, bytes]:
    endpoint = ENDPOINTS[endpoint_name]
    body = {"model": model, **endpoint["body"]}
    if stream:
        body["stream"] = True
        with app_client.stream("POST", endpoint["path"], headers=headers, json=body) as response:
            content = b"".join(response.iter_bytes())
        return response.status_code, content

    response = app_client.post(endpoint["path"], headers=headers, json=body)
    return response.status_code, response.content


def _sent(recorder) -> list[tuple[str, str | None]]:
    return [
        (request["url"], request["headers"].get("authorization"))
        for request in recorder["requests"]
    ]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("endpoint_name", list(ENDPOINTS))
def test_each_project_uses_its_own_platform_key_for_the_same_model(
    platform_app_client,
    install_fake_async_client,
    endpoint_name,
    stream,
) -> None:
    recorder = _install_upstream(install_fake_async_client, platform_app_client, endpoint_name)
    path = ENDPOINTS[endpoint_name]["path"]

    for gateway_key in ("gw-secret-project-a", "gw-secret-project-b"):
        status_code, _ = _call(
            platform_app_client,
            endpoint_name=endpoint_name,
            model="platform-model",
            stream=stream,
            headers={"authorization": f"Bearer {gateway_key}"},
        )
        assert status_code == 200

    assert _sent(recorder) == [
        (f"{PLATFORM_URL}{path}", "Bearer platform-secret-project-a"),
        (f"{PLATFORM_URL}{path}", "Bearer platform-secret-project-b"),
    ]

    metrics_text = platform_app_client.get("/metrics").text
    for project in ("project-a", "project-b"):
        assert (
            f'gateway_http_requests_total{{department="{project}",endpoint="{endpoint_name}",'
            'method="POST",status_class="2xx"} 1.0'
        ) in metrics_text


def test_platform_token_usage_is_recorded_under_the_project_name(
    platform_app_client,
    install_fake_async_client,
) -> None:
    _install_upstream(install_fake_async_client, platform_app_client, "chat_completions")

    status_code, _ = _call(
        platform_app_client,
        endpoint_name="chat_completions",
        model="platform-model",
        stream=False,
        headers={"x-api-key": "gw-secret-project-b"},
    )

    assert status_code == 200
    metrics_text = platform_app_client.get("/metrics").text
    assert (
        'gateway_prompt_tokens_total{department="project-b",model_name="platform-model"} 3.0'
        in metrics_text
    )
    assert (
        'gateway_generation_tokens_total{department="project-b",model_name="platform-model"} 5.0'
        in metrics_text
    )
    assert (
        'gateway_source_resolution_total{department="project-b",resolution_source="api_key"} 1.0'
        in metrics_text
    )


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_both_gateway_keys_of_a_project_map_to_the_same_platform_key(
    platform_app_client,
    install_fake_async_client,
    stream,
) -> None:
    recorder = _install_upstream(install_fake_async_client, platform_app_client, "responses")

    for gateway_key in ("gw-secret-project-a", "gw-secret-project-a-next"):
        status_code, _ = _call(
            platform_app_client,
            endpoint_name="responses",
            model="platform-model",
            stream=stream,
            headers={"x-api-key": gateway_key},
        )
        assert status_code == 200

    assert _sent(recorder) == [
        (f"{PLATFORM_URL}/v1/responses", "Bearer platform-secret-project-a"),
        (f"{PLATFORM_URL}/v1/responses", "Bearer platform-secret-project-a"),
    ]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_one_gateway_key_reaches_platform_and_self_hosted_with_each_service_key(
    platform_app_client,
    install_fake_async_client,
    stream,
) -> None:
    recorder = _install_upstream(install_fake_async_client, platform_app_client, "messages")

    for model in ("platform-model", "self-hosted-model"):
        status_code, _ = _call(
            platform_app_client,
            endpoint_name="messages",
            model=model,
            stream=stream,
            headers={"x-api-key": "gw-secret-project-a"},
        )
        assert status_code == 200

    assert _sent(recorder) == [
        (f"{PLATFORM_URL}/v1/messages", "Bearer platform-secret-project-a"),
        (f"{SELF_HOSTED_URL}/v1/messages", "Bearer self-hosted-secret"),
    ]

    metrics_text = platform_app_client.get("/metrics").text
    for model in ("platform-model", "self-hosted-model"):
        assert (
            'gateway_model_http_requests_total{department="project-a",endpoint="messages",'
            f'method="POST",model_name="{model}",status_class="2xx"}} 1.0'
        ) in metrics_text


def test_models_lists_platform_and_self_hosted_models(platform_app_client) -> None:
    response = platform_app_client.get("/v1/models")

    assert response.status_code == 200
    assert [model["id"] for model in response.json()["data"]] == [
        "platform-model",
        "self-hosted-model",
    ]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_platform_authorization_from_env_is_never_used_for_forwarding(
    monkeypatch,
    platform_config_dict,
    write_config,
    install_fake_async_client,
    stream,
) -> None:
    from vllm_source_gateway.main import create_app

    monkeypatch.setenv("PLATFORM_HEALTH_TOKEN", "platform-health-secret")
    platform_config_dict["upstreams"][0]["authorization_from_env"] = "PLATFORM_HEALTH_TOKEN"
    config_path = write_config(platform_config_dict, filename="platform-with-health-token.yaml")

    with TestClient(create_app(config_path=config_path)) as app_client:
        recorder = _install_upstream(install_fake_async_client, app_client, "chat_completions")
        status_code, _ = _call(
            app_client,
            endpoint_name="chat_completions",
            model="platform-model",
            stream=stream,
            headers={"x-api-key": "gw-secret-project-b"},
        )

    assert status_code == 200
    assert _sent(recorder) == [
        (f"{PLATFORM_URL}/v1/chat/completions", "Bearer platform-secret-project-b"),
    ]


async def test_platform_authorization_from_env_is_used_for_health_probes(
    monkeypatch,
    platform_config_dict,
) -> None:
    from vllm_source_gateway.config import AppConfig
    from vllm_source_gateway.routing import RoutingRegistry
    from vllm_source_gateway.services.upstream_health import UpstreamHealthMonitor

    monkeypatch.setenv("PLATFORM_HEALTH_TOKEN", "platform-health-secret")
    platform_config_dict["upstreams"][0]["authorization_from_env"] = "PLATFORM_HEALTH_TOKEN"
    platform_config_dict["health"]["enabled"] = True
    config = AppConfig.model_validate(platform_config_dict)
    probes: list[tuple[str, dict[str, str]]] = []

    class FakeHealthClient:
        async def get(self, url, *, headers, follow_redirects):
            probes.append((url, headers))
            return httpx.Response(200)

        async def aclose(self):
            return None

    monkeypatch.setattr(
        "vllm_source_gateway.services.upstream_health.httpx.AsyncClient",
        lambda **_kwargs: FakeHealthClient(),
    )

    monitor = UpstreamHealthMonitor(
        config=config,
        routing_registry=RoutingRegistry.from_config(config),
    )
    await monitor.refresh_all()

    assert sorted(probes) == [
        (f"{SELF_HOSTED_URL}/v1/models", {"authorization": "Bearer self-hosted-secret"}),
        (f"{PLATFORM_URL}/v1/models", {"authorization": "Bearer platform-health-secret"}),
    ]


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"x-api-key": "not-a-gateway-key"},
        {"authorization": "Bearer not-a-gateway-key"},
    ],
    ids=["missing", "unknown-x-api-key", "unknown-bearer"],
)
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_missing_or_unknown_gateway_key_returns_401_without_upstream_request(
    platform_app_client,
    install_fake_async_client,
    headers,
    stream,
) -> None:
    recorder = _install_upstream(install_fake_async_client, platform_app_client, "chat_completions")

    status_code, _ = _call(
        platform_app_client,
        endpoint_name="chat_completions",
        model="platform-model",
        stream=stream,
        headers=headers,
    )

    assert status_code == 401
    assert recorder["requests"] == []


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_request_is_rejected_when_project_has_no_platform_key_at_runtime(
    platform_app_client,
    install_fake_async_client,
    stream,
) -> None:
    from vllm_source_gateway.models import UpstreamTarget
    from vllm_source_gateway.routing import RoutingRegistry

    # Startup validation makes this unreachable through configuration, so simulate a
    # registry whose platform upstream lacks project-b's key.
    platform_app_client.app.state.routing_registry = RoutingRegistry(
        [
            UpstreamTarget(
                name="platform",
                base_url=PLATFORM_URL,
                models=("platform-model",),
                authorization_token="platform-health-secret",
                department_authorization_tokens={"project-a": "platform-secret-project-a"},
            )
        ]
    )
    recorder = _install_upstream(install_fake_async_client, platform_app_client, "chat_completions")

    status_code, body = _call(
        platform_app_client,
        endpoint_name="chat_completions",
        model="platform-model",
        stream=stream,
        headers={"x-api-key": "gw-secret-project-b"},
    )

    assert status_code == 403
    assert PLATFORM_SECRET_MARKER.encode() not in body
    assert recorder["requests"] == []

    metrics_text = platform_app_client.get("/metrics").text
    assert (
        'gateway_http_request_failures_total{department="project-b",endpoint="chat_completions",'
        'failure_origin="gateway",method="POST",status_class="4xx"} 1.0'
    ) in metrics_text


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_platform_connect_error_returns_502_without_falling_back(
    platform_app_client,
    install_fake_async_client,
    stream,
) -> None:
    recorder = install_fake_async_client(
        app_client=platform_app_client,
        exception=httpx.ConnectError("connection refused"),
    )

    status_code, _ = _call(
        platform_app_client,
        endpoint_name="chat_completions",
        model="platform-model",
        stream=stream,
        headers={"x-api-key": "gw-secret-project-a"},
    )

    assert status_code == 502
    assert _sent(recorder) == [
        (f"{PLATFORM_URL}/v1/chat/completions", "Bearer platform-secret-project-a"),
    ]


@pytest.mark.parametrize("upstream_status", [401, 429, 500, 503])
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_platform_error_status_and_body_pass_through_after_one_request(
    platform_app_client,
    install_fake_async_client,
    upstream_status,
    stream,
) -> None:
    error_body = {"error": {"message": f"platform said {upstream_status}", "code": "x"}}
    error_bytes = json.dumps(error_body).encode("utf-8")
    recorder = install_fake_async_client(
        app_client=platform_app_client,
        response=FakeUpstreamResponse(status_code=upstream_status, payload=error_body),
        stream_response=FakeStreamingUpstreamResponse(
            chunks=[error_bytes],
            status_code=upstream_status,
            headers={"content-type": "application/json"},
        ),
    )

    status_code, body = _call(
        platform_app_client,
        endpoint_name="responses",
        model="platform-model",
        stream=stream,
        headers={"x-api-key": "gw-secret-project-a"},
    )

    assert status_code == upstream_status
    assert json.loads(body) == error_body
    assert len(recorder["requests"]) == 1

    metrics_text = platform_app_client.get("/metrics").text
    assert (
        'gateway_http_request_failures_total{department="project-a",endpoint="responses",'
        f'failure_origin="upstream",method="POST",status_class="{upstream_status // 100}xx"}} 1.0'
    ) in metrics_text


def test_general_upstreams_still_round_robin_next_to_a_platform_upstream(
    platform_config_dict,
    write_config,
    install_fake_async_client,
) -> None:
    from vllm_source_gateway.main import create_app

    platform_config_dict["upstreams"] += [
        {"name": "gpu-a", "base_url": "http://10.0.0.1:8000", "models": ["shared-model"]},
        {"name": "gpu-b", "base_url": "http://10.0.0.2:8000", "models": ["shared-model"]},
    ]
    config_path = write_config(platform_config_dict, filename="platform-plus-shared.yaml")

    with TestClient(create_app(config_path=config_path)) as app_client:
        recorder = _install_upstream(install_fake_async_client, app_client, "chat_completions")
        for _ in range(2):
            status_code, _ = _call(
                app_client,
                endpoint_name="chat_completions",
                model="shared-model",
                stream=False,
                headers={"x-api-key": "gw-secret-project-a"},
            )
            assert status_code == 200

    assert _sent(recorder) == [
        ("http://10.0.0.1:8000/v1/chat/completions", None),
        ("http://10.0.0.2:8000/v1/chat/completions", None),
    ]
