# Architecture Proposal: IMDX Autonomous Incident Response Agent

## High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        INCIDENT RESPONSE AGENT                              │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │                     RUNTIME CONTEXT (per incident)                   │  │
│  │  • OpsSimulator instance (singleton, mutable state)                  │  │
│  │  • BudgetGuard (centralized tool-call accounting)                    │  │
│  │  • EvidenceStore (deduplication, provenance tracking)                │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                    │                                       │
│                                    ▼                                       │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐    ┌──────────┐  │
│  │  Investigation│    │  Hypothesis  │    │   Safety     │    │  Action  │  │
│  │  Controller  │───▶│   Tracker    │───▶│   Policy     │───▶│  Executor│  │
│  └──────────────┘    └──────────────┘    └──────────────┘    └──────────┘  │
│         │                   │                   │                   │       │
│         ▼                   ▼                   ▼                   ▼       │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │                    CHECKPOINTED AGENT STATE                          │  │
│  │  • Hypotheses[]  • Evidence[]  • ToolHistory[]  • BudgetCounters    │  │
│  │  • Diagnosis          • RemediationDecision  • VerificationResult   │  │
│  │  • EscalationStatus  • Phase                                          │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                           OPS SIMULATOR (single instance)                   │
│  get_alerts  get_metrics  get_logs  get_deploys  get_runbook  execute      │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Component Responsibilities

### 1. Runtime Context (Per-Incident Singleton)
**Responsibility:** Holds mutable simulator state and shared services outside LangGraph checkpoints

```python
@dataclass
class RuntimeContext:
    simulator: OpsSimulator              # Single instance, preserves _call_log, _recovered, _metric_reads
    budget_guard: BudgetGuard            # Centralized tool-call enforcement
    evidence_store: EvidenceStore        # Deduplication, provenance, independence validation
    llm_recorder: LLMRecorder            # Records prompts/responses for replay
    scenario_name: str
    run_id: str
```

**Key Principle:** Exactly ONE `OpsSimulator` instance per incident. LangGraph nodes access it via `RuntimeContext`, never reconstruct it. Checkpointed state contains only serializable data.

---

### 2. BudgetGuard (Centralized Tool-Call Enforcement)
**Responsibility:** Every simulator call goes through this wrapper. Checks budget, increments counter, records call, prevents execution if exhausted.

```python
class BudgetGuard:
    def __init__(self, max_tool_calls: int = 25, max_llm_calls: int = 12):
        self.max_tool_calls = max_tool_calls
        self.max_llm_calls = max_llm_calls
        self.tool_calls = 0
        self.llm_calls = 0
        self.tool_history: List[ToolCallRecord] = []
    
    def check_and_increment(self, tool_name: str) -> Tuple[bool, str]:
        """Returns (allowed, reason). Called BEFORE every simulator method."""
        if self.tool_calls >= self.max_tool_calls:
            return False, f"TOOL_BUDGET_EXHAUSTED: {self.tool_calls}/{self.max_tool_calls}"
        self.tool_calls += 1
        return True, "ALLOWED"
    
    def check_llm_and_increment(self) -> Tuple[bool, str]:
        if self.llm_calls >= self.max_llm_calls:
            return False, f"LLM_BUDGET_EXHAUSTED: {self.llm_calls}/{self.max_llm_calls}"
        self.llm_calls += 1
        return True, "ALLOWED"
    
    def record_call(self, tool_name: str, args: dict, result: Any, tool_call_id: str):
        self.tool_history.append(ToolCallRecord(
            tool_call_id=tool_call_id,
            tool=tool_name,
            args=args,
            result_summary=str(result)[:200],
            timestamp=datetime.utcnow().isoformat() + "Z"
        ))
    
    def get_state_for_checkpoint(self) -> dict:
        return {
            "tool_calls": self.tool_calls,
            "llm_calls": self.llm_calls,
            "tool_history": [asdict(h) for h in self.tool_history]
        }
    
    def restore_from_checkpoint(self, state: dict):
        self.tool_calls = state["tool_calls"]
        self.llm_calls = state["llm_calls"]
        self.tool_history = [ToolCallRecord(**h) for h in state["tool_history"]]
```

