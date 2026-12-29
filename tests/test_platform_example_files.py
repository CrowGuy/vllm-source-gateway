"""The platform gateway example config must load with the example env file."""

from __future__ import annotations

from pathlib import Path

from conftest import REPO_ROOT

from vllm_source_gateway.config import load_config

CONFIG_EXAMPLE = REPO_ROOT / "config.platform.example.yaml"
ENV_EXAMPLE = REPO_ROOT / ".env.platform.example"


def _read_env_file(path: Path) -> dict[str, str]:
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def test_platform_example_config_loads_with_example_env(monkeypatch) -> None:
    for name, value in _read_env_file(ENV_EXAMPLE).items():
        monkeypatch.setenv(name, value)

    config = load_config(CONFIG_EXAMPLE)

    assert config.timeouts.connect_seconds == 86400
    assert config.timeouts.upstream_request_seconds == 86400
    assert config.timeouts.stream_idle_seconds == 86400
    assert config.health.enabled is False
    assert config.admission_control.enabled is False
    assert config.security.reject_unknown_api_keys is True
    assert config.server.port == 8080
    assert config.server.max_request_body_bytes == 104857600
    assert config.server.max_sse_decode_buffer_bytes == 10485760

    assert set(config.departments) == {"project_a", "project_b", "coding_agent"}
    upstreams = {upstream.name: upstream for upstream in config.upstreams}
    assert set(upstreams) == {"platform", "self-hosted-llm"}
    platform, self_hosted = upstreams["platform"], upstreams["self-hosted-llm"]
    platform_keys = platform.department_authorization_tokens
    assert platform_keys is not None
    # Each project maps to its own env var in the example.
    assert len(set(platform_keys.values())) == 3
    assert self_hosted.department_authorization_tokens is None
    assert self_hosted.authorization_token is not None
