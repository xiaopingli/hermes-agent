"""CLI startup banner names the compression threshold that is in force.

The compressor fires on ``threshold_tokens``. A token cap, a ``max_tokens``
output reservation, or the 64K minimum can move that trigger off the
configured ratio. The banner must report the trigger as a percentage of the
context window, using the same expression as ACP ``/context``.
"""

from __future__ import annotations

import contextlib
import io
from types import SimpleNamespace

import pytest

from agent.agent_init import _emit_compression_summary, _parse_compression_config
from agent.context_compressor import ContextCompressor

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


def _acp_percent(tokens: int, window: int) -> str:
    """ACP ``_cmd_context``: ``(threshold_tokens / context_length) * 100``."""
    threshold_pct = (tokens / window) * 100 if window > 0 else 0
    return f"{threshold_pct:.0f}"


# compression, window, max_tokens, percent of the window, cap note shown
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
    assert percent == _acp_percent(trigger, compressor.context_length)
    assert f"compress at {percent}% = {trigger:,}" in line
    if cap_note:
        cap = compression["threshold_tokens"]
        assert f"(capped at {cap:,} tokens)" in line
    else:
        assert "capped at" not in line