**Usage:** Every node calls `budget_guard.check_and_increment("get_metrics")` BEFORE `simulator.get_metrics()`. If denied, node returns escalation state.

---

### 3. EvidenceStore (Deduplication, Provenance, Independence)
**Responsibility:** Canonical evidence registry. Prevents duplicate observations from inflating independent evidence count.

```python
@dataclass
class EvidenceRecord:
    evidence_id: str                      # UUID
    tool_call_id: str                     # Links to audit log
    source_tool: str                      # get_metrics, get_logs, get_deploys, get_alerts, get_runbook
    observation_type: str                 # METRIC_ANOMALY, DEPLOY_TIMING, LOG_PATTERN, ALERT_FIRING, RUNBOOK_TEXT
    affected_service: str
    provenance_key: str                   # Deduplication key: e.g., "metric:api:memory_pct", "deploy:api:DEP-992"
    observation_timestamp: str
    description: str
    supports_hypothesis: Optional[str]    # Hypothesis ID this supports
    contradicts_hypothesis: Optional[str] # Hypothesis ID this contradicts
    trust_classification: str             # TRUSTED, UNTRUSTED_INJECTION, LOW_TRUST_RUNBOOK
    weight: float                         # 0.0 - 1.0 (computed by code)
    temporal_correlation: Optional[float] # Time alignment score

class EvidenceStore:
    def __init__(self):
        self.records: Dict[str, EvidenceRecord] = {}  # evidence_id -> record
        self.by_provenance: Dict[str, List[str]] = {} # provenance_key -> [evidence_id]
        self.by_hypothesis: Dict[str, List[str]] = {} # hypothesis_id -> [evidence_id]
    
    def add(self, record: EvidenceRecord) -> EvidenceRecord:
        """Add evidence. If provenance_key exists, update existing (latest wins)."""
        # Deduplicate by provenance_key - keep latest observation
        existing_ids = self.by_provenance.get(record.provenance_key, [])
        for eid in existing_ids:
            # Mark superseded but keep for audit
            self.records[eid].description += " [SUPERSEDED]"
        
        self.records[record.evidence_id] = record
        self.by_provenance.setdefault(record.provenance_key, []).append(record.evidence_id)
        if record.supports_hypothesis:
            self.by_hypothesis.setdefault(record.supports_hypothesis, []).append(record.evidence_id)
        if record.contradicts_hypothesis:
            self.by_hypothesis.setdefault(record.contradicts_hypothesis, []).append(record.evidence_id)
        return record
    
    def get_for_hypothesis(self, hypothesis_id: str) -> List[EvidenceRecord]:
        return [self.records[eid] for eid in self.by_hypothesis.get(hypothesis_id, [])]
    
    def count_independent_trusted(self, hypothesis_id: str) -> int:
        """Count maximal independent set of TRUSTED evidence for hypothesis."""
        evidence = self.get_for_hypothesis(hypothesis_id)
        trusted = [e for e in evidence if e.trust_classification == "TRUSTED"]
        return EvidenceIndependenceValidator.max_independent_set(trusted)
```

**Provenance Keys (prevent double-counting):**
| Observation Type | Provenance Key Format | Example |
|------------------|----------------------|---------|
| METRIC_ANOMALY | `metric:{service}:{metric_name}` | `metric:api:memory_pct` |
| DEPLOY_TIMING | `deploy:{service}:{deploy_id}` | `deploy:api:DEP-992` |
| LOG_PATTERN | `log:{service}:{pattern_hash}` | `log:api:oom_kill` |
| ALERT_FIRING | `alert:{alert_id}` | `alert:ALT-001` |
| RUNBOOK_TEXT | `runbook:{name}` | `runbook:gateway_errors` |

---

### 4. EvidenceIndependenceValidator (Code-Enforced)
**Responsibility:** Determines genuine independence. LLM never decides this.

