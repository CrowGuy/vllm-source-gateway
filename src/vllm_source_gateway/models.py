from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

ModelStatus = Literal["online", "unavailable"]


@dataclass(frozen=True, slots=True)
class UpstreamTarget:
    name: str
    base_url: str
    models: tuple[str, ...]
    # Used for health probes, and for forwarding when there is no per-department map.
    authorization_token: str | None = None
    # department -> upstream key. When set, forwarding uses only these keys.
    department_authorization_tokens: Mapping[str, str] | None = field(
        default=None, repr=False, compare=False
    )

    def serves_model(self, model_name: str) -> bool:
        return model_name in self.models


@dataclass(frozen=True, slots=True)
class SelectedUpstream:
    model_name: str
    upstream: UpstreamTarget


@dataclass(frozen=True, slots=True)
class ModelAvailability:
    model_name: str
    total_upstream_count: int
    healthy_upstream_count: int

    @property
    def status(self) -> ModelStatus:
        if self.healthy_upstream_count > 0:
            return "online"
        return "unavailable"


@dataclass(frozen=True, slots=True)
class UpstreamHealthSnapshot:
    upstream_name: str
    healthy: bool
    last_probe_at: str | None = None
    last_success_at: str | None = None
    last_status_code: int | None = None
    last_error: str | None = None
