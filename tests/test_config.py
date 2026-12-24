from __future__ import annotations

import re
import traceback

import pytest

from vllm_source_gateway.config import ConfigError, load_config


def _valid_admission_control_config() -> dict:
    return {
        "enabled": True,
        "global_model_limits": {
            "shared-model": {"max_active_requests": 8},
        },
        "department_model_limits": [
            {
                "department": "dept-a",
                "model_name": "shared-model",
                "max_active_requests": 2,
            }
        ],
        "token_budgets": [
            {
                "department": "dept-a",
                "model_name": "shared-model",
                "max_tokens": 1000,
                "window_seconds": 60,
            }
        ],
        "request_shape_limits": {
            "shared-model": {
                "max_request_body_bytes": 4096,
                "max_output_tokens": 128,
            }
        },
        "retry_guard": {
            "enabled": True,
            "window_seconds": 10,
            "max_events": 3,
            "cooldown_seconds": 5,
        },
    }


def test_load_config_returns_validated_app_config(sample_config_path) -> None:
    config = load_config(sample_config_path)

    assert config.server.host == "127.0.0.1"
    assert config.server.port == 8080
    assert config.server.max_request_body_bytes == 4194304
    assert config.server.max_sse_decode_buffer_bytes == 262144
    assert config.routing.strategy == "round_robin"
    assert config.model_names == ["model-a", "model-b", "shared-model"]
    assert config.departments["dept-a"].api_keys == ["key-dept-a"]
    assert config.upstreams[0].authorization_token == "upstream-token-a"
    assert config.upstreams[1].authorization_token == "upstream-token-b"
    assert config.admission_control.enabled is False


def test_load_config_accepts_admission_control(sample_config_copy, write_config) -> None:
    sample_config_copy["admission_control"] = _valid_admission_control_config()
    sample_config_copy["admission_control"]["default_retry_after_seconds"] = 17
    config_path = write_config(sample_config_copy, filename="admission-control.yaml")

    config = load_config(config_path)

    assert config.admission_control.enabled is True
    assert config.admission_control.global_model_limits["shared-model"].max_active_requests == 8
    assert config.admission_control.department_model_limits[0].max_active_requests == 2
    assert config.admission_control.token_budgets[0].max_tokens == 1000
    assert config.admission_control.request_shape_limits["shared-model"].max_output_tokens == 128


@pytest.mark.parametrize(
    ("mutate", "expected_error"),
    [
        (
            lambda admission_control: admission_control["global_model_limits"].__setitem__(
                "missing-model",
                {"max_active_requests": 1},
            ),
            "global_model_limits references unknown model 'missing-model'.*"
            "allowed models: model-a, model-b, shared-model",
        ),
        (
            lambda admission_control: admission_control["request_shape_limits"].__setitem__(
                "missing-model",
                {"max_output_tokens": 128},
            ),
            "request_shape_limits references unknown model 'missing-model'.*"
            "allowed models: model-a, model-b, shared-model",
        ),
        (
            lambda admission_control: admission_control["department_model_limits"].__setitem__(
                0,
                {
                    "department": "missing-dept",
                    "model_name": "shared-model",
                    "max_active_requests": 2,
                },
            ),
            "department_model_limits references unknown department 'missing-dept'.*"
            "allowed departments: dept-a, dept-b",
        ),
        (
            lambda admission_control: admission_control["department_model_limits"].__setitem__(
                0,
                {
                    "department": "dept-a",
                    "model_name": "missing-model",
                    "max_active_requests": 2,
                },
            ),
            "department_model_limits references unknown model 'missing-model'.*"
            "allowed models: model-a, model-b, shared-model",
        ),
        (
            lambda admission_control: admission_control["token_budgets"].__setitem__(
                0,
                {
                    "department": "missing-dept",
                    "model_name": "shared-model",
                    "max_tokens": 1000,
                    "window_seconds": 60,
                },
            ),
            "token_budgets references unknown department 'missing-dept'.*"
            "allowed departments: dept-a, dept-b",
        ),
        (
            lambda admission_control: admission_control["token_budgets"].__setitem__(
                0,
                {
                    "department": "dept-a",
                    "model_name": "missing-model",
                    "max_tokens": 1000,
                    "window_seconds": 60,
                },
            ),
            "token_budgets references unknown model 'missing-model'.*"
            "allowed models: model-a, model-b, shared-model",
        ),
    ],
)
def test_load_config_rejects_enabled_admission_unknown_references(
    sample_config_copy,
    write_config,
    mutate,
    expected_error,
) -> None:
    admission_control = _valid_admission_control_config()
    mutate(admission_control)
    sample_config_copy["admission_control"] = admission_control
    config_path = write_config(sample_config_copy, filename="bad-admission-reference.yaml")

    with pytest.raises(ConfigError, match=expected_error):
        load_config(config_path)