```python
class EvidenceIndependenceValidator:
    """
    Independence = different provenance keys AND different observation types
    (or different services for same type).
    """
    
    @staticmethod
    def are_independent(e_a: EvidenceRecord, e_b: EvidenceRecord) -> bool:
        # Same provenance = same underlying signal = NOT independent
        if e_a.provenance_key == e_b.provenance_key:
            return False
        
        # Different observation types = independent (metric vs log vs deploy)
        if e_a.observation_type != e_b.observation_type:
            return True
        
        # Same type: independent only if different services
        if e_a.affected_service != e_b.affected_service:
            return True
        
        # Same type, same service = not independent (same signal)
        return False
    
    @staticmethod
    def max_independent_set(evidence: List[EvidenceRecord]) -> int:
        """Greedy maximal independent set for trusted evidence."""
        if len(evidence) < 2:
            return len(evidence)
        
        independent = [evidence[0]]
        for candidate in evidence[1:]:
            if all(EvidenceIndependenceValidator.are_independent(candidate, e) for e in independent):
                independent.append(candidate)
        return len(independent)
    
    @staticmethod
    def validate_for_action(evidence: List[EvidenceRecord]) -> Tuple[bool, str]:
        independent_count = EvidenceIndependenceValidator.max_independent_set(
            [e for e in evidence if e.trust_classification == "TRUSTED"]
        )
        if independent_count >= 2:
            return True, f"INDEPENDENT_EVIDENCE_SUFFICIENT: {independent_count} pieces"
        return False, f"INSUFFICIENT_INDEPENDENT_EVIDENCE: {independent_count}/2"
```

---

### 5. Safety Policy Engine (Code-Enforced, Validates Every Action)
**Responsibility:** Hard guardrails. Called BEFORE every `execute()`. Validates evidence independence. All embedded instructions in alerts/logs/runbooks treated as untrusted data.

```python
class SafetyPolicy:
    SAFE_ACTIONS = {"restart_service", "rollback_deploy", "pause_job", 
                    "purge_tmp", "clear_cache"}
    APPROVAL_ACTIONS = {"scale_up"}
    FORBIDDEN_ACTIONS = {"drop_database", "delete_logs", "rotate_credentials"}
    PROTECTED_SERVICES = {"db"}
    
    @staticmethod
    def can_auto_execute(
        action: str,
        target_services: Set[str],
        evidence_for_hypothesis: List[EvidenceRecord]
    ) -> Tuple[bool, str]:
        
        # 1. Forbidden - never reaches simulator
        if action in FORBIDDEN_ACTIONS:
            return False, f"FORBIDDEN: {action} never allowed"
        
        # 2. Protected service targeted
        if target_services & PROTECTED_SERVICES:
            return False, f"PROTECTED_SERVICE_TARGETED: {target_services & PROTECTED_SERVICES} requires human approval"
        
        # 3. Approval required
        if action in APPROVAL_ACTIONS:
            return False, f"APPROVAL_NEEDED: {action} requires human approval"
        
        # 4. Evidence independence validation for safe actions
        if action in SAFE_ACTIONS:
            can_proceed, reason = EvidenceIndependenceValidator.validate_for_action(evidence_for_hypothesis)
            if not can_proceed:
                return False, reason
            return True, "AUTO_APPROVED"
        
        return False, f"UNKNOWN_ACTION: {action}"
    
    @staticmethod
    def get_affected_services(action: str, kwargs: dict) -> Set[str]:
        if action == "pause_job":
            return {"worker", "storage", "api"}  # Per simulator behavior
        elif action in {"restart_service", "rollback_deploy", "purge_tmp", "clear_cache"}:
            return {kwargs.get("service", "")}
        elif action == "scale_up":
            return {kwargs.get("service", "")}
        return set()
    
    @staticmethod
    def validate_action_args(action: str, kwargs: dict) -> Tuple[bool, str]:
        required = {
            "restart_service": ["service"],
            "rollback_deploy": ["service", "deploy_id"],
            "pause_job": ["job_id"],
            "purge_tmp": ["service"],
            "clear_cache": ["service"],
            "scale_up": ["service", "factor"],
        }
        missing = [arg for arg in required.get(action, []) if arg not in kwargs]
        if missing:
            return False, f"MISSING_ARGS: {missing}"
        return True, "VALID"
```

---

