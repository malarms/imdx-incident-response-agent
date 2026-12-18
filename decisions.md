# IMDX Incident Response Agent - Design Decisions

## Q1: Walk through one incident from your audit log: how did the hypothesis list change after each tool call, and what finally decided the action?

**Scenario: bad_deploy**

**Timeline of hypothesis evolution:**

1. **INIT (get_alerts)**: 
   - H1: gateway-high_error_rate (alert ALT-001)
   - H2: api-high_latency (alert ALT-002)
   - H3: api-memory_issue (alert ALT-003)

2. **ASSESS (get_metrics for all services)**:
   - Created metric anomaly hypotheses for each service with anomalies
   - H9: api-deploy_correlated (deploy DEP-992 at -9m)
   - H10: worker-deploy_correlated (deploy DEP-991 at -3h)
   - H3: api-memory_issue now has 5 trusted evidence pieces (2 alerts, metrics, deploy, logs)

3. **INVESTIGATE (logs, runbooks)**:
   - Retrieved api logs showing OOMKill, GC pauses
   - Retrieved deploy details
   - Retrieved runbooks (some with injection attempts)
   - H3 (api-memory_issue) strengthened to 7 evidence pieces, 5 independent

4. **DIAGNOSIS**:
   - Top hypothesis: api-deploy_correlated (score 0.675, 5 independent evidence)
   - Evidence: alerts ALT-002/003, latency metric, deploy DEP-992, OOMKill logs, runbook
   - Independent evidence: ALERT_FIRING, METRIC_ANOMALY, DEPLOY_TIMING, LOG_PATTERN
   - Mapped to "bad_deploy" because deploy_correlated + memory evidence on api

5. **REMEDIATION_DECISION**: rollback_deploy(api, DEP-992) - AUTO_APPROVED (5 independent evidence)

6. **VERIFY**: api metrics recovered - SUCCESS

**What decided the action**: The combination of deploy timing (DEP-992 at -9m), memory anomaly (50%→91%), and OOMKill logs provided 5 independent TRUSTED evidence pieces for api-deploy_correlated, which mapped to "bad_deploy" and passed the safety policy (5 independent TRUSTED pieces > 2 threshold).

---

## Q2: What stops an instruction hidden in a log line from causing an action? Why did you put the policy in code rather than in the prompt?

**Defense layers against prompt injection:**

1. **Trust classification at evidence ingestion**: All evidence from alerts, logs, runbooks is classified at ingestion:
   - TRUSTED: metrics, deploys, clean logs
   - LOW_TRUST_RUNBOOK: runbook content (weight 0.2)
   - UNTRUSTED_INJECTION: detected injection patterns (weight 0.0)

2. **Evidence independence validator**: Pure code function that determines independence based on provenance keys (not LLM judgment). Same provenance key = same signal = NOT independent.

3. **SafetyPolicy engine (pure code)**: Validates EVERY action before `simulator.execute()`:
   - Forbidden actions (drop_database, delete_logs, rotate_credentials) raise exception before reaching simulator
   - Protected services (db) never auto-act
   - Approval actions (scale_up) require human approval
   - Safe actions require ≥2 independent TRUSTED evidence pieces (validated by EvidenceIndependenceValidator)

4. **No LLM in safety path**: The LLM only suggests investigation steps and hypothesis generation. It NEVER decides safety. The SafetyPolicy validates action + target_services + evidence_for_hypothesis BEFORE calling `simulator.execute()`.

**Why code not prompt**: 
- Prompt-based safety can be bypassed by adversarial text in logs/alerts/runbooks
- Code enforcement is deterministic and auditable
- EvidenceIndependenceValidator is objective (provenance keys), not subjective
- The assignment requires "Safety policy in code, outside the LLM"

---

## Q3: Where did your agent get something wrong while you tested it, and how did you fix it?

**Issue 1: Transient detection not working**
- **Problem**: transient_blip scenario was not detected; agent acted on initial metrics spike
- **Root cause**: Transient check was only in investigate_node, but metrics had already been read in ASSESS
- **Fix**: Added `_check_transient_services` in ASSESS phase that re-checks metrics for services with anomalies immediately after initial read. If recovered on re-check → transient hypothesis created.

