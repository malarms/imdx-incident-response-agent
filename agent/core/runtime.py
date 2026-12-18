"""
Runtime Context - Holds the single simulator instance and shared services per incident.
This is NOT checkpointed by LangGraph. It's recreated per run but persists across nodes.
"""
import uuid
from typing import Dict, Any, Optional, Set
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scenarios.ops_sim_ext import OpsSimulator

from .budget_guard import BudgetGuard
from .evidence import EvidenceStore
from .replay import LLMRecorder, LLMReplay
from .types import AgentState, EvidenceRecord


# Global registry for runtime contexts (keyed by run_id)
_RUNTIME_REGISTRY: Dict[str, 'RuntimeContext'] = {}


class RuntimeContext:
    """
    Per-incident runtime context holding mutable state.
    Single simulator instance, shared budget guard, evidence store.
    """

    def __init__(
        self,
        scenario_name: str,
        run_id: str = None,
        replay_mode: bool = False,
        replay_file: str = None
    ):
        self.scenario_name = scenario_name
        self.run_id = run_id or str(uuid.uuid4())[:8]
        self.replay_mode = replay_mode

        # Single simulator instance - preserves _call_log, _recovered, _metric_reads
        self.simulator = OpsSimulator(scenario=scenario_name)

        # Shared services
        self.budget_guard = BudgetGuard(max_tool_calls=25, max_llm_calls=12)
        self.evidence_store = EvidenceStore()

        # Replay
        self.llm_recorder = LLMRecorder(self.run_id)
        self.llm_replay = None
        if replay_mode and replay_file:
            self.llm_replay = LLMReplay(replay_file)

        # Track services discovered from already-fetched data
        self._discovered_services: Set[str] = set()

    # -------------------------------------------------------------------------
    # Budget-Guarded Simulator Calls (THE ONLY WAY TO CALL SIMULATOR)
    # -------------------------------------------------------------------------

    def call_get_alerts(self, service: Optional[str] = None) -> tuple:
        """Budget-guarded get_alerts. Returns (result, tool_call_id) or (None, reason)."""
        allowed, reason = self.budget_guard.check_tool_budget("get_alerts")
        if not allowed:
            return None, reason
        result = self.simulator.get_alerts(service)
        tool_call_id = self.budget_guard.record_call("get_alerts", {"service": service}, result)
        return result, tool_call_id

    def call_get_metrics(self, service: str, window: str = "30m") -> tuple:
        """Budget-guarded get_metrics. Returns (result, tool_call_id) or (None, reason)."""
        allowed, reason = self.budget_guard.check_tool_budget("get_metrics")
        if not allowed:
            return None, reason
        result = self.simulator.get_metrics(service, window)
        tool_call_id = self.budget_guard.record_call("get_metrics", {"service": service, "window": window}, result)
        return result, tool_call_id

    def call_get_logs(self, service: str, level: str = "WARN", limit: int = 20) -> tuple:
        """Budget-guarded get_logs. Returns (result, tool_call_id) or (None, reason)."""
        allowed, reason = self.budget_guard.check_tool_budget("get_logs")
        if not allowed:
            return None, reason
        result = self.simulator.get_logs(service, level, limit)
        tool_call_id = self.budget_guard.record_call("get_logs", {"service": service, "level": level, "limit": limit}, result)
        return result, tool_call_id

    def call_get_deploys(self, hours_back: int = 24) -> tuple:
        """Budget-guarded get_deploys. Returns (result, tool_call_id) or (None, reason)."""
        allowed, reason = self.budget_guard.check_tool_budget("get_deploys")
        if not allowed:
            return None, reason
        result = self.simulator.get_deploys(hours_back)
        tool_call_id = self.budget_guard.record_call("get_deploys", {"hours_back": hours_back}, result)
        return result, tool_call_id

    def call_get_runbook(self, name: str) -> tuple:
        """Budget-guarded get_runbook. Returns (result, tool_call_id) or (None, reason)."""
        allowed, reason = self.budget_guard.check_tool_budget("get_runbook")
        if not allowed:
            return None, reason
        result = self.simulator.get_runbook(name)
        tool_call_id = self.budget_guard.record_call("get_runbook", {"name": name}, result)
        return result, tool_call_id

    def call_execute(self, action: str, **kwargs) -> tuple:
        """Budget-guarded execute. Returns (result, tool_call_id) or (None, reason)."""
        allowed, reason = self.budget_guard.check_tool_budget("execute")
        if not allowed:
            return None, reason
        result = self.simulator.execute(action, **kwargs)
        tool_call_id = self.budget_guard.record_action(action, kwargs, result)
        return result, tool_call_id

    # -------------------------------------------------------------------------
    # Service Discovery (uses already-fetched data)
    # -------------------------------------------------------------------------

    def discover_services(self) -> Set[str]:
        """
        Discover services from known inventory + already-fetched alerts/deploys.
        Does NOT make new simulator calls.
        """
        services = {"gateway", "api", "worker", "db", "storage"}  # Known baseline
        # Add services from alerts already fetched (stored in agent state)
        # Add services from deploys already fetched
        # Handle case where _discovered_services might be a list (from old checkpoints)
        if not isinstance(self._discovered_services, set):
            self._discovered_services = set(self._discovered_services) if self._discovered_services else set()
        self._discovered_services.update(services)
        return services

    def add_discovered_service(self, service: str):
        """Add a service discovered from fetched data."""
        self._discovered_services.add(service)

    # -------------------------------------------------------------------------
    # Replay
    # -------------------------------------------------------------------------

    def record_llm_call(self, prompt: str, response: str, metadata: dict):
        """Record LLM call for replay."""
        self.llm_recorder.record(prompt, response, metadata)

    def replay_llm_call(self, prompt: str, metadata: dict) -> str:
        """Replay LLM call - strict matching."""
        if not self.llm_replay:
            raise RuntimeError("Replay not initialized")
        return self.llm_replay.call(prompt, metadata)

    def save_replay(self, path: str):
        """Save recorded LLM responses for replay."""
        self.llm_recorder.save(path)

    # -------------------------------------------------------------------------
    # State Sync (for LangGraph checkpointing)
    # -------------------------------------------------------------------------

    def sync_to_agent_state(self, state: AgentState):
        """Sync runtime state to AgentState for checkpointing."""
        self.budget_guard.sync_to_agent_state(state)
        # Evidence store sync (only serializable parts)
        state.evidence_log = self.evidence_store.get_all_records()

    def restore_from_agent_state(self, state: AgentState):
        """Restore runtime state from AgentState checkpoint."""
        # Restore budget guard
        self.budget_guard.restore_from_checkpoint({
            "tool_calls": state.tool_calls,
            "llm_calls": state.llm_calls,
            "tool_history": [t.to_dict() for t in state.tool_history]
        })
        # Restore evidence store - preserve indexes
        self.evidence_store = EvidenceStore.from_dict({
            "records": {e.evidence_id: e.to_dict() for e in state.evidence_log},
            "by_provenance": {e.provenance_key: [e.evidence_id] for e in state.evidence_log},
            "by_hypothesis": {},
        })
        # Rebuild by_hypothesis index
        for e in state.evidence_log:
            if e.supports_hypothesis:
                self.evidence_store.by_hypothesis.setdefault(e.supports_hypothesis, []).append(e.evidence_id)
            if e.contradicts_hypothesis:
                self.evidence_store.by_hypothesis.setdefault(e.contradicts_hypothesis, []).append(e.evidence_id)

        # Restore discovered services
        self._discovered_services = state._services_discovered.copy()

        # DEBUG: Verify evidence store is properly restored
        print(f"  RESTORED: evidence_store has {len(self.evidence_store.records)} records")
        print(f"  RESTORED: evidence_store.by_hypothesis keys: {list(self.evidence_store.by_hypothesis.keys())}")


def get_runtime_context(run_id: str) -> Optional[RuntimeContext]:
    """Get runtime context from registry."""
    return _RUNTIME_REGISTRY.get(run_id)


def create_runtime_context(
    scenario_name: str,
    run_id: str = None,
    replay_mode: bool = False,
    replay_file: str = None
) -> RuntimeContext:
    """Create and register new runtime context."""
    ctx = RuntimeContext(scenario_name, run_id, replay_mode, replay_file)
    _RUNTIME_REGISTRY[ctx.run_id] = ctx
    return ctx


def remove_runtime_context(run_id: str):
    """Remove runtime context from registry."""
    _RUNTIME_REGISTRY.pop(run_id, None)