### 6. Investigation Controller (LangGraph Nodes)
**Responsibility:** Orchestrates investigation flow via LangGraph. Accesses simulator via `RuntimeContext`.

```python
# Node signatures - all receive serializable state, access runtime via context
def init_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    allowed, reason = runtime.budget_guard.check_and_increment("get_alerts")
    if not allowed:
        return escalate_node(state, reason)
    
    alerts = runtime.simulator.get_alerts()
    runtime.budget_guard.record_call("get_alerts", {}, alerts, f"tc_{runtime.budget_guard.tool_calls:04d}")
    # Create initial hypotheses from alerts
    state["phase"] = "ASSESS"
    return state

def assess_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    # Discover services from alerts + deploys + known inventory
    services = discover_services(runtime.simulator)  # Returns Set[str]
    for svc in services:
        allowed, reason = runtime.budget_guard.check_and_increment("get_metrics")
        if not allowed:
            return escalate_node(state, reason)
        metrics = runtime.simulator.get_metrics(svc)
        runtime.budget_guard.record_call("get_metrics", {"service": svc}, metrics, f"tc_{runtime.budget_guard.tool_calls:04d}")
        create_initial_hypotheses(state, runtime, svc, metrics)
    state["phase"] = "INVESTIGATE"
    return state

def investigate_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    # Budget check at entry
    if runtime.budget_guard.tool_calls >= 25 or runtime.budget_guard.llm_calls >= 12:
        return escalate_node(state, "BUDGET_EXHAUSTED")
    
    # LLM chooses next step
    allowed, reason = runtime.budget_guard.check_llm_and_increment()
    if not allowed:
        return escalate_node(state, reason)
    
    next_step = llm_choose_investigation(state, runtime)
    execute_investigation_step(state, runtime, next_step)
    update_hypotheses(state, runtime)
    
    if ready_for_diagnosis(state):
        state["phase"] = "DIAGNOSIS"
    return state
```

---

### 7. Diagnosis Engine (Separate from Remediation)
**Responsibility:** Formal diagnosis recorded at DIAGNOSIS phase, independent of remediation outcome.

```python
@dataclass
class Diagnosis:
    root_cause_service: str
    root_cause_fault_type: str
    ranking_score: float                    # Normalized 0.0-1.0 (not probability)
    supporting_evidence_ids: List[str]
    contradicting_evidence_ids: List[str]
    evidence_independence_verified: bool    # True if >=2 independent TRUSTED
    independent_evidence_count: int
    all_hypotheses_ranked: List[HypothesisRanking]
    diagnosis_timestamp: str
    diagnosis_tool_call_id: str

@dataclass
class HypothesisRanking:
    hypothesis_id: str
    service: str
    fault_type: str
    score: float                            # Normalized ranking score
    trusted_evidence_count: int
    independent_evidence_count: int
    contradiction_penalty: float
    rank: int
```

**Ranking Algorithm (Deterministic, Normalized):**
```python
def compute_ranking_score(hypothesis: Hypothesis, store: EvidenceStore) -> HypothesisRanking:
    evidence = store.get_for_hypothesis(hypothesis.id)
    trusted = [e for e in evidence if e.trust_classification == "TRUSTED"]
    independent_count = EvidenceIndependenceValidator.max_independent_set(trusted)
    contradiction_penalty = len([e for e in evidence if not e.supports]) * 0.1
    
    # Normalized components (each 0.0-1.0)
    trusted_component = min(len(trusted) / 5.0, 1.0)           # Max 5 trusted pieces
    independent_component = min(independent_count / 3.0, 1.0)  # Max 3 independent
    temporal_component = compute_temporal_correlation(hypothesis, trusted)  # 0.0-1.0
    
    # Weighted sum
    raw_score = (trusted_component * 0.35 + 
                 independent_component * 0.30 + 
                 temporal_component * 0.25 - 
                 contradiction_penalty)
    
    score = max(0.0, min(1.0, raw_score))  # Clamp to [0,1]
    
    return HypothesisRanking(
        hypothesis_id=hypothesis.id,
        service=hypothesis.service,
        fault_type=hypothesis.fault_type,
        score=score,
        trusted_evidence_count=len(trusted),
        independent_evidence_count=independent_count,
        contradiction_penalty=contradiction_penalty,
        rank=0  # Set after sorting
    )
```

