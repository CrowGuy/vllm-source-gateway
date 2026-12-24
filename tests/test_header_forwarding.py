from __future__ import annotations

import httpx
import pytest
from conftest import FakeStreamingUpstreamResponse, FakeUpstreamResponse, TestClient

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


def _install_upstream(install_fake_async_client, app_client: TestClient):
    return install_fake_async_client(
        app_client=app_client,
        response=FakeUpstreamResponse(payload={"id": "upstream-ok"}),
        stream_response=FakeStreamingUpstreamResponse(chunks=[b'data: {"type":"ping"}\n\n']),
    )


def _post(
    app_client: TestClient,
    *,
    path: str,
    body: dict[str, object],
    stream: bool,
    headers: httpx.Headers | dict[str, str],
) -> int:
    if stream:
        with app_client.stream(
            "POST", path, headers=headers, json={**body, "stream": True}
        ) as response:
            response.read()
        return response.status_code

    return app_client.post(path, headers=headers, json=body).status_code


def _upstream_headers(recorder) -> httpx.Headers:
    """Headers the upstream received, looked up case-insensitively and with repeats kept."""
    return httpx.Headers(recorder["headers"])


def _anthropic_only(headers: httpx.Headers) -> dict[str, str]:
    return {name: value for name, value in headers.items() if name.startswith("anthropic-")}


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize(("path", "body"), PROXY_ENDPOINTS)
def test_anthropic_headers_reach_upstream_unchanged(
    app_client,
    install_fake_async_client,
    path: str,
    body: dict[str, object],
    stream: bool,
) -> None:
    recorder = _install_upstream(install_fake_async_client, app_client)

    status_code = _post(
        app_client,
        path=path,
        body=body,
        stream=stream,
        headers={"x-api-key": "key-dept-a", **ANTHROPIC_CLIENT_HEADERS},
    )

    assert status_code == 200
    assert recorder.get("send_stream", False) is stream
    assert _anthropic_only(_upstream_headers(recorder)) == EXPECTED_UPSTREAM_ANTHROPIC_HEADERS


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize(("path", "body"), PROXY_ENDPOINTS)
def test_anthropic_header_sent_on_several_lines_reaches_upstream_with_every_line(
    app_client,
    install_fake_async_client,
    path: str,
    body: dict[str, object],
    stream: bool,
) -> None:
    recorder = _install_upstream(install_fake_async_client, app_client)

    status_code = _post(
        app_client,
        path=path,
        body=body,
        stream=stream,
        headers=httpx.Headers(
            [
                ("x-api-key", "key-dept-a"),
                ("anthropic-beta", "interleaved-thinking-2025-05-14"),
                ("anthropic-beta", "some-future-beta-2099-01-01"),
            ]
        ),
    )

    assert status_code == 200
    assert _upstream_headers(recorder).get_list("anthropic-beta") == [
        "interleaved-thinking-2025-05-14",
        "some-future-beta-2099-01-01",
    ]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize(("path", "body"), PROXY_ENDPOINTS)
def test_client_credentials_and_unlisted_headers_stay_behind_alongside_anthropic_headers(
    app_client,
    install_fake_async_client,
    path: str,
    body: dict[str, object],
    stream: bool,
) -> None:
    recorder = _install_upstream(install_fake_async_client, app_client)

    status_code = _post(
        app_client,
        path=path,
        body=body,
        stream=stream,
        headers={
            "x-api-key": "key-dept-a",
            "authorization": "Bearer caller-token",
            "cookie": "session=abc",
            "accept-encoding": "gzip",
            "x-custom-client-header": "not-on-the-allowlist",
            **ANTHROPIC_CLIENT_HEADERS,
        },
    )

    assert status_code == 200
    upstream_headers = _upstream_headers(recorder)
    assert _anthropic_only(upstream_headers) == EXPECTED_UPSTREAM_ANTHROPIC_HEADERS
    assert upstream_headers.get_list("authorization") == ["Bearer upstream-token-a"]
    assert "x-api-key" not in upstream_headers
    assert "cookie" not in upstream_headers
    assert "accept-encoding" not in upstream_headers
    assert "x-custom-client-header" not in upstream_headers
