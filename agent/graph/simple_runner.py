"""
Simple state machine runner - replaces LangGraph for environments without network access.
Implements the same workflow without external dependencies.
"""
from typing import Dict, Any, Optional, List, Callable
from dataclasses import dataclass
import uuid

from ..core.types import AgentState, Phase
from ..core.runtime import RuntimeContext, create_runtime_context, remove_runtime_context
from .nodes import (
    init_node, assess_node, investigate_node, correlate_node,
    diagnosis_node, remediation_decision_node, act_node,
    verify_node, complete_node, _escalate
)


class SimpleRunner:
    """
    Simple state machine runner that executes the agent workflow
    without LangGraph. Used when network dependencies are unavailable.
    """

    def __init__(self, scenario: str, run_id: str = None, replay_mode: bool = False, replay_file: str = None):
        self.run_id = run_id or f"{scenario}_{uuid.uuid4().hex[:8]}"
        self.runtime = create_runtime_context(scenario, self.run_id, replay_mode, replay_file)
        self.state = AgentState(
            scenario_name=scenario,
            run_id=self.run_id,
            phase="INIT",
            replay_mode=replay_mode
        )
        self.max_steps = 50
        self.step_count = 0

    def run(self) -> AgentState:
        """Execute the workflow until completion or max steps."""
        # Node mapping
        nodes = {
            "INIT": init_node,
            "ASSESS": assess_node,
            "INVESTIGATE": investigate_node,
            "CORRELATE": correlate_node,
            "DIAGNOSIS": diagnosis_node,
            "REMEDIATION_DECISION": remediation_decision_node,
            "ACT": act_node,
            "VERIFY": verify_node,
            "COMPLETE": complete_node,
            "ESCALATE": lambda s, r: s,  # Terminal
        }

        while self.step_count < self.max_steps:
            self.step_count += 1
            phase = self.state.phase

            if phase not in nodes:
                print(f"Unknown phase: {phase}")
                break

            if phase in ("COMPLETE", "ESCALATE"):
                # Terminal phases
                node_fn = nodes[phase]
                self.state = node_fn(self.state, self.runtime)
                # Don't continue loop after terminal phases
                break

            # Execute node with runtime context
            node_fn = nodes[phase]
            try:
                # Guard against None runtime
                if self.runtime is None:
                    print(f"ERROR: Runtime is None at step {self.step_count}, phase {phase}")
                    self.state = _escalate(self.state, "RUNTIME_IS_NONE")
                    break

                # Guard against None evidence_store
                if self.runtime and self.runtime.evidence_store is None:
                    print(f"ERROR: Runtime evidence_store is None at step {self.step_count}, phase {phase}")
                    self.state = _escalate(self.state, "EVIDENCE_STORE_IS_NONE")
                    break

                # Restore runtime from state
                if self.runtime:
                    self.runtime.restore_from_agent_state(self.state)

                # Execute node with extra error handling
                try:
                    new_state = node_fn(self.state, self.runtime)
                except Exception as node_error:
                    print(f"Error in node {phase}: {node_error}")
                    import traceback
                    traceback.print_exc()
                    self.state = _escalate(self.state, f"NODE_ERROR: {node_error}")
                    break

                # Handle case where node returns None
                if new_state is None:
                    print(f"ERROR: Node {phase} returned None state")
                    self.state = _escalate(self.state, "NODE_RETURNED_NONE")
                    break

                self.state = new_state

                # Sync runtime back to state
                if self.runtime:
                    try:
                        self.runtime.sync_to_agent_state(self.state)
                    except Exception as sync_error:
                        print(f"Error syncing runtime: {sync_error}")
                        traceback.print_exc()

                print(f"Step {self.step_count}: {phase} -> {self.state.phase} (tools: {self.state.tool_calls}, LLM: {self.state.llm_calls})")

            except Exception as e:
                print(f"Error in {phase}: {e}")
                import traceback
                traceback.print_exc()
                self.state = _escalate(self.state, f"NODE_ERROR: {e}")
                break

        # Save replay if not replay mode
        if not self.state.replay_mode:
            from pathlib import Path
            import os
            # Use project-relative path
            project_root = Path(__file__).parent.parent.parent  # agent/../.. = project root
            replay_path = project_root / "replays" / f"{self.run_id}" / "llm_responses.jsonl"
            replay_path.parent.mkdir(parents=True, exist_ok=True)
            self.runtime.save_replay(str(replay_path))

        # Clean up
        remove_runtime_context(self.run_id)

        return self.state


def run_incident(scenario: str, run_id: str = None, replay_mode: bool = False, replay_file: str = None) -> AgentState:
    """Run a complete incident investigation using simple runner."""
    runner = SimpleRunner(scenario, run_id, replay_mode, replay_file)
    return runner.run()


def replay_incident(scenario: str, replay_file: str, run_id: str = None) -> AgentState:
    """Replay an incident from recorded LLM responses."""
    import uuid
    run_id = run_id or f"replay_{scenario}_{uuid.uuid4().hex[:8]}"
    return run_incident(scenario, run_id, replay_mode=True, replay_file=replay_file)