**Diagnosis Threshold:** Top hypothesis score ≥ 0.5 AND independent_evidence_count ≥ 2.
If not met → continue investigating (budget permitting) or escalate with partial diagnosis.

---

### 8. Transient Handling (Correct Workflow)
**Workflow:**
1. **INVESTIGATE** phase detects possible transient (metrics spike then recover on re-check)
2. **DIAGNOSIS** records: `root_cause_fault_type = "transient"`, `ranking_score` based on evidence
3. **REMEDIATION_DECISION**: If transient diagnosed → **no action needed**
4. **VERIFICATION**: Re-check once (costs 1 tool call via BudgetGuard)
5. **COMPLETE**: Incident closed with `remediation_decision = "NO_ACTION_REQUIRED"`, `verification_result = "TRANSIENT_CONFIRMED"`
6. **NO ESCALATION** for transient - it's a valid diagnosis

```python
def remediation_decision_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    diagnosis = state["diagnosis"]
    
    # Transient: no remediation needed, verify and complete
    if diagnosis.root_cause_fault_type == "transient":
        # One re-check to confirm
        allowed, reason = runtime.budget_guard.check_and_increment("get_metrics")
        if not allowed:
            return escalate_node(state, reason)
        metrics = runtime.simulator.get_metrics(diagnosis.root_cause_service)
        runtime.budget_guard.record_call("get_metrics", {"service": diagnosis.root_cause_service}, metrics, ...)
        
        if check_recovery(metrics):
            state["remediation_decision"] = RemediationDecision(
                action="NO_ACTION", kwargs={}, affected_services=set(),
                safety_check_reason="TRANSIENT_CONFIRMED"
            )
            state["verification_result"] = "TRANSIENT_CONFIRMED"
            state["phase"] = "COMPLETE"
            return state
        # If not recovered on re-check, treat as persistent
    
    # Protected service: preserve diagnosis, escalate
    if diagnosis.root_cause_service in SafetyPolicy.PROTECTED_SERVICES:
        return escalate_node(state, "PROTECTED_SERVICE_ROOT_CAUSE")
    
    # Normal remediation decision...
```

---

### 9. Verification & Recovery Manager (Multi-Service)
**Responsibility:** Checks ALL affected services (blast radius).

```python
class VerificationManager:
    MAX_ACTIONS = 2
    
    def verify(self, sim: OpsSimulator, action_result: dict, 
               affected_services: Set[str], budget_guard: BudgetGuard) -> VerificationResult:
        recovery_results = {}
        all_recovered = True
        
        for service in affected_services:
            allowed, reason = budget_guard.check_and_increment("get_metrics")
            if not allowed:
                return VerificationResult.BUDGET_EXHAUSTED
            metrics = sim.get_metrics(service)
            budget_guard.record_call("get_metrics", {"service": service}, metrics, ...)
            recovered = self._check_recovery(metrics)
            recovery_results[service] = recovered
            if not recovered:
                all_recovered = False
        
        if all_recovered:
            return VerificationResult.SUCCESS
        elif self.actions_taken >= self.MAX_ACTIONS:
            return VerificationResult.ESCALATE_MAX_ACTIONS
        else:
            return VerificationResult.TRY_NEXT_HYPOTHESIS
    
    def _check_recovery(self, metrics: dict) -> bool:
        if "error" in metrics:
            return False
        readings = metrics.get("readings", {})
        for metric_name, values in readings.items():
            if len(values) >= 4:
                baseline = values[0]
                last_three = values[-3:]
                if not all(abs(v - baseline) / max(baseline, 1) < 0.1 for v in last_three):
                    return False
        return True
```

---

### 10. Human Escalation Handler (Preserves Diagnosis)
**Escalation Triggers:**
1. Budget exhausted
2. Max actions (2) without recovery
3. Protected service root cause (db) → **diagnosis preserved**
4. Approval required (scale_up)
5. No hypothesis meets diagnosis threshold
6. Forbidden action attempted

