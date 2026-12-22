"""
Runtime Context - Holds the single simulator instance and shared services per incident.
This is NOT checkpointed by LangGraph. It's recreated per run but persists across nodes.
"""
import uuid
from typing import Dict, Any, Optional, Set, List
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


def _create_llm_client(model: str, temperature: float, provider: str, api_key: str, base_url: Optional[str] = None):
    """
    Create LLM client based on provider configuration.
    Supports: anthropic, openai (OpenAI-compatible APIs like Nemotron)
    """
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(
            model=model,
            temperature=temperature,
            max_tokens=4096,
            api_key=api_key,
        )
    elif provider == "openai":
        from langchain_openai import ChatOpenAI
        kwargs = {
            "model": model,
            "temperature": temperature,
            "max_tokens": 4096,
            "api_key": api_key,
        }
        if base_url:
            kwargs["base_url"] = base_url
        return ChatOpenAI(**kwargs)
    elif provider == "local":
        # For local models via OpenAI-compatible API (e.g., ollama, vllm)
        from langchain_openai import ChatOpenAI
        kwargs = {
            "model": model,
            "temperature": temperature,
            "max_tokens": 4096,
            "api_key": api_key or "not-required",
        }
        if base_url:
            kwargs["base_url"] = base_url
        return ChatOpenAI(**kwargs)
    else:
        raise ValueError(f"Unsupported LLM provider: {provider}. Supported: anthropic, openai, local")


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


class LLMService:
    """
    Handles genuine LLM calls with recording, replay, and budget enforcement.
    Supports configurable providers (Anthropic, OpenAI-compatible like Nemotron).
    Records prompt/response pairs and enforces the 12-call LLM budget via BudgetGuard.
    """

    def __init__(
        self,
        runtime: RuntimeContext,
        model: str = None,
        temperature: float = None,
        provider: str = None,
        api_key: str = None,
        base_url: str = None,
    ):
        self.runtime = runtime

        # Load from environment if not provided
        import os
        self.model = model or os.getenv("LLM_MODEL", "claude-3-5-sonnet-20241022")
        self.temperature = temperature if temperature is not None else float(os.getenv("LLM_TEMPERATURE", "0.0"))
        self.provider = provider or os.getenv("LLM_PROVIDER", "anthropic")
        self.api_key = api_key or os.getenv("LLM_API_KEY")
        self.base_url = base_url or os.getenv("LLM_BASE_URL")

        # Initialize the LLM client if API key is available
        if self.api_key or self.provider == "local":
            self.llm = _create_llm_client(
                model=self.model,
                temperature=self.temperature,
                provider=self.provider,
                api_key=self.api_key,
                base_url=self.base_url,
            )
        else:
            # No API key available - LLM will be skipped, fall back to rule-based logic
            self.llm = None

    def analyze_and_suggest_next_step(self, state: Any, hypotheses: List[Any],
                                      evidence_summary: str) -> str:
        """
        Analyze current investigation state and suggest the next investigation step.

        Args:
            state: Current AgentState
            hypotheses: List of current hypotheses with evidence
            evidence_summary: Summary of collected evidence

        Returns:
            String suggesting the next investigation step
        """
        # If no LLM available (no API key), fall back to rule-based logic
        if self.llm is None:
            return self._rule_based_next_step(state, hypotheses, evidence_summary)

        # Check LLM budget before calling
        allowed, reason = self.runtime.budget_guard.check_llm_budget()
        if not allowed:
            raise RuntimeError(f"LLM_BUDGET_EXHAUSTED: {reason}")

        # Build the prompt for the LLM
        prompt = self._build_analysis_prompt(state, hypotheses, evidence_summary)

        # Call the actual LLM
        response = self.llm.invoke(prompt)
        response_text = response.content if hasattr(response, 'content') else str(response)

        # Record the call for replay/verification
        self.runtime.record_llm_call(
            prompt=prompt,
            response=response_text,
            metadata={
                "model": self.model,
                "temperature": self.temperature,
                "provider": self.provider,
                "call_type": "investigation_analysis"
            }
        )

        # Parse the response to extract the suggested next step
        next_step = self._extract_next_step(response_text)

        return next_step

    def _rule_based_next_step(self, state: Any, hypotheses: List[Any],
                              evidence_summary: str) -> str:
        """Fallback rule-based next step when LLM is not available."""
        # Simple rule: investigate top hypothesis
        if hypotheses:
            top = hypotheses[0]
            return f"Investigate {top.service} for {top.fault_type}"
        return "Get alerts"

    def _build_analysis_prompt(self, state: Any, hypotheses: List[Any],
                               evidence_summary: str) -> str:
        """Build the prompt for LLM analysis."""

        # Format hypotheses
        hyp_lines = []
        for i, h in enumerate(hypotheses[:3], 1):  # Top 3 hypotheses
            ev_count = len(h.evidence_for) if hasattr(h, 'evidence_for') else 0
            hyp_lines.append(f"{i}. {h.service}-{h.fault_type}: {h.description[:100]} (evidence: {ev_count})")

        hypotheses_text = "\n".join(hyp_lines) if hyp_lines else "No hypotheses formed yet"

        # Format recent evidence
        ev_lines = evidence_summary[:500] if evidence_summary else "No evidence collected yet"

        prompt = f"""You are an incident response investigator analyzing a system outage.

CURRENT INVESTIGATION STATE:
- Phase: {state.phase if hasattr(state, 'phase') else 'unknown'}
- Actions taken: {state.actions_taken if hasattr(state, 'actions_taken') else 'unknown'}

TOP HYPOTHESES:
{hypotheses_text}

COLLECTED EVIDENCE SUMMARY:
{ev_lines}

Based on the above, what is the single most important next investigation step?
Consider:
1. What tool call would most efficiently resolve the top hypothesis?
2. What evidence is still needed?
3. Are there any transient patterns to check?

Respond with a concise, actionable next step (e.g., "Get logs for service X", "Check metrics for Y pattern", "Re-run deploy rollback check", etc.).
Be specific about which service and what pattern to look for. Return ONLY the next step description, no analysis or reasoning."""

        return prompt

    def _extract_next_step(self, response_text: str) -> str:
        """Extract the next step from LLM response."""
        # Clean up the response - take the first meaningful line
        lines = [l.strip() for l in response_text.split('\n') if l.strip()]
        if lines:
            # Filter out any analysis/reasoning, just take the actionable step
            step = lines[0]
            # Remove common LLM preamble patterns
            for prefix in ["Here's", "The next", "I recommend", "Based on", "Consider"]:
                if step.lower().startswith(prefix.lower() + " "):
                    # Find the actual step after the prefix
                    rest = step[len(prefix)+1:].strip()
                    if rest:
                        return rest
            return step
        return "Continue investigation"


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