@pytest.mark.parametrize(
    ("field_name", "duplicate_entry", "expected_error"),
    [
        (
            "department_model_limits",
            {
                "department": "dept-a",
                "model_name": "shared-model",
                "max_active_requests": 3,
            },
            "department_model_limits contains duplicate department/model pair "
            "'dept-a'/'shared-model'",
        ),
        (
            "token_budgets",
            {
                "department": "dept-a",
                "model_name": "shared-model",
                "max_tokens": 2000,
                "window_seconds": 120,
            },
            "token_budgets contains duplicate department/model pair 'dept-a'/'shared-model'",
        ),
    ],
)
def test_load_config_rejects_enabled_admission_duplicate_department_model_pairs(
    sample_config_copy,
    write_config,
    field_name,
    duplicate_entry,
    expected_error,
) -> None:
    admission_control = _valid_admission_control_config()
    admission_control[field_name].append(duplicate_entry)
    sample_config_copy["admission_control"] = admission_control
    config_path = write_config(sample_config_copy, filename="duplicate-admission-pair.yaml")

    with pytest.raises(ConfigError, match=expected_error):
        load_config(config_path)


def test_load_config_allows_disabled_admission_unknown_references(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["admission_control"] = {
        "enabled": False,
        "global_model_limits": {"missing-model": {"max_active_requests": 1}},
        "department_model_limits": [
            {
                "department": "missing-dept",
                "model_name": "missing-model",
                "max_active_requests": 1,
            }
        ],
        "token_budgets": [
            {
                "department": "missing-dept",
                "model_name": "missing-model",
                "max_tokens": 1000,
                "window_seconds": 60,
            }
        ],
        "request_shape_limits": {"missing-model": {"max_output_tokens": 128}},
    }
    config_path = write_config(sample_config_copy, filename="disabled-admission-draft.yaml")

    config = load_config(config_path)

    assert config.admission_control.enabled is False


def test_load_config_rejects_empty_admission_control_model_key(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["admission_control"] = {
        "global_model_limits": {
            " ": {"max_active_requests": 1},
        },
    }
    config_path = write_config(sample_config_copy, filename="bad-admission-control.yaml")

    with pytest.raises(ConfigError, match="global_model_limits keys must be non-empty"):
        load_config(config_path)


def test_load_config_resolves_department_api_keys_from_env(
    monkeypatch,
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"] = {"api_keys_from_env": "DEPT_A_KEYS"}
    monkeypatch.setenv("DEPT_A_KEYS", "key-dept-a,key-dept-a-2")
    config_path = write_config(sample_config_copy, filename="api-keys-from-env.yaml")

    config = load_config(config_path)

    assert config.departments["dept-a"].api_keys == ["key-dept-a", "key-dept-a-2"]


def test_load_config_resolves_department_api_keys_from_json_array_env(
    monkeypatch,
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"] = {"api_keys_from_env": "DEPT_A_KEYS"}
    monkeypatch.setenv("DEPT_A_KEYS", '["key-dept-a","key-dept-a-2"]')
    config_path = write_config(sample_config_copy, filename="api-keys-from-json-env.yaml")

    config = load_config(config_path)

    assert config.departments["dept-a"].api_keys == ["key-dept-a", "key-dept-a-2"]


def test_load_config_resolves_upstream_authorization_from_env(
    monkeypatch,
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["upstreams"][0]["authorization_from_env"] = "UPSTREAM_MODEL_A_TOKEN"
    monkeypatch.setenv("UPSTREAM_MODEL_A_TOKEN", "prod-token-a")
    config_path = write_config(sample_config_copy, filename="upstream-auth-from-env.yaml")

    config = load_config(config_path)

    assert config.upstreams[0].authorization_token == "prod-token-a"


def test_load_config_accepts_model_catalog(sample_config_copy, write_config) -> None:
    sample_config_copy["model_catalog"] = {
        "model-a": {
            "display_name": "Model A",
            "hosted_on": "DGX-A100",
            "use_cases": [" coding ", "general chat"],
            "api_paths": ["chat", "responses", "messages"],
            "context_window": " 32k tokens ",
            "recommended_for": ["code agents"],
            "known_limits": ["not for embeddings"],
            "example_prompt": " Say hello. ",
        }
    }
    config_path = write_config(sample_config_copy, filename="model-catalog.yaml")

    config = load_config(config_path)

    catalog_entry = config.model_catalog["model-a"]
    assert catalog_entry.display_name == "Model A"
    assert catalog_entry.hosted_on == "DGX-A100"
    assert catalog_entry.use_cases == ["coding", "general chat"]
    assert catalog_entry.api_paths == ["chat", "responses", "messages"]
    assert catalog_entry.context_window == "32k tokens"
    assert catalog_entry.recommended_for == ["code agents"]
    assert catalog_entry.known_limits == ["not for embeddings"]
    assert catalog_entry.example_prompt == "Say hello."


def test_load_config_rejects_unknown_model_catalog_fields(sample_config_copy, write_config) -> None:
    sample_config_copy["model_catalog"] = {
        "model-a": {
            "display_name": "Model A",
            "unexpected": "field",
        }
    }
    config_path = write_config(sample_config_copy, filename="unknown-model-catalog-field.yaml")

    with pytest.raises(ConfigError, match="Extra inputs are not permitted"):
        load_config(config_path)


def test_load_config_rejects_unsupported_model_catalog_api_paths(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["model_catalog"] = {
        "model-a": {
            "display_name": "Model A",
            "api_paths": ["chat", "embeddings"],
        }
    }
    config_path = write_config(sample_config_copy, filename="unsupported-catalog-api-path.yaml")

    with pytest.raises(ConfigError, match="api_paths may only include supported gateway paths"):
        load_config(config_path)


@pytest.mark.parametrize("hosted_on", ["http://10.0.0.1:8000", "10.0.0.1"])
def test_load_config_rejects_model_catalog_hosted_on_urls_or_ips(
    sample_config_copy,
    write_config,
    hosted_on,
) -> None:
    sample_config_copy["model_catalog"] = {
        "model-a": {
            "display_name": "Model A",
            "hosted_on": hosted_on,
        }
    }
    config_path = write_config(sample_config_copy, filename="unsafe-catalog-hosted-on.yaml")

    with pytest.raises(ConfigError, match="hosted_on must be an abstract location description"):
        load_config(config_path)


def test_load_config_rejects_missing_upstream_authorization_env(
    monkeypatch,
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["upstreams"][0]["authorization_from_env"] = "UPSTREAM_MODEL_A_TOKEN"
    monkeypatch.delenv("UPSTREAM_MODEL_A_TOKEN", raising=False)
    config_path = write_config(sample_config_copy, filename="missing-upstream-auth-env.yaml")

    with pytest.raises(
        ConfigError,
        match="authorization_from_env 'UPSTREAM_MODEL_A_TOKEN' is not set",
    ):
        load_config(config_path)


def test_load_config_rejects_empty_upstream_authorization_env(
    monkeypatch,
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["upstreams"][0]["authorization_from_env"] = "UPSTREAM_MODEL_A_TOKEN"
    monkeypatch.setenv("UPSTREAM_MODEL_A_TOKEN", "   ")
    config_path = write_config(sample_config_copy, filename="empty-upstream-auth-env.yaml")

    with pytest.raises(
        ConfigError,
        match="authorization_from_env 'UPSTREAM_MODEL_A_TOKEN' is empty",
    ):
        load_config(config_path)


def test_load_config_raises_for_missing_file(tmp_path) -> None:
    missing_path = tmp_path / "missing.yaml"

    with pytest.raises(ConfigError, match="configuration file not found"):
        load_config(missing_path)


def test_load_config_rejects_duplicate_upstream_names(sample_config_copy, write_config) -> None:
    sample_config_copy["upstreams"][1]["name"] = "gpu-a"
    config_path = write_config(sample_config_copy, filename="duplicate-upstreams.yaml")

    with pytest.raises(ConfigError, match="upstream names must be unique"):
        load_config(config_path)


def test_load_config_rejects_duplicate_api_keys_without_printing_the_key(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"]["api_keys"] = ["gw-secret-shared"]
    sample_config_copy["departments"]["dept-b"]["api_keys"] = ["gw-secret-shared"]
    config_path = write_config(sample_config_copy, filename="duplicate-api-keys.yaml")

    with pytest.raises(
        ConfigError,
        match="an api key is assigned to more than one department: 'dept-a' and 'dept-b'",
    ) as exc_info:
        load_config(config_path)

    assert "gw-secret-shared" not in "".join(traceback.format_exception(exc_info.value))


def test_load_config_rejects_api_key_repeated_within_a_department_without_printing_it(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"]["api_keys"] = ["gw-secret-a", "gw-secret-a"]
    config_path = write_config(sample_config_copy, filename="repeated-api-key.yaml")

    with pytest.raises(
        ConfigError,
        match="department 'dept-a' lists the same api key more than once",
    ) as exc_info:
        load_config(config_path)

    assert "gw-secret-a" not in "".join(traceback.format_exception(exc_info.value))


def test_load_config_rejects_department_with_both_inline_and_env_api_keys(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"]["api_keys_from_env"] = "DEPT_A_KEYS"
    config_path = write_config(sample_config_copy, filename="both-api-key-sources.yaml")

    with pytest.raises(ConfigError, match="exactly one of api_keys or api_keys_from_env"):
        load_config(config_path)


def test_load_config_rejects_missing_department_api_keys_env(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"] = {"api_keys_from_env": "DEPT_A_KEYS"}
    config_path = write_config(sample_config_copy, filename="missing-api-keys-env.yaml")

    with pytest.raises(ConfigError, match="api_keys_from_env 'DEPT_A_KEYS' is not set"):
        load_config(config_path)


def test_load_config_rejects_empty_department_api_keys_env(
    monkeypatch,
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"] = {"api_keys_from_env": "DEPT_A_KEYS"}
    monkeypatch.setenv("DEPT_A_KEYS", "   ")
    config_path = write_config(sample_config_copy, filename="empty-api-keys-env.yaml")

    with pytest.raises(ConfigError, match="api_keys_from_env 'DEPT_A_KEYS' is empty"):
        load_config(config_path)


@pytest.mark.parametrize(
    ("mutation_path", "mutation_value"),
    [
        (("server", "extra_field"), "unexpected"),
        (("timeouts", "extra_field"), 123),
        (("health", "extra_field"), True),
        (("routing", "extra_field"), "unexpected"),
        (("security", "extra_field"), True),
        (("upstreams", 0, "extra_field"), "unexpected"),
        (("departments", "dept-a", "extra_field"), "unexpected"),
    ],
)
def test_load_config_rejects_unknown_nested_fields(
    sample_config_copy,
    write_config,
    mutation_path,
    mutation_value,
) -> None:
    target = sample_config_copy
    for key in mutation_path[:-1]:
        target = target[key]
    target[mutation_path[-1]] = mutation_value

    config_path = write_config(sample_config_copy, filename="unknown-nested-field.yaml")

    with pytest.raises(ConfigError, match="Extra inputs are not permitted"):
        load_config(config_path)


def test_load_config_accepts_authorization_by_department(
    platform_config_dict,
    write_config,
) -> None:
    config = load_config(write_config(platform_config_dict, filename="platform.yaml"))

    platform_upstream = config.upstreams[0]
    assert platform_upstream.authorization_by_department == {
        "project-a": "PLATFORM_KEY_PROJECT_A",
        "project-b": "PLATFORM_KEY_PROJECT_B",
    }
    assert platform_upstream.authorization_token is None
    assert config.upstreams[1].authorization_by_department is None


def test_load_config_allows_general_upstreams_to_share_models_next_to_platform_upstream(
    platform_config_dict,
    write_config,
) -> None:
    platform_config_dict["upstreams"] += [
        {"name": "gpu-a", "base_url": "http://10.0.0.1:8000", "models": ["shared-model"]},
        {"name": "gpu-b", "base_url": "http://10.0.0.2:8000", "models": ["shared-model"]},
    ]

    config = load_config(write_config(platform_config_dict, filename="platform-plus-shared.yaml"))

    assert config.model_names == ["platform-model", "self-hosted-model", "shared-model"]


def _remove_department_from_mapping(config, monkeypatch) -> None:
    del config["upstreams"][0]["authorization_by_department"]["project-b"]


def _add_unknown_department_to_mapping(config, monkeypatch) -> None:
    monkeypatch.setenv("PLATFORM_KEY_PROJECT_X", "platform-secret-project-x")
    config["upstreams"][0]["authorization_by_department"]["project-x"] = "PLATFORM_KEY_PROJECT_X"


def _unset_platform_key_env(config, monkeypatch) -> None:
    monkeypatch.delenv("PLATFORM_KEY_PROJECT_B")


def _blank_platform_key_env(config, monkeypatch) -> None:
    monkeypatch.setenv("PLATFORM_KEY_PROJECT_B", "   ")


def _allow_unknown_api_keys(config, monkeypatch) -> None:
    config["security"]["reject_unknown_api_keys"] = False


def _omit_security_section(config, monkeypatch) -> None:
    del config["security"]


def _share_platform_model_with_self_hosted(config, monkeypatch) -> None:
    config["upstreams"][1]["models"].append("platform-model")


def _share_platform_model_with_second_platform(config, monkeypatch) -> None:
    second_platform = dict(config["upstreams"][0], name="platform-2", base_url="https://p2.example.com")
    config["upstreams"].append(second_platform)


@pytest.mark.parametrize(
    ("mutate", "expected_error"),
    [
        (
            _remove_department_from_mapping,
            "upstream 'platform' authorization_by_department is missing department 'project-b'",
        ),
        (
            _add_unknown_department_to_mapping,
            "upstream 'platform' authorization_by_department references unknown department "
            "'project-x'",
        ),
        (
            _unset_platform_key_env,
            "upstream 'platform' authorization_by_department env 'PLATFORM_KEY_PROJECT_B' "
            "for department 'project-b' is not set",
        ),
        (
            _blank_platform_key_env,
            "upstream 'platform' authorization_by_department env 'PLATFORM_KEY_PROJECT_B' "
            "for department 'project-b' is empty",
        ),
        (
            _allow_unknown_api_keys,
            "upstream 'platform' declares authorization_by_department, which requires "
            "security.reject_unknown_api_keys=true",
        ),
        (
            _omit_security_section,
            "upstream 'platform' declares authorization_by_department, which requires "
            "security.reject_unknown_api_keys=true",
        ),
        (
            _share_platform_model_with_self_hosted,
            "model 'platform-model' of upstream 'platform' is also served by upstream "
            "'self-hosted'",
        ),
        (
            _share_platform_model_with_second_platform,
            "model 'platform-model' of upstream 'platform' is also served by upstream "
            "'platform-2'",
        ),
    ],
    ids=[
        "missing-department",
        "unknown-department",
        "env-not-set",
        "env-empty",
        "unknown-keys-allowed",
        "security-omitted",
        "model-shared-with-general-upstream",
        "model-shared-with-platform-upstream",
    ],
)
def test_load_config_rejects_invalid_authorization_by_department_without_leaking_keys(
    monkeypatch,
    platform_config_dict,
    write_config,
    mutate,
    expected_error,
) -> None:
    from conftest import PLATFORM_SECRET_MARKER

    mutate(platform_config_dict, monkeypatch)
    config_path = write_config(platform_config_dict, filename="bad-platform.yaml")

    with pytest.raises(ConfigError, match=re.escape(expected_error)) as exc_info:
        load_config(config_path)

    printed_error = "".join(traceback.format_exception(exc_info.value))
    assert PLATFORM_SECRET_MARKER not in printed_error


def test_load_config_errors_do_not_echo_inline_api_keys(
    sample_config_copy,
    write_config,
) -> None:
    sample_config_copy["departments"]["dept-a"]["api_keys"] = ["gw-secret-inline-key"]
    sample_config_copy["upstreams"][1]["name"] = "gpu-a"
    config_path = write_config(sample_config_copy, filename="duplicate-upstreams-inline.yaml")

    with pytest.raises(ConfigError, match="upstream names must be unique") as exc_info:
        load_config(config_path)

    printed_error = "".join(traceback.format_exception(exc_info.value))
    assert "gw-secret-inline-key" not in printed_error