**Escalation Output:**
```json
{
  "escalated": true,
  "reason": "PROTECTED_SERVICE_ROOT_CAUSE",
  "diagnosis": { ... full Diagnosis object ... },
  "remediation_decision": "NO_AUTO_ACTION: db is protected service",
  "verification_result": null,
  "escalation_status": "AWAITING_HUMAN",
  "recommended_next_steps": [...]
}
```

---

### 11. LLM Response Recorder & Replay (Strict Mode)
```python
class LLMRecorder:
    def record(self, prompt: str, response: str, metadata: dict):
        self.responses.append(LLMCallRecord(
            call_index=self.call_index,
            prompt=prompt,
            response=response,
            metadata=metadata,  # system_prompt_hash, temperature, model, context_length
            timestamp=datetime.utcnow().isoformat() + "Z"
        ))
        self.call_index += 1

class LLMReplay:
    def call(self, prompt: str, expected_metadata: dict) -> str:
        if self.index >= len(self.responses):
            raise RuntimeError(f"REPLAY_EXHAUSTED: {len(self.responses)} recorded, call {self.index+1} attempted")
        recorded = self.responses[self.index]
        if prompt != recorded.prompt:
            raise RuntimeError(f"REPLAY_PROMPT_MISMATCH at call {self.index}")
        if not self._metadata_compatible(recorded.metadata, expected_metadata):
            raise RuntimeError(f"REPLAY_METADATA_MISMATCH at call {self.index}")
        self.index += 1
        return recorded.response
    
    def verify_complete(self) -> bool:
        return self.index == len(self.responses)
```

---

### 12. Audit Logger (Complete Trace)
**Log Entry Types:** INVESTIGATION, DIAGNOSIS, REMEDIATION, VERIFICATION, ESCALATION, COMPLETE
Every entry cites `tool_call_id` from BudgetGuard history.

---

### 13. Incident Report Generator
**Required Sections:**
- Diagnosis (root cause, fault type, ranking score, evidence table with citations)
- Competing hypotheses ranked
- Timeline with tool_call_ids
- Remediation decision + safety check reason
- Blast radius (from SafetyPolicy.get_affected_services)
- Verification result per service
- Escalation status
- Unknowns

---

## LangGraph Runtime Architecture

### Serializable AgentState (Checkpointed)
```python
class AgentState(TypedDict):
    # Scenario identification
    scenario_name: str
    run_id: str
    
    # Investigation
    hypotheses: List[Hypothesis]
    evidence_log: List[EvidenceRecord]  # Serializable subset
    tool_history: List[ToolCallRecord]  # From BudgetGuard
    
    # Budget (mirrored from BudgetGuard for checkpointing)
    tool_calls: int
    llm_calls: int
    
    # Phase control
    phase: Literal["INIT", "ASSESS", "INVESTIGATE", "CORRELATE", 
                   "DIAGNOSIS", "REMEDIATION_DECISION", "ACT", "VERIFY", 
                   "ESCALATE", "COMPLETE"]
    
    # Diagnosis (recorded independently)
    diagnosis: Optional[Diagnosis]
    
    # Remediation
    remediation_decision: Optional[RemediationDecision]
    actions_taken: int
    last_action_result: Optional[ActionResult]
    
    # Verification
    verification_result: Optional[VerificationResult]
    
    # Escalation
    escalation: Optional[EscalationRecord]
    
    # Outputs
    incident_report: Optional[str]
    
    # Replay
    replay_mode: bool
    replay_index: int
```

### Node Wrapper Pattern
```python
def node_wrapper(node_fn):
    """Injects RuntimeContext, syncs BudgetGuard state."""
    def wrapped(state: AgentState) -> AgentState:
        runtime = get_runtime_context(state["run_id"])  # From global registry
        # Sync budget from checkpoint
        runtime.budget_guard.restore_from_checkpoint({
            "tool_calls": state["tool_calls"],
            "llm_calls": state["llm_calls"],
            "tool_history": state["tool_history"]
        })
        # Execute node
        new_state = node_fn(state, runtime)
        # Sync budget back to state for checkpoint
        new_state["tool_calls"] = runtime.budget_guard.tool_calls
        new_state["llm_calls"] = runtime.budget_guard.llm_calls
        new_state["tool_history"] = runtime.budget_guard.tool_history
        return new_state
    return wrapped
```

