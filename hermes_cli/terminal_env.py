"""Unified typed mapping and precedence bridge for ``terminal.*`` -> ``TERMINAL_*`` env vars.

Single source of truth shared by CLI, TUI, gateway, dashboard, ``terminal_tool``,
``hermes config set``, and multiplex ``terminal_scope``.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Literal, Mapping, MutableMapping, Optional

logger = logging.getLogger(__name__)

# ``terminal.<key>`` -> env var read by tools.terminal_tool. Every key maps to ``TERMINAL_<KEY>``
# except ``backend`` (historically ``TERMINAL_ENV``). Non-secret settings only: ``SUDO_PASSWORD``
# belongs in ``.env`` / secret scope (legacy ``terminal.sudo_password`` has an explicit fallback).
TERMINAL_CONFIG_ENV_MAP: dict[str, str] = {
    "backend": "TERMINAL_ENV",
    **{
        key: f"TERMINAL_{key.upper()}"
        for key in (
            "modal_mode", "degraded_mode", "cwd", "temp_dir", "timeout", "lifetime_seconds",
            "docker_image", "docker_forward_env", "modal_image",
            "daytona_image", "vercel_runtime", "vercel_image", "ssh_host", "ssh_user", "ssh_port", "ssh_key",
            "container_cpu", "container_memory", "container_disk", "container_persistent",
            "docker_volumes", "docker_env", "docker_mount_cwd_to_workspace", "docker_network",
            "docker_extra_args", "docker_shm_size", "docker_run_as_host_user", "docker_snap_compat",
            "docker_persist_across_processes", "docker_shared_container_key",
            "docker_orphan_reaper", "sandbox_dir", "persistent_shell", "home_mode",
        )
    },
}

TERMINAL_CWD_PLACEHOLDERS: frozenset[str] = frozenset({".", "auto", "cwd"})
TerminalEnvSource = Literal["config", "env", "default"]
_WARNED_LEGACY_TERMINAL_KEYS: set[str] = set()


@dataclass(frozen=True)
class ResolvedTerminalEnv:
    """Typed output of :func:`resolve_terminal_env` with per-key provenance."""

    values: dict[str, str]
    sources: dict[str, TerminalEnvSource]
    backend: str
    docker_image_pinned: bool


def _warn_legacy_terminal_key_once(key: str, message: str) -> None:
    if key in _WARNED_LEGACY_TERMINAL_KEYS:
        return
    _WARNED_LEGACY_TERMINAL_KEYS.add(key)
    logger.warning(message)


def terminal_env_value(value: Any) -> str:
    """Encode a terminal config value for its ``TERMINAL_*`` env carrier."""
    return json.dumps(value) if isinstance(value, (list, dict)) else str(value)


def terminal_config_value_is_bridgeable(key: str, value: Any) -> bool:
    """Return whether a terminal config value owns its mirrored env var (skips ``None`` and cwd placeholders)."""
    if value is None:
        return False
    return not (key == "cwd" and str(value).strip() in TERMINAL_CWD_PLACEHOLDERS)


def normalize_terminal_mapping(
    mapping: Optional[Mapping[str, Any]], *, warn_legacy: bool = False,
) -> dict[str, Any]:
    """Copy known non-secret terminal keys, mapping explicit legacy ``env_type`` -> ``backend``."""
    if not isinstance(mapping, Mapping):
        return {}
    normalized = {k: v for k, v in mapping.items() if k in TERMINAL_CONFIG_ENV_MAP}
    if "env_type" in mapping:
        if warn_legacy:
            _warn_legacy_terminal_key_once(
                "env_type",
                "config.yaml: `terminal.env_type` is deprecated; rename it to `terminal.backend`.",
            )
        if "backend" not in normalized and mapping["env_type"] is not None:
            normalized["backend"] = mapping["env_type"]
    return normalized


def terminal_config_owned_env_vars(terminal_config: Any) -> set[str]:
    """Return env vars explicitly owned by a raw ``terminal`` config section."""
    normalized = normalize_terminal_mapping(terminal_config if isinstance(terminal_config, Mapping) else None)
    return {
        env_var
        for key, env_var in TERMINAL_CONFIG_ENV_MAP.items()
        if key in normalized and terminal_config_value_is_bridgeable(key, normalized[key])
    }


def terminal_config_env_var_for_key(key: str) -> Optional[str]:
    """Return the env var mirrored by a ``terminal.*`` config key."""
    if not key.startswith("terminal."):
        return None
    subkey = key[len("terminal."):]
    if subkey == "env_type":
        return TERMINAL_CONFIG_ENV_MAP["backend"]
    return TERMINAL_CONFIG_ENV_MAP.get(subkey)


def is_ssh_remote_tilde_cwd(backend: str, cwd: str) -> bool:
    """Whether the remote SSH shell must expand *cwd* itself: ``~`` expanded on the Hermes host
    would name the host/container home instead of the SSH user's."""
    return (backend or "").strip().lower() == "ssh" and (cwd == "~" or cwd.startswith("~/"))


def format_terminal_env_value(cfg_key: str, value: Any, backend: str) -> str:
    """Format one bridgeable terminal setting, expanding ``~`` on non-SSH ``cwd``."""
    if cfg_key == "cwd" and isinstance(value, str) and not is_ssh_remote_tilde_cwd(backend, value.strip()):
        value = os.path.expanduser(value)
    return terminal_env_value(value)


