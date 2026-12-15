"""Model profiles and per-agent aliases from ``config/llm.yaml`` (spec §15.2).

Model IDs and quotas are never written in code or YAML: they are ``${VAR}`` references to ``.env``.
Agents ask for an *alias* (``planner``, ``writer``…); the alias names model *profiles*
(``large``, ``fallback_1``…), and each profile binds one model ID to its quota, price and the
request parameters that model rejects or names differently.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config_files import ConfigError, load_yaml_config

# Keys in `defaults` that are call settings rather than model parameters.
_NON_PARAM_DEFAULTS = {"timeout_s", "structured"}


class AliasDisabled(Exception):
    """The alias is switched off by an admin override."""


class ModelProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    id: str = Field(min_length=1)
    local: bool = False
    timeout_s: float | None = None
    quota: dict[str, int] = Field(default_factory=dict)
    price_usd_per_mtok: dict[str, float] = Field(default_factory=dict)
    max_context_tokens: int | None = None
    batch_shrink: float | None = None
    drop_params: list[str] = Field(default_factory=list)
    rename_params: dict[str, str] = Field(default_factory=dict)

    def adapt_params(self, params: dict[str, Any]) -> dict[str, Any]:
        """The alias params in the form this model accepts (e.g. GPT-5: no temperature)."""
        return {
            self.rename_params.get(k, k): v for k, v in params.items() if k not in self.drop_params
        }


class AliasConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    primary: str
    fallbacks: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    timeout_s: float | None = None


class LlmConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int
    defaults: dict[str, Any] = Field(default_factory=dict)
    models: dict[str, ModelProfile]
    aliases: dict[str, AliasConfig]

    @model_validator(mode="after")
    def _aliases_name_known_profiles(self) -> "LlmConfig":
        for alias in self.aliases.values():
            for profile in [alias.primary, *alias.fallbacks]:
                if profile not in self.models:
                    raise ValueError(f"alias {alias.name!r} names unknown profile {profile!r}")
        return self


class AliasOverride(BaseModel):
    """Admin override (table ``llm_alias_overrides``, P9): profile names only, never raw IDs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    primary: str | None = None
    fallbacks: list[str] | None = None
    enabled: bool = True


@dataclass(frozen=True)
class ResolvedAlias:
    alias: str
    chain: tuple[ModelProfile, ...]
    params: dict[str, Any]
    timeout_s: float

    def timeout_for(self, profile: ModelProfile) -> float:
        """A profile's own timeout (e.g. a slower fallback) wins over the alias timeout."""
        return profile.timeout_s if profile.timeout_s is not None else self.timeout_s


def load_llm_config(path: Path, env: Mapping[str, str]) -> LlmConfig:
    raw = load_yaml_config(path, env)
    try:
        for section in ("models", "aliases"):
            for name, entry in (raw.get(section) or {}).items():
                entry["name"] = name
        return LlmConfig.model_validate(raw)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ConfigError(f"{path}: invalid LLM config: {exc}") from exc


def resolve_alias(
    config: LlmConfig, alias: str, overrides: Mapping[str, AliasOverride] | None = None
) -> ResolvedAlias:
    if alias not in config.aliases:
        raise KeyError(f"unknown LLM alias {alias!r}")
    base = config.aliases[alias]
    override = (overrides or {}).get(alias)
    if override is not None and not override.enabled:
        raise AliasDisabled(alias)
    primary = override.primary if override and override.primary else base.primary
    fallbacks = (
        override.fallbacks if override and override.fallbacks is not None else base.fallbacks
    )
    names = [primary, *[f for f in fallbacks if f != primary]]
    unknown = [n for n in names if n not in config.models]
    if unknown:
        raise ConfigError(f"override for {alias!r} names unknown profile(s): {unknown}")
    params = {k: v for k, v in config.defaults.items() if k not in _NON_PARAM_DEFAULTS}
    params.update(base.params)
    timeout = base.timeout_s if base.timeout_s is not None else config.defaults.get("timeout_s", 60)
    return ResolvedAlias(
        alias=alias,
        chain=tuple(config.models[n] for n in names),
        params=params,
        timeout_s=float(timeout),
    )


def model_config_hash(config: LlmConfig) -> str:
    """Stable hash of alias -> profile -> model ID (+ params), stored with runs and cache."""
    resolved = {name: resolve_alias(config, name) for name in sorted(config.aliases)}
    mapping = {
        name: {
            "chain": [[p.name, p.id] for p in r.chain],
            "params": r.params,
            "timeout_s": r.timeout_s,
        }
        for name, r in resolved.items()
    }
    return hashlib.sha256(json.dumps(mapping, sort_keys=True).encode()).hexdigest()
