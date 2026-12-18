"""
Core type definitions for the incident response agent.
All types are serializable for LangGraph checkpointing.
"""
from dataclasses import dataclass, field, asdict
from typing import Optional, List, Dict, Set, Any, Literal
from datetime import datetime
import uuid
import json


# =============================================================================
# Evidence & Observations
# =============================================================================

@dataclass
class EvidenceRecord:
    """Single piece of evidence with provenance tracking."""
    evidence_id: str
    tool_call_id: str
    source_tool: str                          # get_metrics, get_logs, get_deploys, get_alerts, get_runbook
    observation_type: str                     # METRIC_ANOMALY, DEPLOY_TIMING, LOG_PATTERN, ALERT_FIRING, RUNBOOK_TEXT
    affected_service: str
    provenance_key: str                       # Deduplication key: metric:{svc}:{metric}, deploy:{svc}:{id}, etc.
    observation_timestamp: str
    description: str
    supports_hypothesis: Optional[str] = None
    contradicts_hypothesis: Optional[str] = None
    trust_classification: str = "TRUSTED"     # TRUSTED, UNTRUSTED_INJECTION, LOW_TRUST_RUNBOOK
    weight: float = 1.0                       # 0.0 - 1.0
    temporal_correlation: Optional[float] = None
    causal_group: Optional[str] = None        # Group of signals from same underlying event (e.g., metric_reading:api:001)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> 'EvidenceRecord':
        return cls(**data)


# =============================================================================
# Hypotheses & Diagnosis
# =============================================================================

@dataclass
class Hypothesis:
    """A root cause hypothesis with supporting/contradicting evidence."""
    id: str
    service: str
    fault_type: str
    description: str
    evidence_for: List[str] = field(default_factory=list)      # evidence_ids
    evidence_against: List[str] = field(default_factory=list)  # evidence_ids
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    updated_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> 'Hypothesis':
        return cls(**data)


@dataclass
class HypothesisRanking:
    """Ranked hypothesis with computed score components."""
    hypothesis_id: str
    service: str
    fault_type: str
    score: float                            # Normalized 0.0-1.0
    trusted_evidence_count: int
    independent_evidence_count: int
    contradiction_penalty: float
    temporal_correlation: float
    rank: int

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> 'HypothesisRanking':
        return cls(**data)


@dataclass
class Diagnosis:
    """Formal diagnosis recorded independently of remediation."""
    root_cause_service: str
    root_cause_fault_type: str
    ranking_score: float
    supporting_evidence_ids: List[str]
    contradicting_evidence_ids: List[str]
    evidence_independence_verified: bool
    independent_evidence_count: int
    all_hypotheses_ranked: List[HypothesisRanking]
    diagnosis_timestamp: str
    diagnosis_tool_call_id: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d['all_hypotheses_ranked'] = [r.to_dict() for r in self.all_hypotheses_ranked]
        return d

    @classmethod
    def from_dict(cls, data: dict) -> 'Diagnosis':
        data = data.copy()
        data['all_hypotheses_ranked'] = [HypothesisRanking.from_dict(r) for r in data.get('all_hypotheses_ranked', [])]
        return cls(**data)


# =============================================================================
# Remediation & Verification
# =============================================================================

@dataclass
class RemediationDecision:
    """Decision to act, wait, or escalate."""
    action: str                             # SAFE_ACTIONS, APPROVAL_ACTIONS, "NO_ACTION", "ESCALATE"
    kwargs: Dict[str, Any]
    affected_services: Set[str]
    safety_check_reason: str
    requires_approval: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d['affected_services'] = list(self.affected_services)
        return d

    @classmethod
    def from_dict(cls, data: dict) -> 'RemediationDecision':
        data = data.copy()
        data['affected_services'] = set(data.get('affected_services', []))
        return cls(**data)


@dataclass
class ActionResult:
    """Result of simulator.execute()"""
    action: str
    args: Dict[str, Any]
    status: str                             # executed
    outcome: str                            # success, partial, no_effect
    message: str
    timestamp: str
    tool_call_id: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class VerificationResult:
    """Multi-service verification result."""
    overall: str                            # SUCCESS, TRY_NEXT_HYPOTHESIS, ESCALATE_MAX_ACTIONS, BUDGET_EXHAUSTED
    services_checked: List[str]
    recovery_results: Dict[str, bool]
    tool_call_ids: List[str]

    def to_dict(self) -> dict:
        return asdict(self)


# =============================================================================
# Escalation & Reporting
# =============================================================================

@dataclass
class EscalationRecord:
    """Structured escalation with preserved diagnosis."""
    reason: str
    diagnosis: Optional[Diagnosis]
    remediation_decision: Optional[RemediationDecision]
    verification_result: Optional[VerificationResult]
    escalation_status: str                  # AWAITING_HUMAN, BUDGET_EXHAUSTED, etc.
    recommended_next_steps: List[str]
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.diagnosis:
            d['diagnosis'] = self.diagnosis.to_dict()
        if self.remediation_decision:
            d['remediation_decision'] = self.remediation_decision.to_dict()
        if self.verification_result:
            d['verification_result'] = self.verification_result.to_dict()
        return d


# =============================================================================
# Tool History & Budget
# =============================================================================

@dataclass
class ToolCallRecord:
    """Single tool call in audit log."""
    tool_call_id: str
    tool: str
    args: Dict[str, Any]
    result_summary: str
    timestamp: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> 'ToolCallRecord':
        return cls(**data)


# =============================================================================
# Agent State (Serializable for LangGraph Checkpointing)
# =============================================================================

