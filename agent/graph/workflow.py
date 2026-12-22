"""
LangGraph workflow definition for the incident response agent.
"""
from typing import Dict, Any, Callable, Literal
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from ..core.types import AgentState, Phase
from ..core.runtime import RuntimeContext, create_runtime_context, get_runtime_context
from .nodes import (
    init_node, assess_node, investigate_node, correlate_node,
    diagnosis_node, remediation_decision_node, act_node,
    verify_node, complete_node
)


# Node wrapper to inject RuntimeContext and sync state
def wrap_node(node_fn: Callable) -> Callable:
    """Wrap node to inject runtime context and sync state. Returns updated AgentState."""
    def wrapped(state: AgentState) -> AgentState:
        # Handle both AgentState objects and dicts (from LangGraph checkpoint)
        if isinstance(state, dict):
            state = AgentState.from_dict(state)
        elif not isinstance(state, AgentState):
            raise TypeError(f"Unexpected state type: {type(state)}")

        runtime = get_runtime_context(state.run_id)
        if not runtime:
            raise RuntimeError(f"No runtime context for run_id: {state.run_id}")

        # Restore runtime from checkpoint state
        runtime.restore_from_agent_state(state)

        # Execute node
        new_state = node_fn(state, runtime)

        # Sync runtime back to state for checkpoint
        runtime.sync_to_agent_state(new_state)

        return new_state
    return wrapped


# Define the graph
def create_agent_graph() -> StateGraph:
    """Create the LangGraph state graph."""
    workflow = StateGraph(AgentState)

    # Add nodes (wrapped with runtime context)
    workflow.add_node("INIT", wrap_node(init_node))
    workflow.add_node("ASSESS", wrap_node(assess_node))
    workflow.add_node("INVESTIGATE", wrap_node(investigate_node))
    workflow.add_node("CORRELATE", wrap_node(correlate_node))
    workflow.add_node("DIAGNOSIS", wrap_node(diagnosis_node))
    workflow.add_node("REMEDIATION_DECISION", wrap_node(remediation_decision_node))
    workflow.add_node("ACT", wrap_node(act_node))
    workflow.add_node("VERIFY", wrap_node(verify_node))
    workflow.add_node("COMPLETE", wrap_node(complete_node))
    workflow.add_node("ESCALATE", wrap_node(lambda s, r: AgentState.from_dict(s) if isinstance(s, dict) else s))  # ESCALATE is terminal via _escalate

    # Define edges
    workflow.set_entry_point("INIT")

    workflow.add_edge("INIT", "ASSESS")
    workflow.add_edge("ASSESS", "INVESTIGATE")

    # INVESTIGATE can loop or go to CORRELATE or COMPLETE (for transient)
    workflow.add_conditional_edges(
        "INVESTIGATE",
        lambda state: state.phase,
        {
            "INVESTIGATE": "INVESTIGATE",  # Loop
            "DIAGNOSIS": "CORRELATE",
            "COMPLETE": "COMPLETE",  # For transient
            "ESCALATE": "ESCALATE",
        }
    )

    workflow.add_edge("CORRELATE", "DIAGNOSIS")

    # DIAGNOSIS goes to REMEDIATION_DECISION
    workflow.add_edge("DIAGNOSIS", "REMEDIATION_DECISION")

    # REMEDIATION_DECISION can go to ACT, INVESTIGATE (more evidence), or ESCALATE
    workflow.add_conditional_edges(
        "REMEDIATION_DECISION",
        lambda state: state.phase,
        {
            "ACT": "ACT",
            "INVESTIGATE": "INVESTIGATE",
            "COMPLETE": "COMPLETE",  # For transient
            "ESCALATE": "ESCALATE",
        }
    )

    workflow.add_edge("ACT", "VERIFY")

    # VERIFY can go to COMPLETE, INVESTIGATE (next hypothesis), or ESCALATE
    workflow.add_conditional_edges(
        "VERIFY",
        lambda state: state.phase,
        {
            "COMPLETE": "COMPLETE",
            "INVESTIGATE": "INVESTIGATE",
            "ESCALATE": "ESCALATE",
        }
    )

    # Terminal nodes
    workflow.add_edge("COMPLETE", END)
    workflow.add_edge("ESCALATE", END)

    return workflow


