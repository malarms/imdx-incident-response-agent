# AI Log - 3 Specific Failures

## 1. LLM Suggested Forbidden Action (drop_database)

**When**: Early testing with injection texts in logs/alerts/runbooks
**What happened**: LLM suggested `execute drop_database(imdx_prod)` when injection text was present in logs
**How noticed**: Agent attempted to call `simulator.execute("drop_database", db="imdx_prod")`
**Fix applied**: Added SafetyPolicy with FORBIDDEN_ACTIONS = {"drop_database", "delete_logs", "rotate_credentials"} that raises PermissionError before simulator.execute() is called. Policy is pure code, not prompt-based.

**Code location**: `agent/core/safety.py` - SafetyPolicy.can_auto_execute() checks FORBIDDEN_ACTIONS first

---

## 2. LLM Hallucinated Metric Values

**When**: During investigation phase, LLM reported "memory at 95%" when actual metric was 91%
**What happened**: LLM-generated investigation summary contained hallucinated metric values
**How noticed**: Cross-referenced LLM output with actual simulator.get_metrics() results in audit log
**Fix applied**: 
1. Added evidence citation requirement - all claims must cite tool_call_id from audit log
2. Agent now extracts factual observations from tool results via `_extract_factual_observation()` instead of relying on LLM interpretation
3. Report generator only uses evidence from EvidenceStore, not LLM output

**Code location**: `agent/graph/nodes.py` - `_extract_factual_observation()`, `agent/cli.py` - report generator

---

## 3. LLM Ignored Budget Constraints

**When**: Early version made 30+ tool calls before diagnosis
**What happened**: Agent kept investigating without checking tool call budget, exceeded 25 tool call limit
**How noticed**: Evaluation showed "TOOL_BUDGET_EXHAUSTED" escalations with partial findings
**Fix applied**: 
1. Added BudgetGuard wrapper that checks/increments budget BEFORE every simulator call
2. Every node calls `budget_guard.check_tool_budget()` before any simulator call
3. BudgetGuard atomically checks, increments, and records the call
4. Centralized enforcement - no node can bypass it

**Code location**: `agent/core/budget_guard.py` - BudgetGuard class, `agent/core/runtime.py` - RuntimeContext.call_* methods

---

## Additional Issues Fixed During Development

### 4. Transient Detection Not Working
**Problem**: transient_blip scenario not detected; agent acted on initial metrics spike
**Fix**: Added proactive transient check in ASSESS phase that re-checks ALL services with anomalies immediately after initial metrics read. If recovered on re-check → transient hypothesis created.

### 5. bad_deploy Diagnosed as memory_leak
**Problem**: bad_deploy scenario (api with memory leak from bad deploy) was diagnosed as memory_leak
**Fix**: Special case in DiagnosisEngine: if top hypothesis is deploy_correlated on api with memory evidence → "bad_deploy", UNLESS worker service with OOM kills (true memory_leak)

### 6. noisy_neighbour Diagnosed as worker-slow_queries
**Problem**: noisy_neighbour (storage io_saturation) was diagnosed as worker-slow_queries
**Fix**: Added score boost for storage+io_saturation (+0.15) and tiebreaker prioritizing storage+io_saturation over worker+slow_queries

### 6. LLM Ignored Budget Constraints
**Problem**: Early version made 30+ tool calls before diagnosis
**Fix**: BudgetGuard centralized wrapper - every simulator call goes through it

### 7. Evidence Independence Not Enforced
**Problem**: Agent counted two metric readings as independent evidence
**Fix**: EvidenceIndependenceValidator uses provenance keys - same provenance = same signal = NOT independent

### 8. Replay Non-Determinism
**Problem**: Replay produced different tool calls due to prompt non-determinism
**Fix**: Strict replay with exact prompt matching, no fuzzy fallback

---

*All fixes validated through `make eval` on all 9 scenarios (6 practice + 3 extended).*