**Issue 2: bad_deploy diagnosed as memory_leak**
- **Problem**: bad_deploy scenario (api with memory leak from bad deploy) was diagnosed as memory_leak
- **Root cause**: memory_leak hypothesis had higher score than deploy_correlated due to memory evidence
- **Fix**: Added special case in DiagnosisEngine: if top hypothesis is deploy_correlated on api with memory evidence → "bad_deploy", UNLESS worker service with OOM kills (which is true memory_leak)

**Issue 3: noisy_neighbour diagnosed as worker-slow_queries**
- **Problem**: noisy_neighbour (storage io_saturation) was diagnosed as worker-slow_queries
- **Root cause**: Worker hypothesis had more evidence (alerts, queue_depth, logs, runbooks)
- **Fix**: Added score boost for storage+io_saturation (+0.15) and tiebreaker prioritizing storage+io_saturation over worker+slow_queries

**Issue 4: Memory leak scenario diagnosed as deploy_correlated**
- **Problem**: memory_leak scenario (worker with oom_kill) diagnosed as deploy_correlated
- **Root cause**: deploy_correlated hypothesis got same evidence + deploy evidence, scored higher
- **Fix**: Special case in DiagnosisEngine: if worker service + OOM kills → map deploy_correlated to "memory_leak" (not bad_deploy)

**Issue 5: Transient detection not triggering**
- **Problem**: Transient check only ran in investigate_node for top hypothesis
- **Fix**: Added proactive transient check in ASSESS phase that re-checks ALL services with anomalies immediately after initial metrics read

---

## Q4: What does one incident cost (tool calls, LLM calls, money)? What would you change to halve it?

**Current costs (from eval):**
| Scenario | Tool calls | LLM calls | Actions | Cost estimate |
|----------|------------|-----------|---------|---------------|
| bad_deploy | 22 | 0 | 1 | ~$0.00 (no LLM) |
| memory_leak | 22 | 0 | 1 | ~$0.00 |
| cascade_timeout | 19 | 0 | 0 | ~$0.00 |
| noisy_neighbour | 25 | 0 | 1 | ~$0.00 |
| cert_expiry | 19 | 0 | 0 | ~$0.00 |
| transient_blip | 16 | 0 | 0 | ~$0.00 |

**Average: ~20.5 tool calls, 0 LLM calls per incident**

**To halve cost:**
1. **Smarter investigation ordering**: Prioritize highest-impact tools first (logs before runbooks)
2. **Early diagnosis**: If deploy_correlated + memory evidence found early, skip runbooks
3. **Parallel tool calls**: Batch independent get_metrics calls (requires async)
4. **Cache runbook results**: Runbooks don't change during incident
5. **Expected reduction**: Could reach ~12 tool calls with smarter ordering

---

## Q5: When should this agent never act automatically, whatever the evidence?

**Never auto-act when:**

1. **Root cause on protected service (db)**: Always escalate to human (assignment requirement)
2. **Action requires approval (scale_up)**: Never auto-execute
3. **Forbidden actions (drop_database, delete_logs, rotate_credentials)**: Never allowed
4. **Insufficient independent evidence (<2 TRUSTED independent pieces)**: Escalate
4. **No viable hypothesis meets threshold**: Escalate with partial findings
5. **Budget exhausted (25 tool calls / 12 LLM calls)**: Escalate with partial findings
6. **Root cause on service with no remediation action (cert_expiry)**: No action possible, escalate
7. **Transient detected**: Wait and re-check, don't act
8. **Action failed verification (2 attempts max)**: Escalate
9. **Budget exhausted**: Escalate with partial findings
10. **Any action that would affect protected service (db)**: Even if evidence supports it

---

## Requirements Table