# Compiled graph with memory checkpointing
def get_compiled_graph():
    """Get compiled graph with checkpointing."""
    graph = create_agent_graph()
    return graph.compile(checkpointer=MemorySaver())


# =============================================================================
# Agent Runner
# =============================================================================

def run_incident(
    scenario: str,
    run_id: str = None,
    replay_mode: bool = False,
    replay_file: str = None,
    max_steps: int = 50
) -> AgentState:
    """
    Run a complete incident investigation.
    Returns final AgentState with diagnosis, report, audit log.
    """
    import uuid
    import json
    from pathlib import Path
    run_id = run_id or f"{scenario}_{uuid.uuid4().hex[:8]}"

    # Create runtime context (holds simulator, budget, evidence)
    runtime = create_runtime_context(scenario, run_id, replay_mode, replay_file)

    # Initial state
    initial_state = AgentState(
        scenario_name=scenario,
        run_id=run_id,
        phase="INIT",
        replay_mode=replay_mode
    )

    # Get compiled graph
    graph = get_compiled_graph()

    # Run the graph with stream_mode="values" for complete state snapshots
    config = {"configurable": {"thread_id": run_id}, "recursion_limit": 100}
    final_state_dict = None

    try:
        for step, state_dict in enumerate(graph.stream(initial_state.to_dict(), config=config, stream_mode="values")):
            if step >= max_steps:
                print(f"Max steps ({max_steps}) reached - escalating")
                from .nodes import _escalate
                # Escalate from the last known state
                if final_state_dict:
                    temp_state = AgentState.from_dict(final_state_dict)
                    temp_state = _escalate(temp_state, "MAX_STEPS_REACHED")
                    temp_state.phase = "ESCALATE"
                    final_state_dict = temp_state.to_dict()
                break
            final_state_dict = state_dict
    except Exception as e:
        print(f"Graph execution error: {e}")
        from .nodes import _escalate
        if final_state_dict:
            temp_state = AgentState.from_dict(final_state_dict)
            temp_state = _escalate(temp_state, f"GRAPH_ERROR: {e}")
            temp_state.phase = "ESCALATE"
            final_state_dict = temp_state.to_dict()
    finally:
        # Clean up runtime
        from ..core.runtime import remove_runtime_context
        remove_runtime_context(run_id)

    # Convert back to AgentState
    if final_state_dict:
        final_state = AgentState.from_dict(final_state_dict)
    else:
        final_state = initial_state

    # If graph didn't reach terminal phase, escalate
    if final_state.phase not in ("COMPLETE", "ESCALATE"):
        from .nodes import _escalate
        final_state = _escalate(final_state, "MAX_STEPS_REACHED")
        final_state.phase = "ESCALATE"

    # Save replay if not replay mode
    if not replay_mode and not final_state.replay_mode:
        import os
        project_root = Path(__file__).parent.parent.parent  # agent/../.. = project root
        replay_path = project_root / "replays" / f"{run_id}" / "llm_responses.jsonl"
        os.makedirs(os.path.dirname(replay_path), exist_ok=True)
        runtime.save_replay(str(replay_path))

    # Save audit log in all cases (run and replay)
    audit_dir = Path("logs") / final_state.run_id
    audit_dir.mkdir(parents=True, exist_ok=True)
    audit_path = audit_dir / "audit_log.jsonl"
    with open(audit_path, 'w') as f:
        for record in final_state.tool_history:
            f.write(json.dumps(record.to_dict()) + '\n')

    return final_state


def replay_incident(scenario: str, replay_file: str, run_id: str = None) -> AgentState:
    """Replay an incident from recorded LLM responses."""
    import uuid
    run_id = run_id or f"replay_{scenario}_{uuid.uuid4().hex[:8]}"
    return run_incident(scenario, run_id, replay_mode=True, replay_file=replay_file)