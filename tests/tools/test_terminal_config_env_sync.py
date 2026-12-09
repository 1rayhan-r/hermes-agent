"""Regression tests & AST ratchet for the unified terminal config -> env bridge.

All entrypoints (CLI, TUI, gateway, dashboard, ``terminal_tool``, ``hermes config set``,
and ``terminal_scope``) must share the single canonical ``TERMINAL_CONFIG_ENV_MAP`` and
``apply_terminal_config_to_env`` in ``hermes_cli/config.py`` — no second hardcoded bridge
map may drift on keys or precedence.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
_EXCLUDED_TOP_DIRS = frozenset({
    ".git", ".github", ".venv", ".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__",
    "benchmarks", "build", "desktop", "dist", "docker", "docs", "environments", "evals",
    "examples", "node_modules", "optional-skills", "scripts", "skills", "tests",
    "tinker-atropos", "ui", "venv", "website",
})


def _probe_surface(bridge_fn, keys: set[str]) -> dict[str, str]:
    """Drive *bridge_fn(mapping)* with one probe key at a time and record written ``TERMINAL_*`` vars."""
    probe = "/hermes-bridge-probe"  # absolute so cwd placeholder skip never fires
    bridged: dict[str, str] = {}
    with patch.dict(os.environ):
        for key in sorted(keys):
            for var in [v for v in os.environ if v.startswith("TERMINAL_")]:
                del os.environ[var]
            bridge_fn({key: probe})
            written = [
                v for v, val in os.environ.items()
                if v.startswith("TERMINAL_") and v != "TERMINAL_DOCKER_IMAGE_PINNED" and val == probe
            ]
            if written:
                (bridged[key],) = written
    return bridged


def test_cli_gateway_scope_and_config_set_share_canonical_terminal_map():
    """CLI, gateway, terminal_scope, and config-set must bridge the exact same canonical keys."""
    from gateway.run import _bridge_config_to_env
    from hermes_cli import config as hc_config
    from hermes_cli.cli_config_load import _mirror_config_to_env
    from terminal_backends.terminal_scope import _apply_terminal_mapping

    canonical = dict(hc_config.TERMINAL_CONFIG_ENV_MAP)
    assert "sudo_password" not in canonical, "SUDO_PASSWORD is a secret and must not live in TERMINAL_CONFIG_ENV_MAP"
    assert "env_type" not in canonical, "env_type is a legacy alias normalized in code, not a duplicate map entry"

    keys = set(canonical)

    # 1. Gateway bridge (_bridge_config_to_env)
    gw_map = _probe_surface(lambda mapping: _bridge_config_to_env({"terminal": mapping}), keys)
    assert gw_map == canonical

    # 2. Classic CLI bridge (_mirror_config_to_env) — non-local backend so cwd isn't overwritten by os.getcwd()
    def _cli_probe(mapping: dict[str, str]) -> None:
        cfg = {"terminal": {"backend": "docker", **mapping}}
        user = {"terminal": {"backend": "docker", **mapping}} if "backend" not in mapping else {"terminal": dict(mapping)}
        _mirror_config_to_env(cfg, user, True)

    cli_map = _probe_surface(_cli_probe, keys)
    assert cli_map == canonical

    # 3. Multiplex terminal_scope (_apply_terminal_mapping)
    scope_map: dict[str, str] = {}
    for key in sorted(keys):
        scope: dict[str, str] = {}
        _apply_terminal_mapping(scope, {key: "/hermes-bridge-probe"})
        written = [v for v, val in scope.items() if val == "/hermes-bridge-probe"]
        assert len(written) == 1, f"terminal_scope missed {key!r}"
        scope_map[key] = written[0]
    assert scope_map == canonical

    # 4. `hermes config set terminal.<key>` lookup
    for key, expected_var in canonical.items():
        assert hc_config.terminal_config_env_var_for_key(f"terminal.{key}") == expected_var
    assert hc_config.terminal_config_env_var_for_key("terminal.env_type") == "TERMINAL_ENV"
    assert hc_config.terminal_config_env_var_for_key("terminal.sudo_password") is None


def test_no_duplicate_terminal_env_bridge_maps_in_runtime_code():
    """AST ratchet: no runtime module outside hermes_cli/config.py may define a second
    hardcoded terminal.* -> TERMINAL_* bridge dictionary."""
    sentinel_vars = {"TERMINAL_DOCKER_IMAGE", "TERMINAL_SSH_HOST", "TERMINAL_MODAL_IMAGE"}
    allowed = {ROOT / "hermes_cli" / "terminal_env.py"}
    offenders: list[str] = []

    for entry in sorted(ROOT.iterdir()):
        if entry.name.startswith(".") or entry.name in _EXCLUDED_TOP_DIRS:
            continue
        py_files = [entry] if entry.is_file() and entry.suffix == ".py" else (
            sorted(entry.rglob("*.py")) if entry.is_dir() else []
        )
        for py in py_files:
            if py in allowed:
                continue
            if any(part in _EXCLUDED_TOP_DIRS or part.startswith(".") for part in py.relative_to(ROOT).parts[:-1]):
                continue
            source = py.read_text(encoding="utf-8", errors="ignore")
            if "TERMINAL_DOCKER_IMAGE" not in source or "TERMINAL_SSH_HOST" not in source:
                continue
            tree = ast.parse(source, filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    str_vals = {
                        v.value for v in node.values
                        if isinstance(v, ast.Constant) and isinstance(v.value, str)
                    }
                    if len(str_vals & sentinel_vars) >= 2:
                        offenders.append(f"{py.relative_to(ROOT)}:{node.lineno}")

    assert not offenders, (
        "Duplicate terminal.* -> TERMINAL_* bridge dict found outside hermes_cli/config.py: "
        f"{offenders}. Reuse hermes_cli.config.TERMINAL_CONFIG_ENV_MAP / apply_terminal_config_to_env."
    )
