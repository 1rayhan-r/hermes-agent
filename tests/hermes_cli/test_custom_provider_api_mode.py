"""Regression for #173167: custom provider entries in ``providers:`` and ``custom_providers:``
must honor ``api_mode`` (including canonical aliases) when resolving ``ProviderDef.transport``,
rather than silently ignoring ``api_mode`` and defaulting to ``openai_chat``.
"""

from __future__ import annotations

import pytest

from hermes_cli.providers import (
    TRANSPORT_TO_API_MODE,
    resolve_custom_provider,
    resolve_provider_full,
    resolve_user_provider,
)


@pytest.mark.parametrize(
    ("api_mode", "expected_transport", "expected_wire"),
    [
        ("codex_responses", "codex_responses", "codex_responses"),
        ("openai_responses", "codex_responses", "codex_responses"),
        ("responses", "codex_responses", "codex_responses"),
        ("anthropic_messages", "anthropic_messages", "anthropic_messages"),
        ("anthropic", "anthropic_messages", "anthropic_messages"),
        ("chat_completions", "openai_chat", "chat_completions"),
        ("bedrock_converse", "bedrock_converse", "bedrock_converse"),
        ("auto", "openai_chat", "chat_completions"),
    ],
)
def test_resolve_user_provider_honors_api_mode(api_mode, expected_transport, expected_wire):
    """``providers.<name>.api_mode`` sets ``ProviderDef.transport`` and maps to the expected wire."""
    user_providers = {
        "gpt120": {
            "base_url": "http://192.168.3.115:8001/v1",
            "model": "gpt-oss-120b",
            "key_env": "HERMES_PROVIDER_GPT120_API_KEY",
            "api_mode": api_mode,
        }
    }
    pdef = resolve_user_provider("gpt120", user_providers)
    assert pdef is not None
    assert pdef.transport == expected_transport
    assert TRANSPORT_TO_API_MODE[pdef.transport] == expected_wire

    full = resolve_provider_full("gpt120", user_providers=user_providers)
    assert full is not None
    assert full.transport == expected_transport


def test_resolve_user_provider_api_mode_precedence_and_transport_fallback():
    """``api_mode`` takes precedence over ``transport``; ``transport`` still works as fallback."""
    both = {
        "gpt120": {
            "base_url": "http://192.168.3.115:8001/v1",
            "api_mode": "codex_responses",
            "transport": "openai_chat",
        }
    }
    pdef_both = resolve_user_provider("gpt120", both)
    assert pdef_both is not None
    assert pdef_both.transport == "codex_responses"

    transport_only = {
        "gpt120": {
            "base_url": "http://192.168.3.115:8001/v1",
            "api_mode": "   ",
            "transport": "codex_responses",
        }
    }
    pdef_transport = resolve_user_provider("gpt120", transport_only)
    assert pdef_transport is not None
    assert pdef_transport.transport == "codex_responses"


@pytest.mark.parametrize(
    ("entry_extra", "expected_transport"),
    [
        ({"api_mode": "codex_responses"}, "codex_responses"),
        ({"api_mode": "openai_responses"}, "codex_responses"),
        ({"api_mode": "anthropic_messages"}, "anthropic_messages"),
        ({"transport": "codex_responses"}, "codex_responses"),
        ({}, "openai_chat"),
    ],
)
def test_resolve_custom_provider_honors_api_mode_and_transport(entry_extra, expected_transport):
    """Legacy ``custom_providers:`` entries also propagate ``api_mode`` / ``transport``."""
    entries = [
        {
            "name": "Local vLLM",
            "base_url": "http://192.168.3.115:8001/v1",
            "key_env": "VLLM_API_KEY",
            **entry_extra,
        }
    ]
    pdef = resolve_custom_provider("custom:local-vllm", entries)
    assert pdef is not None
    assert pdef.transport == expected_transport