def _resolve_effective_backend(
    raw: Mapping[str, Any], defaults: Mapping[str, Any], env_in: Mapping[str, str], should_override: bool,
) -> str:
    raw_ok = "backend" in raw and terminal_config_value_is_bridgeable("backend", raw["backend"])
    if should_override and raw_ok:
        return str(raw["backend"])
    if "TERMINAL_ENV" in env_in:
        return str(env_in["TERMINAL_ENV"])
    if raw_ok:
        return str(raw["backend"])
    if "backend" in defaults and terminal_config_value_is_bridgeable("backend", defaults["backend"]):
        return str(defaults["backend"])
    return ""


def resolve_terminal_env(
    *,
    raw_terminal: Optional[Mapping[str, Any]] = None,
    default_terminal: Optional[Mapping[str, Any]] = None,
    base_env: Optional[Mapping[str, str]] = None,
    should_override: bool = True,
    warn_legacy: bool = False,
) -> ResolvedTerminalEnv:
    """Pure resolution of ``terminal.*`` -> ``TERMINAL_*`` with strict provenance layers.

    Precedence per key (presence-based, never truthiness):
    1. Explicit bridgeable key in *raw_terminal* (when *should_override* is True) -> ``"config"``
    2. Key already present in *base_env* -> ``"env"`` (preserved untouched)
    3. Bridgeable fallback in *default_terminal* (or *raw_terminal* when *should_override* is False) -> ``"default"``
    """
    env_in = base_env or {}
    raw = normalize_terminal_mapping(raw_terminal, warn_legacy=warn_legacy)
    defaults = normalize_terminal_mapping(default_terminal, warn_legacy=False)
    backend = _resolve_effective_backend(raw, defaults, env_in, should_override)

    values: dict[str, str] = {}
    sources: dict[str, TerminalEnvSource] = {}
    for cfg_key, env_var in TERMINAL_CONFIG_ENV_MAP.items():
        raw_ok = cfg_key in raw and terminal_config_value_is_bridgeable(cfg_key, raw[cfg_key])
        if should_override and raw_ok:
            values[env_var] = format_terminal_env_value(cfg_key, raw[cfg_key], backend)
            sources[env_var] = "config"
        elif env_var in env_in:
            values[env_var] = str(env_in[env_var])
            sources[env_var] = "env"
        elif raw_ok:
            values[env_var] = format_terminal_env_value(cfg_key, raw[cfg_key], backend)
            sources[env_var] = "default"
        elif cfg_key in defaults and terminal_config_value_is_bridgeable(cfg_key, defaults[cfg_key]):
            values[env_var] = format_terminal_env_value(cfg_key, defaults[cfg_key], backend)
            sources[env_var] = "default"

    if sources.get("TERMINAL_DOCKER_IMAGE") == "config":
        docker_image_pinned = True
    elif "TERMINAL_DOCKER_IMAGE_PINNED" in env_in:
        docker_image_pinned = env_in["TERMINAL_DOCKER_IMAGE_PINNED"] == "1"
    else:
        docker_image_pinned = "TERMINAL_DOCKER_IMAGE" in env_in

    return ResolvedTerminalEnv(
        values=values,
        sources=sources,
        backend=backend,
        docker_image_pinned=docker_image_pinned,
    )


def apply_legacy_sudo_password(
    raw_terminal: Optional[Mapping[str, Any]], target: MutableMapping[str, str],
) -> None:
    """Deprecated fallback for ``terminal.sudo_password`` in ``config.yaml``.

    ``.env`` / process ``SUDO_PASSWORD`` always wins. When unset, an explicit ``terminal.sudo_password``
    (including ``""`` to suppress interactive sudo prompts) is still honored so existing configs do not
    break, with a one-time migration warning for plaintext passwords.
    """
    if not isinstance(raw_terminal, Mapping) or "sudo_password" not in raw_terminal:
        return
    val = raw_terminal["sudo_password"]
    if val is None:
        return
    val_str = str(val)
    if val_str:
        _warn_legacy_terminal_key_once(
            "sudo_password",
            "config.yaml: `terminal.sudo_password` is deprecated; move `SUDO_PASSWORD` to "
            "`~/.hermes/.env` (or remove it to use the interactive sudo prompt).",
        )
    if "SUDO_PASSWORD" not in target:
        target["SUDO_PASSWORD"] = val_str


def apply_terminal_env(
    *,
    target: MutableMapping[str, str],
    raw_terminal: Optional[Mapping[str, Any]] = None,
    default_terminal: Optional[Mapping[str, Any]] = None,
    should_override: bool = True,
) -> ResolvedTerminalEnv:
    """Resolve and write ``TERMINAL_*`` + ``TERMINAL_DOCKER_IMAGE_PINNED`` into *target*."""
    resolved = resolve_terminal_env(
        raw_terminal=raw_terminal,
        default_terminal=default_terminal,
        base_env=target,
        should_override=should_override,
        warn_legacy=True,
    )
    target["TERMINAL_DOCKER_IMAGE_PINNED"] = "1" if resolved.docker_image_pinned else "0"
    for env_var, value in resolved.values.items():
        if resolved.sources.get(env_var) != "env":
            target[env_var] = value
    if should_override:
        apply_legacy_sudo_password(raw_terminal, target)
    return resolved
