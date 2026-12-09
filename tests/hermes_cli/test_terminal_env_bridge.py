"""Unit tests for the unified typed terminal config -> env surface (#151791 Step 2)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from hermes_cli import terminal_env as hc_terminal_env
from hermes_cli.config import (
    TERMINAL_CONFIG_ENV_MAP,
    ResolvedTerminalEnv,
    apply_terminal_config_to_env,
    resolve_terminal_env,
)


def test_resolve_terminal_env_is_pure_and_tracks_provenance(monkeypatch):
    """Explicit raw config > base_env > default, with per-key source tracking and no os.environ mutation."""
    monkeypatch.setenv("TERMINAL_ENV", "ambient-must-not-be-read")
    before = dict(os.environ)

    res = resolve_terminal_env(
        raw_terminal={"timeout": 90, "modal_mode": "remote", "temp_dir": "/tmp/custom"},
        default_terminal={"backend": "local", "timeout": 180, "docker_image": "default/img:1"},
        base_env={"TERMINAL_ENV": "docker", "TERMINAL_TIMEOUT": "60"},
        should_override=True,
    )

    assert isinstance(res, ResolvedTerminalEnv)
    assert dict(os.environ) == before  # pure: zero os.environ side effects
    assert res.backend == "docker"
    assert res.values["TERMINAL_ENV"] == "docker"
    assert res.sources["TERMINAL_ENV"] == "env"
    assert res.values["TERMINAL_TIMEOUT"] == "90"
    assert res.sources["TERMINAL_TIMEOUT"] == "config"
    assert res.values["TERMINAL_MODAL_MODE"] == "remote"
    assert res.values["TERMINAL_TEMP_DIR"] == "/tmp/custom"
    assert res.values["TERMINAL_DOCKER_IMAGE"] == "default/img:1"
    assert res.sources["TERMINAL_DOCKER_IMAGE"] == "default"
    assert res.docker_image_pinned is False


def test_yaml_null_is_skipped_not_serialized_as_none_string():
    """YAML ``null`` must not write the literal string ``"None"`` into TERMINAL_*."""
    res = resolve_terminal_env(
        raw_terminal={"docker_image": None, "timeout": None},
        default_terminal={"docker_image": "default/img:1"},
        base_env={"TERMINAL_TIMEOUT": "120"},
        should_override=True,
    )
    assert res.values["TERMINAL_DOCKER_IMAGE"] == "default/img:1"
    assert res.sources["TERMINAL_DOCKER_IMAGE"] == "default"
    assert res.values["TERMINAL_TIMEOUT"] == "120"
    assert res.sources["TERMINAL_TIMEOUT"] == "env"


def test_falsy_explicit_values_override_env_and_defaults():
    """Explicit False, 0, [], {} in raw config must override env/default (presence, not truthiness)."""
    res = resolve_terminal_env(
        raw_terminal={
            "container_persistent": False,
            "persistent_shell": False,
            "timeout": 0,
            "docker_volumes": [],
            "docker_env": {},
        },
        default_terminal={"container_persistent": True, "timeout": 180},
        base_env={
            "TERMINAL_CONTAINER_PERSISTENT": "true",
            "TERMINAL_TIMEOUT": "60",
            "TERMINAL_DOCKER_VOLUMES": '["/a:/b"]',
        },
        should_override=True,
    )
    assert res.values["TERMINAL_CONTAINER_PERSISTENT"] == "False"
    assert res.sources["TERMINAL_CONTAINER_PERSISTENT"] == "config"
    assert res.values["TERMINAL_PERSISTENT_SHELL"] == "False"
    assert res.values["TERMINAL_TIMEOUT"] == "0"
    assert res.values["TERMINAL_DOCKER_VOLUMES"] == "[]"
    assert res.values["TERMINAL_DOCKER_ENV"] == "{}"


def test_classic_cli_partial_terminal_config_preserves_exported_terminal_env(monkeypatch):
    """Regression for #100949: a partial terminal: section must not synthesize local over TERMINAL_ENV."""
    from hermes_cli.cli_config_load import _mirror_config_to_env

    monkeypatch.setenv("TERMINAL_ENV", "docker")
    monkeypatch.delenv("TERMINAL_TIMEOUT", raising=False)
    config = {"terminal": {"backend": "local", "timeout": 240, "cwd": "."}}
    user = {"terminal": {"timeout": 240}}

    _mirror_config_to_env(config, user, True)

    assert os.environ["TERMINAL_ENV"] == "docker"
    assert os.environ["TERMINAL_TIMEOUT"] == "240"
    assert config["terminal"]["backend"] == "docker"
    assert config["terminal"]["env_type"] == "docker"


