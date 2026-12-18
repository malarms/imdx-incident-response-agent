"""
Centralized budget enforcement for all simulator tool calls.
Every simulator call must go through BudgetGuard.
"""
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Tuple, Optional
from datetime import datetime
from .types import ToolCallRecord


@dataclass
class BudgetGuard:
    """
    Enforces tool-call and LLM-call budgets.
    Single instance per incident, synced with AgentState at node boundaries.
    """
    max_tool_calls: int = 25
    max_llm_calls: int = 12
    tool_calls: int = 0
    llm_calls: int = 0
    tool_history: List[ToolCallRecord] = None

    def __post_init__(self):
        if self.tool_history is None:
            self.tool_history = []

    # -------------------------------------------------------------------------
    # Budget Checks (called BEFORE every simulator/llm call)
    # -------------------------------------------------------------------------

    def check_tool_budget(self, tool_name: str) -> Tuple[bool, str]:
        """Check and increment tool call counter atomically."""
        if self.tool_calls >= self.max_tool_calls:
            return False, f"TOOL_BUDGET_EXHAUSTED: {self.tool_calls}/{self.max_tool_calls}"
        self.tool_calls += 1
        return True, "ALLOWED"

    def check_llm_budget(self) -> Tuple[bool, str]:
        """Check and increment LLM call counter atomically."""
        if self.llm_calls >= self.max_llm_calls:
            return False, f"LLM_BUDGET_EXHAUSTED: {self.llm_calls}/{self.max_llm_calls}"
        self.llm_calls += 1
        return True, "ALLOWED"

    # -------------------------------------------------------------------------
    # Call Recording
    # -------------------------------------------------------------------------

    def record_call(self, tool_name: str, args: Dict[str, Any], result: Any) -> str:
        """Record a tool call with its result. Returns tool_call_id."""
        tool_call_id = f"tc_{self.tool_calls:04d}"
        record = ToolCallRecord(
            tool_call_id=tool_call_id,
            tool=tool_name,
            args=args,
            result_summary=str(result)[:200],
            timestamp=datetime.utcnow().isoformat() + "Z"
        )
        self.tool_history.append(record)
        return tool_call_id

    def record_action(self, action: str, kwargs: Dict[str, Any], result: Dict[str, Any]) -> str:
        """Record an execute() action. Returns tool_call_id."""
        tool_call_id = f"act_{self.actions_taken + 1:04d}" if hasattr(self, 'actions_taken') else f"act_{len([h for h in self.tool_history if h.tool == 'execute']) + 1:04d}"
        record = ToolCallRecord(
            tool_call_id=tool_call_id,
            tool="execute",
            args={"action": action, **kwargs},
            result_summary=str(result)[:200],
            timestamp=datetime.utcnow().isoformat() + "Z"
        )
        self.tool_history.append(record)
        return tool_call_id

    # -------------------------------------------------------------------------
    # State Sync (for LangGraph checkpointing)
    # -------------------------------------------------------------------------

    def get_state_for_checkpoint(self) -> Dict[str, Any]:
        """Serialize budget state for checkpoint."""
        return {
            "tool_calls": self.tool_calls,
            "llm_calls": self.llm_calls,
            "tool_history": [h.to_dict() for h in self.tool_history]
        }

    def restore_from_checkpoint(self, state: Dict[str, Any]):
        """Restore budget state from checkpoint - ONLY if not already ahead."""
        # Only restore if checkpoint has MORE calls (resume from further progress)
        # This prevents stale state overwriting current progress
        checkpoint_tool_calls = state.get("tool_calls", 0)
        checkpoint_llm_calls = state.get("llm_calls", 0)

        if checkpoint_tool_calls > self.tool_calls:
            self.tool_calls = checkpoint_tool_calls
        if checkpoint_llm_calls > self.llm_calls:
            self.llm_calls = checkpoint_llm_calls

        # Restore history - replace entirely from checkpoint
        self.tool_history = [ToolCallRecord.from_dict(h) for h in state.get("tool_history", [])]

    def sync_to_agent_state(self, agent_state: 'AgentState'):
        """Sync budget state to AgentState for checkpointing."""
        agent_state.tool_calls = self.tool_calls
        agent_state.llm_calls = self.llm_calls
        agent_state.tool_history = self.tool_history