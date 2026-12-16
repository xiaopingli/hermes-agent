"""CLI startup banner names the compression threshold that is in force.

The compressor fires on ``threshold_tokens``. A token cap, a ``max_tokens``
output reservation, or the 64K minimum can move that trigger off the
configured ratio. The banner and the compressor's own non-quiet logs must
report the trigger as a percentage of the context window, the same ``.0f``
ratio as ACP ``/context``. A plugin engine that leaves its window at 0 prints
0% and must not raise.
"""

from __future__ import annotations

import contextlib
import io
import logging
from types import SimpleNamespace

import pytest

from agent.agent_init import (
    _emit_compression_summary,
    _enforce_minimum_context,
    _parse_compression_config,
)
from agent.context_compressor import ContextCompressor
from agent.context_engine import ContextEngine

_MODEL = "qwen3.8:27b-q8_0-128k"
_WINDOW = 131_072


def _startup_banner(compression: dict, window: int, max_tokens: int | None):
    """Real config parse, real compressor, then the real startup banner."""
    agent = SimpleNamespace(
        model=_MODEL,
        provider="custom",
        base_url="http://127.0.0.1:9/v1",
        api_key="",
        api_mode="chat_completions",
        quiet_mode=False,
        max_tokens=max_tokens,
    )
    cs = _parse_compression_config(agent, {"compression": compression})
    agent.context_compressor = ContextCompressor(
        model=agent.model,
        threshold_percent=cs.threshold,
        protect_first_n=cs.protect_first,
        protect_last_n=cs.protect_last,
        summary_target_ratio=cs.target_ratio,
        quiet_mode=True,
        base_url=agent.base_url,
        config_context_length=window,
        provider=agent.provider,
        api_mode=agent.api_mode,
        max_tokens=max_tokens,
        model_thresholds=cs.model_thresholds,
        threshold_tokens_cap=cs.threshold_tokens,
        tail_mode=cs.tail_mode,
    )
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _emit_compression_summary(agent, cs)
    line = next(row for row in buf.getvalue().splitlines() if "compress at" in row)
    return line, agent.context_compressor


# compression, window, max_tokens, literal expected percent, cap note shown
_CASES = [
    ({"threshold": 0.75}, _WINDOW, None, "75", False),
    ({"threshold": 0.75, "threshold_tokens": 90_000}, _WINDOW, None, "69", True),
    ({"threshold": 0.75}, _WINDOW, 32_768, "56", False),
    ({"threshold": 0.75}, 65_536, None, "85", False),
    ({"threshold": 0.05}, 1_000_000, None, "6", False),
]


@pytest.mark.parametrize(
    ("compression", "window", "max_tokens", "percent", "cap_note"),
    _CASES,
    ids=(
        "config-threshold-only",
        "cap-binds",
        "max-tokens-reservation",
        "64k-minimum-small-window",
        "64k-minimum-large-window",
    ),
)
def test_startup_banner_reports_the_threshold_in_force(
    compression, window, max_tokens, percent, cap_note,
):
    line, compressor = _startup_banner(compression, window, max_tokens)
    trigger = compressor.threshold_tokens
    assert compressor.should_compress(trigger - 1) is False
    assert compressor.should_compress(trigger) is True
    assert f"compress at {percent}% = {trigger:,}" in line
    if cap_note:
        cap = compression["threshold_tokens"]
        assert f"(capped at {cap:,} tokens)" in line
    else:
        assert "capped at" not in line


@pytest.mark.parametrize(
    ("compression", "window", "max_tokens", "percent", "cap_note"),
    _CASES,
    ids=(
        "config-threshold-only",
        "cap-binds",
        "max-tokens-reservation",
        "64k-minimum-small-window",
        "64k-minimum-large-window",
    ),
)
def test_compressor_logs_report_the_threshold_in_force(
    compression, window, max_tokens, percent, cap_note, caplog,
):
    cs = _parse_compression_config(
        SimpleNamespace(model=_MODEL, provider="custom"), {"compression": compression},
    )
    with caplog.at_level(logging.INFO, logger="agent.context_compressor"):
        cc = ContextCompressor(
            model=_MODEL,
            threshold_percent=cs.threshold,
            quiet_mode=False,
            base_url="http://127.0.0.1:9/v1",
            config_context_length=window,
            provider="custom",
            max_tokens=max_tokens,
            threshold_tokens_cap=cs.threshold_tokens,
        )
        trigger = cc.threshold_tokens
        cc._log_compression_start(trigger, 1, 2, 1, 1)
    assert f"threshold={trigger} ({percent}%)" in caplog.text
    assert f"({percent}% = {trigger})" in caplog.text


def test_zero_window_plugin_engine_banner_prints_zero_and_does_not_crash():
    """A plugin engine that keeps context_length at 0 prints 0% and does not raise."""

    class _ZeroWindowEngine(ContextEngine):
        @property
        def name(self) -> str:
            return "zero-window"

        def update_from_response(self, usage):
            return None

        def should_compress(self, prompt_tokens=None):
            return False

        def compress(
            self, messages, current_tokens=None, focus_topic=None, force=False, memory_context="",
        ):
            return messages

        def update_model(
            self, model, context_length, base_url="", api_key="", provider="", api_mode="",
        ):
            return None

    engine = _ZeroWindowEngine()
    engine.update_model(model=_MODEL, context_length=_WINDOW)
    assert engine.context_length == 0
    agent = SimpleNamespace(
        model=_MODEL,
        provider="custom",
        base_url="http://127.0.0.1:9/v1",
        quiet_mode=False,
        context_compressor=engine,
        _compression_threshold_autoraised=None,
        _ollama_num_ctx=0,
        _config_context_length=0,
    )
    cs = _parse_compression_config(
        SimpleNamespace(model=_MODEL, provider="custom"),
        {"compression": {"threshold": 0.75}},
    )
    _enforce_minimum_context(agent)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _emit_compression_summary(agent, cs)
    text = buf.getvalue()
    assert "compress at 0% = 0" in text
    assert "Context limit: 0 tokens" in text