def test_gateway_bridge_preserves_env_for_unset_keys_and_sets_pin(monkeypatch):
    """Gateway bridge uses the unified resolver: explicit keys win, unset keys keep env, pin is tracked."""
    from gateway.run import _bridge_config_to_env

    monkeypatch.setenv("TERMINAL_ENV", "ssh")
    monkeypatch.setenv("TERMINAL_DOCKER_IMAGE", "user/img:9")
    monkeypatch.delenv("TERMINAL_DOCKER_IMAGE_PINNED", raising=False)
    monkeypatch.delenv("TERMINAL_MODAL_MODE", raising=False)

    _bridge_config_to_env({"terminal": {"timeout": 300, "modal_mode": "remote", "cwd": "~/work"}})

    assert os.environ["TERMINAL_ENV"] == "ssh"
    assert os.environ["TERMINAL_TIMEOUT"] == "300"
    assert os.environ["TERMINAL_MODAL_MODE"] == "remote"
    assert os.environ["TERMINAL_CWD"] == "~/work"  # SSH remote tilde preserved
    assert os.environ["TERMINAL_DOCKER_IMAGE"] == "user/img:9"
    assert os.environ["TERMINAL_DOCKER_IMAGE_PINNED"] == "1"


def test_legacy_env_type_alias_normalized_and_warns_once(monkeypatch, caplog):
    monkeypatch.setattr(hc_terminal_env, "_WARNED_LEGACY_TERMINAL_KEYS", set())
    with caplog.at_level(logging.WARNING, logger="hermes_cli.terminal_env"):
        env: dict[str, str] = {}
        apply_terminal_config_to_env(env=env, raw_terminal={"env_type": "docker"}, default_terminal={}, override=True)
        apply_terminal_config_to_env(env=env, raw_terminal={"env_type": "docker"}, default_terminal={}, override=True)

    assert env["TERMINAL_ENV"] == "docker"
    warnings = [r.message for r in caplog.records if "terminal.env_type" in r.message]
    assert len(warnings) == 1

    # Canonical `backend` wins when both `backend` and `env_type` are present.
    res = resolve_terminal_env(raw_terminal={"backend": "ssh", "env_type": "docker"})
    assert res.backend == "ssh"
    assert res.values["TERMINAL_ENV"] == "ssh"


def test_legacy_sudo_password_fallback_preserves_users_while_dotenv_wins(monkeypatch, caplog):
    """terminal.sudo_password is not in TERMINAL_CONFIG_ENV_MAP, but legacy configs keep working."""
    assert "sudo_password" not in TERMINAL_CONFIG_ENV_MAP
    monkeypatch.setattr(hc_terminal_env, "_WARNED_LEGACY_TERMINAL_KEYS", set())

    # 1. Legacy plaintext password works when SUDO_PASSWORD unset, with one-time migration warning.
    with caplog.at_level(logging.WARNING, logger="hermes_cli.terminal_env"):
        env1: dict[str, str] = {}
        apply_terminal_config_to_env(env=env1, raw_terminal={"sudo_password": "legacy-pw"}, default_terminal={}, override=True)
        env2: dict[str, str] = {}
        apply_terminal_config_to_env(env=env2, raw_terminal={"sudo_password": "legacy-pw"}, default_terminal={}, override=True)
    assert env1["SUDO_PASSWORD"] == "legacy-pw"
    assert env2["SUDO_PASSWORD"] == "legacy-pw"
    warnings = [r.message for r in caplog.records if "terminal.sudo_password" in r.message]
    assert len(warnings) == 1
    assert ".env" in warnings[0]

    # 2. Explicit empty string "" suppresses interactive prompt without plaintext warning.
    monkeypatch.setattr(hc_terminal_env, "_WARNED_LEGACY_TERMINAL_KEYS", set())
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="hermes_cli.terminal_env"):
        env_empty: dict[str, str] = {}
        apply_terminal_config_to_env(env=env_empty, raw_terminal={"sudo_password": ""}, default_terminal={}, override=True)
    assert env_empty["SUDO_PASSWORD"] == ""
    assert not [r for r in caplog.records if "terminal.sudo_password" in r.message]

    # 3. .env / process SUDO_PASSWORD always wins over legacy config.yaml sudo_password.
    env_preset = {"SUDO_PASSWORD": "from-dotenv"}
    apply_terminal_config_to_env(env=env_preset, raw_terminal={"sudo_password": "from-config"}, default_terminal={}, override=True)
    assert env_preset["SUDO_PASSWORD"] == "from-dotenv"


def test_terminal_scope_inherits_env_type_and_ssh_tilde_parity():
    from terminal_backends.terminal_scope import _apply_terminal_mapping

    scope: dict[str, str] = {}
    _apply_terminal_mapping(scope, {"env_type": "ssh", "cwd": "~/remote-proj"})
    assert scope["TERMINAL_ENV"] == "ssh"
    assert scope["TERMINAL_CWD"] == "~/remote-proj"


def test_env_example_has_no_uncommented_terminal_settings():
    """Fresh installs copying .env.example must not seed active non-secret TERMINAL_* overrides."""
    env_example = Path(__file__).resolve().parents[2] / ".env.example"
    active_terminal_lines = [
        line.strip()
        for line in env_example.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#") and line.lstrip().startswith("TERMINAL_")
    ]
    assert active_terminal_lines == []