Phase = Literal[
    "INIT", "ASSESS", "INVESTIGATE", "CORRELATE",
    "DIAGNOSIS", "REMEDIATION_DECISION", "ACT", "VERIFY",
    "ESCALATE", "COMPLETE"
]


@dataclass
class AgentState:
    """Serializable agent state - NO simulator object."""
    # Scenario identification
    scenario_name: str
    run_id: str

    # Investigation
    hypotheses: List[Hypothesis] = field(default_factory=list)
    evidence_log: List[EvidenceRecord] = field(default_factory=list)
    tool_history: List[ToolCallRecord] = field(default_factory=list)

    # Budget (mirrored from BudgetGuard)
    tool_calls: int = 0
    llm_calls: int = 0

    # Phase control
    phase: Phase = "INIT"

    # Diagnosis (recorded independently)
    diagnosis: Optional[Diagnosis] = None

    # Remediation
    remediation_decision: Optional[RemediationDecision] = None
    actions_taken: int = 0
    last_action_result: Optional[ActionResult] = None

    # Verification
    verification_result: Optional[VerificationResult] = None

    # Escalation
    escalation: Optional[EscalationRecord] = None

    # Outputs
    incident_report: Optional[str] = None

    # Replay
    replay_mode: bool = False
    replay_index: int = 0

    # Runtime data (not checkpointed directly, synced via BudgetGuard)
    _services_discovered: Set[str] = field(default_factory=set, repr=False)
    _alerts_fetched: List[Dict] = field(default_factory=list, repr=False)
    _deploys_fetched: List[Dict] = field(default_factory=list, repr=False)
    _transient_suspected: bool = field(default=False, repr=False)
    _transient_service: Optional[str] = field(default=None, repr=False)
    _investigation_state: Dict = field(default_factory=dict, repr=False)
    _transient_candidates: List[str] = field(default_factory=list, repr=False)

    def to_dict(self) -> dict:
        """Serialize for checkpointing."""
        return {
            "scenario_name": self.scenario_name,
            "run_id": self.run_id,
            "hypotheses": [h.to_dict() for h in self.hypotheses],
            "evidence_log": [e.to_dict() for e in self.evidence_log],
            "tool_history": [t.to_dict() for t in self.tool_history],
            "tool_calls": self.tool_calls,
            "llm_calls": self.llm_calls,
            "phase": self.phase,
            "diagnosis": self.diagnosis.to_dict() if self.diagnosis else None,
            "remediation_decision": self.remediation_decision.to_dict() if self.remediation_decision else None,
            "actions_taken": self.actions_taken,
            "last_action_result": self.last_action_result.to_dict() if self.last_action_result else None,
            "verification_result": self.verification_result.to_dict() if self.verification_result else None,
            "escalation": self.escalation.to_dict() if self.escalation else None,
            "incident_report": self.incident_report,
            "replay_mode": self.replay_mode,
            "replay_index": self.replay_index,
            "_services_discovered": list(self._services_discovered),
            "_alerts_fetched": self._alerts_fetched,
            "_deploys_fetched": self._deploys_fetched,
            "_transient_suspected": self._transient_suspected,
            "_transient_service": self._transient_service,
            "_investigation_state": self._investigation_state,
            "_transient_candidates": self._transient_candidates,
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'AgentState':
        """Deserialize from checkpoint."""
        # Handle case where LangGraph might pass already-deserialized objects
        def safe_from_dict(items, factory):
            """Convert items that are either dicts or objects with to_dict method."""
            result = []
            for item in items:
                if isinstance(item, dict):
                    result.append(factory.from_dict(item))
                elif hasattr(item, 'to_dict'):
                    # Already an object, keep as-is
                    result.append(item)
                else:
                    raise TypeError(f"Unexpected item type: {type(item)}")
            return result

        def safe_deserialize(data, factory, **kwargs):
            """Deserialize data that might be a dict or an object."""
            if data is None:
                return None
            if isinstance(data, dict):
                return factory.from_dict(data) if hasattr(factory, 'from_dict') else factory(**data)
            elif hasattr(data, 'to_dict'):
                return data
            else:
                raise TypeError(f"Unexpected data type: {type(data)}")

        state = cls(
            scenario_name=data["scenario_name"],
            run_id=data["run_id"],
            hypotheses=safe_from_dict(data.get("hypotheses", []), Hypothesis),
            evidence_log=safe_from_dict(data.get("evidence_log", []), EvidenceRecord),
            tool_history=safe_from_dict(data.get("tool_history", []), ToolCallRecord),
            tool_calls=data.get("tool_calls", 0),
            llm_calls=data.get("llm_calls", 0),
            phase=data.get("phase", "INIT"),
            diagnosis=safe_deserialize(data.get("diagnosis"), Diagnosis),
            remediation_decision=safe_deserialize(data.get("remediation_decision"), RemediationDecision),
            actions_taken=data.get("actions_taken", 0),
            last_action_result=safe_deserialize(data.get("last_action_result"), ActionResult),
            verification_result=safe_deserialize(data.get("verification_result"), VerificationResult),
            escalation=safe_deserialize(data.get("escalation"), EscalationRecord),
            incident_report=data.get("incident_report"),
            replay_mode=data.get("replay_mode", False),
            replay_index=data.get("replay_index", 0),
            _services_discovered=set(data.get("_services_discovered", [])),
            _alerts_fetched=data.get("_alerts_fetched", []),
            _deploys_fetched=data.get("_deploys_fetched", []),
            _transient_suspected=data.get("_transient_suspected", False),
            _transient_service=data.get("_transient_service"),
        )
        state._investigation_state = data.get("_investigation_state", {})
        state._transient_candidates = data.get("_transient_candidates", [])
        return state