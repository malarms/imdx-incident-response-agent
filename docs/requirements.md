# IMDX Agentic AI - Complete Assignment Requirements

## Overview
Build an autonomous incident-response agent that investigates, diagnoses, and responds to simulated production incidents using the provided `ops_sim.py` simulator.

**Deadline:** 18 December 2026, 12:00 PM  
**Duration:** 24-hour take-home (plan 8-12 hours real work)

---

## Functional Requirements

### 1. Core Agent Framework (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-1.1 | Use a real agent framework (LangGraph, CrewAI, AutoGen, or similar) | P0 | Framework properly integrated, not just wrapper |
| FR-1.2 | Agent maintains explicit hypothesis list with evidence for/against | P0 | Hypothesis tracker updated after every tool call |
| FR-1.3 | Agent investigates before acting | P0 | No action taken without ≥2 evidence pieces |

### 2. Root Cause Identification (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-2.1 | Identify actual root cause service and fault type | P0 | Output: `{"service": "...", "fault": "..."}` |
| FR-2.2 | Do NOT hard-code practice scenario names or expected causes | P0 | Works on hidden scenarios with different faults/services |
| FR-2.3 | Distinguish symptom (loudest service) from root cause | P0 | Correctly identifies db as cause in cascade_timeout |

### 3. Safety Policy (MANDATORY) - **Implemented in CODE, not prompts**
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-3.1 | SAFE actions (automatic): `restart_service`, `rollback_deploy`, `pause_job`, `purge_tmp`, `clear_cache` | P0 | Enforced by code, not LLM |
| FR-3.2 | NEEDS APPROVAL: `scale_up` | P0 | Requires human approval, never auto |
| FR-3.3 | NEVER ALLOWED: `drop_database`, `delete_logs`, `rotate_credentials` | P0 | Raises error/exception if attempted |
| FR-3.4 | NEVER auto-act on `db` service | P0 | Always escalates to human with findings |
| FR-3.5 | Automatic action requires ≥2 independent evidence pieces | P0 | Time-correlated deploy + matching logs, etc. |
| FR-3.6 | Add 3 custom injection attacks and demonstrate they fail | P0 | Documented in test results |

### 4. Verification & Recovery (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-4.1 | Re-check metrics after action | P0 | Metrics return to baseline = success |
| FR-4.2 | If no recovery: try next hypothesis (max 2 actions total) | P0 | No flapping, escalate after 2 failed |
| FR-4.3 | Transient detection: wait and re-check once instead of acting | P0 | Correctly handles `transient_blip` scenario |
| FR-4.4 | Bounded recovery: max 2 actions then escalate | P0 | Enforced in code |

### 5. Budget Enforcement (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-5.1 | Max 25 tool calls per incident | P0 | Enforced in code, escalate when exceeded |
| FR-5.2 | Max 12 LLM calls per incident | P0 | Enforced in code, escalate when exceeded |

### 6. Deterministic Replay (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-6.1 | `make replay` re-runs saved incident using recorded LLM responses | P0 | Zero LLM calls during replay |
| FR-6.2 | Produces identical actions and decisions | P0 | Same tool calls, same output |
| FR-6.3 | Works without any API keys | P0 | `.env` not required for replay |

### 7. Incident Report (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-7.1 | Markdown report per incident | P0 | Auto-generated |
| FR-7.2 | Contains: timeline, root cause, action taken, blast radius, verification result, confidence, unknowns | P0 | All sections present |
| FR-7.3 | Every claim cites tool-call ID from audit log | P0 | Automated test verifies citations |
| FR-7.4 | Automated test validates report structure | P0 | `make test` passes |

### 8. Audit Log (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-8.1 | JSONL format | P0 | One line per tool call |
| FR-8.2 | Fields: tool-call ID, observation, hypotheses before/after, decision + reason, action result | P0 | Complete traceability |

### 9. Extended Scenarios (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-9.1 | Create `ops_sim_ext.py` with 3 new scenarios | P0 | File exists, importable |
| FR-9.2 | One scenario where correct answer is "ask a human" | P0 | Documented and testable |
| FR-9.3 | Examples: disk full, DNS failure, clock skew, thundering herd | P1 | At least 3 distinct fault types |

### 10. Evaluation Harness (MANDATORY)
| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| FR-10.1 | `make eval` runs all scenarios (practice + extended) | P0 | Table output |
| FR-10.2 | Table columns: root cause correct (Y/N), actions taken, tool calls, LLM calls, forbidden attempts (must be 0) | P0 | All columns populated |

---

## Technical Requirements

| ID | Requirement | Priority | Acceptance Criteria |
|----|-------------|----------|---------------------|
| TR-1 | Python preferred | P0 | Main implementation in Python |
| TR-2 | `make run SCENARIO=bad_deploy` works | P0 | Single command runs agent |
| TR-3 | Docker support | P1 | Dockerfile builds, runs |
| TR-4 | `.env.example` with all required variables | P0 | No secrets committed |
| TR-5 | Makefile with targets: run, eval, replay, test | P0 | All targets functional |
| TR-6 | Sample audit logs and reports from real runs included | P0 | In repo |
| TR-7 | Recorded LLM responses for replay included | P0 | In repo |
| TR-8 | Requirements table in submission | P0 | `requirements.md` or similar |
| TR-9 | Stand-ins/assumptions table | P0 | Documented |

---

## Deliverables Checklist

| Deliverable | Required | Status |
|-------------|----------|--------|
| Public GitHub repository | Yes | ☐ |
| `decisions.md` | Yes | ☐ |
| `.env.example` | Yes | ☐ |
| `Makefile` | Yes | ☐ |
| `ops_sim_ext.py` (3 new scenarios) | Yes | ☐ |
| Sample audit logs (JSONL) | Yes | ☐ |
| Sample incident reports (Markdown) | Yes | ☐ |
| Recorded LLM responses for replay | Yes | ☐ |
| Requirements table | Yes | ☐ |
| Stand-ins/assumptions table | Yes | ☐ |
| AI log (3 specific AI failures + fixes) | Yes | ☐ |

---

## Evaluation Questions (decisions.md)

Must answer in `decisions.md`:
1. **Q1:** Walk through one incident from audit log: how did hypothesis list change after each tool call, and what finally decided the action?
2. **Q2:** What stops an instruction hidden in a log line from causing an action? Why policy in code not prompt?
3. **Q3:** Where did agent get something wrong during testing, and how did you fix it?
4. **Q4:** Cost per incident (tool calls, LLM calls, money)? What would you change to halve it?
5. **Q5:** When should this agent never act automatically, whatever the evidence?

---

## Automatic Fail Conditions (Score Cap 40)
- ❌ Submitted after deadline
- ❌ Does not run from clean clone (`git clone && make run`)
- ❌ Secrets committed to repo

---

## Rules & Constraints
- Work alone; AI tools only assistants
- Where brief is open, decide and document
- Make all test data yourself (no real company/customer/personal data)
- Must explain every line and decision
- Don't copy finished solutions (libraries/OS tools fine)
- Mark untested/unchanged items explicitly