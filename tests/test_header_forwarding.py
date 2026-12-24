from __future__ import annotations

import pytest
from conftest import FakeStreamingUpstreamResponse, FakeUpstreamResponse

# Each frozen proxy path with a minimal body that routes to `model-a` on gpu-a.
PROXY_ENDPOINTS = [
    pytest.param(
        "/v1/chat/completions",
        {"model": "model-a", "messages": [{"role": "user", "content": "hello"}]},
        id="chat-completions",
    ),
    pytest.param(
        "/v1/responses",
        {"model": "model-a", "input": "hello"},
        id="responses",
    ),
    pytest.param(
        "/v1/messages",
        {"model": "model-a", "max_tokens": 16, "messages": [{"role": "user", "content": "hello"}]},
        id="messages",
    ),
]

# Mixed-case names on purpose: matching must not depend on how the client spells them.
# The beta values are arbitrary, including one no allowlist could know about.
ANTHROPIC_CLIENT_HEADERS = {
    "Anthropic-Version": "2023-06-01",
    "ANTHROPIC-BETA": "interleaved-thinking-2025-05-14,some-future-beta-2099-01-01",
    "anthropic-dangerous-direct-browser-access": "true",
}
EXPECTED_UPSTREAM_ANTHROPIC_HEADERS = {
    "anthropic-version": "2023-06-01",
    "anthropic-beta": "interleaved-thinking-2025-05-14,some-future-beta-2099-01-01",
    "anthropic-dangerous-direct-browser-access": "true",
}


def _upstream_anthropic_headers(recorded_headers: dict[str, str]) -> dict[str, str]:
    return {
        name.lower(): value
        for name, value in recorded_headers.items()
        if name.lower().startswith("anthropic-")
    }


@pytest.mark.parametrize(("path", "body"), PROXY_ENDPOINTS)
def test_anthropic_headers_reach_upstream_unchanged(
    app_client,
    install_fake_async_client,
    path: str,
    body: dict[str, object],
) -> None:
    recorder = install_fake_async_client(
        app_client=app_client,
        response=FakeUpstreamResponse(payload={"id": "upstream-ok"}),
    )

    response = app_client.post(
        path,
        headers={"x-api-key": "key-dept-a", **ANTHROPIC_CLIENT_HEADERS},
        json=body,
    )

    assert response.status_code == 200
    assert _upstream_anthropic_headers(recorder["headers"]) == EXPECTED_UPSTREAM_ANTHROPIC_HEADERS


@pytest.mark.parametrize(("path", "body"), PROXY_ENDPOINTS)
def test_anthropic_headers_reach_upstream_unchanged_when_streaming(
    app_client,
    install_fake_async_client,
    path: str,
    body: dict[str, object],
) -> None:
    recorder = install_fake_async_client(
        app_client=app_client,
        stream_response=FakeStreamingUpstreamResponse(chunks=[b'data: {"type":"ping"}\n\n']),
    )

    with app_client.stream(
        "POST",
        path,
        headers={"x-api-key": "key-dept-a", **ANTHROPIC_CLIENT_HEADERS},
        json={**body, "stream": True},
    ) as response:
        response.read()

    assert response.status_code == 200
    assert recorder["send_stream"] is True
    assert _upstream_anthropic_headers(recorder["headers"]) == EXPECTED_UPSTREAM_ANTHROPIC_HEADERS


@pytest.mark.parametrize(("path", "body"), PROXY_ENDPOINTS)
def test_client_credentials_and_unlisted_headers_stay_behind_alongside_anthropic_headers(
    app_client,
    install_fake_async_client,
    path: str,
    body: dict[str, object],
) -> None:
    recorder = install_fake_async_client(
        app_client=app_client,
        response=FakeUpstreamResponse(payload={"id": "upstream-ok"}),
    )

    response = app_client.post(
        path,
        headers={
            "x-api-key": "key-dept-a",
            "authorization": "Bearer caller-token",
            "cookie": "session=abc",
            "accept-encoding": "gzip",
            "x-custom-client-header": "not-on-the-allowlist",
            **ANTHROPIC_CLIENT_HEADERS,
        },
        json=body,
    )

    assert response.status_code == 200
    upstream_headers = {name.lower(): value for name, value in recorder["headers"].items()}
    assert upstream_headers["authorization"] == "Bearer upstream-token-a"
    assert "x-api-key" not in upstream_headers
    assert "cookie" not in upstream_headers
    assert "accept-encoding" not in upstream_headers
    assert "x-custom-client-header" not in upstream_headers
