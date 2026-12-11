"""Regression: rollback paths must persist the same history they return.

Carries forward #4564. On length / incomplete-scratchpad exits Hermes used to
return the rolled-back message list to the caller while persisting the
pre-rollback list, leaving session resume/search out of sync with the turn
result.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from agent.turn_truncation import _Trunc
from tests.agent.test_run_agent import _mock_response
from tests.agent import test_run_agent as _base

agent = _base.agent


class TestRollbackPersistHistory:
    def _setup_agent(self, agent):
        agent._cached_system_prompt = "You are helpful."
        agent._use_prompt_caching = False
        agent.compression_enabled = False
        agent.save_trajectories = False

    def test_length_rollback_persists_same_history_as_returned(self, agent):
        """TruncationState.end_turn must persist result_messages when provided.

        recover_from_truncation's terminal rollback branch passes the rolled-back
        list as result_messages while self.messages still holds the pre-rollback
        transcript; both sides of the exit must agree.
        """
        full = [
            {"role": "user", "content": "old question"},
            {"role": "assistant", "content": "old answer"},
            {"role": "user", "content": "new question"},
            {"role": "assistant", "content": "Partial answer"},
        ]
        rolled_back = agent._get_messages_up_to_last_assistant(full)
        assert rolled_back != full

        persisted = {}

        def _capture_persist(messages, conversation_history=None):
            persisted["messages"] = copy.deepcopy(messages)

        agent_mock = MagicMock()
        agent_mock._cleanup_task_resources = MagicMock()
        agent_mock._persist_session = _capture_persist

        st = _Trunc(
            agent=agent_mock,
            response=SimpleNamespace(),
            finish_reason="length",
            conversation_history=None,
            api_call_count=1,
            effective_task_id="t1",
            current_turn_user_idx=2,
            messages=full,
            length_continue_retries=0,
            truncated_response_parts=[],
            truncated_tool_call_retries=0,
            retry_count=0,
            compression_attempts=0,
        )
        verdict = st.end_turn("truncated", result_messages=rolled_back)

        assert verdict.action == "return"
        assert verdict.result is not None
        assert "messages" in persisted
        assert persisted["messages"] == verdict.result["messages"]
        assert persisted["messages"] == rolled_back

    def test_incomplete_scratchpad_rollback_persists_same_history_as_returned(self, agent):
        """Scratchpad max-retry exit: persist list must equal result['messages']."""
        self._setup_agent(agent)
        bad = "<REASONING_SCRATCHPAD>unfinished"
        agent.client.chat.completions.create.side_effect = [
            _mock_response(content=bad, finish_reason="stop"),
            _mock_response(content=bad, finish_reason="stop"),
            _mock_response(content=bad, finish_reason="stop"),
        ]

        persisted = {}

        def _capture_persist(messages, conversation_history=None):
            persisted["messages"] = copy.deepcopy(messages)
            persisted["conversation_history"] = copy.deepcopy(conversation_history)

        history = [
            {"role": "user", "content": "old question"},
            {"role": "assistant", "content": "old answer"},
        ]

        with (
            patch.object(agent, "_persist_session", side_effect=_capture_persist),
            patch.object(agent, "_save_trajectory"),
            patch.object(agent, "_cleanup_task_resources"),
        ):
            result = agent.run_conversation("new question", conversation_history=history)

        assert result.get("error") == "Incomplete REASONING_SCRATCHPAD after 2 retries"
        assert "messages" in persisted
        assert persisted["messages"] == result["messages"]