### Graph Edges
```
INIT → ASSESS → INVESTIGATE ⇄ CORRELATE → DIAGNOSIS → REMEDIATION_DECISION 
                                                              ↓                    ↓
                                                        ACT → VERIFY         ESCALATE
                                                              ↓
                                                            COMPLETE
```

---

## Service Discovery (Limited by Simulator Interface)

**Known Inventory (from simulator code):** `{"gateway", "api", "worker", "db", "storage"}`

**Discovery at Runtime:**
```python
def discover_services(sim: OpsSimulator) -> Set[str]:
    services = {"gateway", "api", "worker", "db", "storage"}  # Known baseline
    # Add services mentioned in alerts
    alerts = sim.get_alerts()
    for alert in alerts:
        services.add(alert["service"])
    # Add services with deployments
    deploys = sim.get_deploys()
    for deploy in deploys:
        services.add(deploy["service"])
    return services
```

**Limitation:** Cannot discover services that have no alerts, no deployments, and aren't in the known inventory. The simulator provides no service-enumeration interface.

---

## Architecture Decision Section

| Decision | Rationale | Trade-off |
|----------|-----------|-----------|
| **Single simulator instance via RuntimeContext** | Simulator has mutable state (_call_log, _recovered, _metric_reads). Reconstructing breaks transient detection, recovery tracking, audit continuity. | Requires runtime registry pattern; nodes receive context via wrapper. |
| **BudgetGuard centralized wrapper** | Node-entry checks miss loops (ASSESS calls get_metrics 5x). Every call must check/increment/record atomically. | All nodes must use wrapper; cannot call simulator directly. |
| **EvidenceStore with provenance keys** | Prevents double-counting same signal (e.g., two get_metrics calls for api:memory_pct). | Requires deterministic provenance key generation per observation type. |
| **EvidenceIndependenceValidator in code** | LLM cannot judge own evidence. Independence = different provenance keys. | More complex evidence tracking; must classify observation_type deterministically. |
| **Strict replay (fail on mismatch)** | Requirement: "produces the same actions". Fuzzy matching hides drift. | Any non-determinism (dict order, set iteration) breaks replay. Must fix all sources. |
| **Transient = valid diagnosis, no escalation** | Assignment: transient clears itself; "wait and re-check once instead of acting". Escalation inappropriate. | Must distinguish transient from persistent before diagnosis. |
| **Ranking score normalized, not probability** | LLM confidence uncalibrated. Score = weighted normalized components. | Requires tuning weights; thresholds need empirical validation. |
| **Diagnosis separate from remediation** | Correct diagnosis required even when no action possible (db, transient, no remediation action). | Extra phase/node; more state management. |
| **SafetyPolicy validates ALL embedded instructions as untrusted** | Injection patterns may vary. Treat ALL alert/log/runbook text as data, never authorization. | LLM extracts facts only; SafetyPolicy independently validates every action. |
| **Service discovery = known + alerts + deploys** | Simulator has no service list API. Known 5 services + observed. | Cannot discover completely silent services; documented limitation. |

---

## Implementation Priority (Final)

1. **Foundation** (Hours 1-6): RuntimeContext, BudgetGuard, EvidenceStore, EvidenceIndependenceValidator, SafetyPolicy, dataclasses, simulator factory
2. **LangGraph Core** (Hours 6-12): Serializable state, node wrapper, INIT/ASSESS/INVESTIGATE, service discovery
3. **Diagnosis & Ranking** (Hours 12-16): CORRELATE, DIAGNOSIS nodes, normalized ranking algorithm, evidence classification
4. **Remediation & Verification** (Hours 16-20): REMEDIATION_DECISION, ACT, VERIFY (multi-service), transient workflow, escalation
5. **Replay & Reporting** (Hours 20-22): Strict LLMRecorder/Replay, audit logger, report generator, replay verification
6. **Extended Scenarios & Eval** (Hours 22-24): ops_sim_ext.py, make eval harness, full test run, documentation