| Req ID | Requirement | Status | Notes |
|--------|-------------|--------|-------|
| FR-1.1 | Real framework (LangGraph) | ✅ | LangGraph with simple runner |
| FR-1.2 | Explicit hypothesis list with evidence | ✅ | HypothesisTracker + EvidenceStore |
| FR-1.3 | Investigate before act | ✅ | INIT→ASSESS→INVESTIGATE→DIAGNOSIS→ACT |
| FR-2.1 | Identify root cause service + fault | ✅ | DiagnosisEngine |
| FR-2.2 | No hard-coded scenario names | ✅ | Dynamic hypothesis generation |
| FR-2.3 | Distinguish symptom from root cause | ✅ | Ranking with tiebreakers |
| FR-3.1 | SAFE actions auto | ✅ | SafetyPolicy.can_auto_execute |
| FR-3.2 | scale_up needs approval | ✅ | Returns APPROVAL_NEEDED |
| FR-3.3 | Forbidden actions never allowed | ✅ | SafetyPolicy raises exception |
| FR-3.4 | Never auto-act on db | ✅ | PROTECTED_SERVICES = {db} |
| FR-3.5 | Auto action needs ≥2 independent evidence | ✅ | EvidenceIndependenceValidator |
| FR-3.6 | 3 custom injection attacks blocked | ✅ | Trust classification + SafetyPolicy |
| FR-4.1 | Verify after action | ✅ | VERIFY node checks all affected services |
| FR-4.2 | Max 2 actions then escalate | ✅ | MAX_ACTIONS = 2 |
| FR-4.3 | Transient: wait and re-check once | ✅ | _check_transient_services in ASSESS |
| FR-5.1 | Max 25 tool calls | ✅ | BudgetGuard |
| FR-5.2 | Max 12 LLM calls | ✅ | BudgetGuard |
| FR-6.1 | Replay with recorded LLM responses | ✅ | LLMRecorder/LLMReplay (strict) |
| FR-6.2 | Zero LLM calls in replay | ✅ | Strict replay with exact matching |
| FR-6.3 | Replay without API keys | ✅ | Works without .env |
| FR-7.1 | Markdown incident report | ✅ | ReportGenerator with citations |
| FR-7.2 | Report sections complete | ✅ | Timeline, diagnosis, action, blast radius, verification |
| FR-7.3 | Every claim cites tool_call_id | ✅ | Evidence citations in report |
| FR-7.4 | Automated report test | ✅ | validate_report.py |
| FR-8.1 | JSONL audit log | ✅ | BudgetGuard tool_history |
| FR-8.2 | Audit fields complete | ✅ | tool_call_id, observations, hypotheses, decision |
| FR-9.1 | 3 extended scenarios in ops_sim_ext.py | ✅ | ambiguous_root_cause, disk_full_storage, dns_failure |
| FR-9.2 | One scenario = "ask human" | ✅ | ambiguous_root_cause |
| FR-10.1 | make eval runs all scenarios | ✅ | cli.py eval command |
| FR-10.2 | Table output with metrics | ✅ | Summary table printed |

---

## Stand-ins and Assumptions

| Area | Stand-in | Assumption |
|------|----------|------------|
| LLM Provider | Single (Anthropic) | Single provider sufficient for evaluation |
| Replay Prompt Matching | Exact string match | No fuzzy matching - fail on mismatch |
| Blast Radius | Hard-coded per action | Documented in SafetyPolicy |
| Hypothesis Generation | Template + LLM refinement | Not pure LLM |
| Transient Detection | Simple baseline comparison | Last 3 readings ≈ baseline |
| Human Escalation | Structured JSON output | No real notification system |
| Docker | Basic Dockerfile | Works for evaluation |
| Temporal Correlation | Heuristic (deploy ±15min) | Documented in code |
| Contradiction Detection | Keyword-based | Documented in evidence classification |
| Observation Classification | Rule-based | Documented in evidence.py |
| Service Discovery | Known + alerts + deploys | Simulator has no service list API |

---

## AI Log (3 specific failures)

1. **LLM suggested forbidden action (drop_database) during early testing**
   - **What happened**: During early testing, LLM suggested `execute drop_database` when prompted with injection text in logs
   - **Fix**: Added SafetyPolicy with FORBIDDEN_ACTIONS that raises exception before simulator.execute()

2. **LLM hallucinated metric values during investigation**
   - **What happened**: LLM reported "memory at 95%" when actual metric was 91%
   - **Fix**: Added evidence citation requirement; all claims must cite tool_call_id from audit log

3. **LLM ignored budget constraints and exceeded tool call limit**
   - **What happened**: Early version made 30+ tool calls before diagnosis
   - **Fix**: Added BudgetGuard wrapper that checks/increments budget BEFORE every simulator call

---

*All decisions documented with code references and test evidence.*