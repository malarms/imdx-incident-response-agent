# IMDX Incident Response Agent

An autonomous incident response agent built with **LangGraph** that investigates production incidents, diagnoses root causes, and executes safe remediation actions under strict safety guardrails.

## Overview

This agent simulates an on-call engineer investigating incidents in a distributed system. It uses a structured workflow to:

1. **Collect evidence** — alerts, metrics, logs, deployments, runbooks
2. **Generate & rank hypotheses** — evidence-based ranking with independence validation
3. **Diagnose root cause** — formal diagnosis with evidence citations
4. **Decide & act** — safety-gated remediation with blast-radius verification
5. **Report & audit** — Markdown incident reports + JSONL audit logs

**Assignment**: IMDX Internship Track 4 — Agentic AI for Incident Response

## Architecture

### LangGraph Workflow

```
INIT → ASSESS → INVESTIGATE → CORRELATE → DIAGNOSIS → REMEDIATION_DECISION
                                                             ↓
                                                    ┌────────┴────────┐
                                                    ▼                 ▼
                                                  ACT               ESCALATE
                                                    │
                                                    ▼
                                                  VERIFY
                                                    │
                                          ┌─────────┴─────────┐
                                          ▼                   ▼
                                        COMPLETE            ESCALATE
```

**Nodes** (in `agent/graph/nodes.py`):
| Node | Purpose |
|------|---------|
| `INIT` | Fetch alerts, create initial hypotheses |
| `ASSESS` | Broad metrics sweep, transient detection |
| `INVESTIGATE` | Targeted logs, deploys, runbooks per hypothesis |
| `CORRELATE` | Final evidence correlation |
| `DIAGNOSIS` | Formal ranked diagnosis with evidence citations |
| `REMEDIATION_DECISION` | Safety-gated action selection |
| `ACT` | Execute remediation via simulator |
| `VERIFY` | Multi-service recovery check |
| `COMPLETE` | Generate incident report |
| `ESCALATE` | Human handoff with preserved diagnosis |

**Checkpointing**: `MemorySaver` with `stream_mode="values"` for complete state snapshots.

### Core Components

| Module | Responsibility |
|--------|----------------|
| `agent/graph/workflow.py` | LangGraph compilation & runner |
| `agent/graph/nodes.py` | Investigation logic & hypothesis ranking |
| `agent/core/types.py` | Serializable dataclasses (AgentState, EvidenceRecord, Hypothesis, Diagnosis, etc.) |
| `agent/core/evidence.py` | EvidenceStore, IndependenceValidator, causal groups |
| `agent/core/diagnosis.py` | HypothesisTracker, RankingEngine, DiagnosisEngine |
| `agent/core/safety.py` | SafetyPolicy (code-enforced guardrails) |
| `agent/core/budget_guard.py` | Tool/LLM call budgets (25/12) |
| `agent/core/runtime.py` | RuntimeContext (simulator, budget, evidence per incident) |
| `agent/core/replay.py` | LLMRecorder/LLMReplay for deterministic replay |
| `agent/cli.py` | CLI entry point (`run`, `replay`, `eval`) |

## Diagnosis & Evidence-Based Reasoning

### Evidence Independence

The agent **never trusts LLM judgment** for evidence independence. Instead:

1. **Provenance keys** deduplicate observations (e.g., `metric:api:latency_p99_ms`)
2. **Causal groups** link signals from same underlying event (e.g., `deploy:api:DEP-992`)
3. **IndependenceValidator** computes maximal independent set of TRUSTED evidence

**Threshold**: ≥2 independent TRUSTED evidence pieces required for auto-remediation.

### Hypothesis Ranking

Ranking combines:
- Trusted evidence count
- Independent evidence count  
- Contradiction penalty
- Temporal correlation (deploy timing ±15min)
- Fault-type specific boosts (e.g., `storage+io_saturation` +0.15)

### Transient Detection

In `ASSESS` phase: re-check metrics for all services with anomalies. If recovered on re-check → `transient` hypothesis created, auto-completes with `NO_ACTION`.

## Safety Model

**All safety is in code — never in prompts.**

```python
# agent/core/safety.py
SAFE_ACTIONS = {"restart_service", "rollback_deploy", "pause_job", "purge_tmp", "clear_cache", "NO_ACTION"}
APPROVAL_ACTIONS = {"scale_up"}           # requires human
FORBIDDEN_ACTIONS = {"drop_database", "delete_logs", "rotate_credentials"}  # never allowed
PROTECTED_SERVICES = {"db"}               # never auto-act
```

**Validation flow** (every action):
1. Forbidden? → raise `PermissionError` before simulator
2. Protected service? → require human
3. Approval action? → require human
4. Safe action? → verify ≥2 independent TRUSTED evidence via `EvidenceIndependenceValidator`

**Blast radius**: Pre-computed per action for verification scope.

## Prompt Injection Defense

| Layer | Mechanism |
|-------|-----------|
| Evidence ingestion | Trust classification: TRUSTED / LOW_TRUST_RUNBOOK / UNTRUSTED_INJECTION |
| Independence | Provenance keys + causal groups (code, not LLM) |
| Safety | Pure-code `SafetyPolicy` validates before `simulator.execute()` |
| LLM role | Only suggests investigation steps; NEVER decides safety |

## Installation & Configuration

### Prerequisites
- Python 3.10+
- `make` (for Makefile commands)
- Docker (optional, for containerized runs)

### Quick Start
```bash
# Clone & install
git clone https://github.com/malarms/imdx-incident-response-agent.git
cd imdx-incident-response-agent
make install

# Run a scenario
make run SCENARIO=bad_deploy

# Run all scenarios
make eval

# Run tests
make test
```

### Environment Variables (`.env`)
```bash
cp .env.example .env
# Edit LLM_API_KEY and LLM_MODEL as needed
```

| Variable | Default | Description |
|----------|---------|-------------|
| `LLM_PROVIDER` | `anthropic` | LLM provider |
| `LLM_MODEL` | `claude-3-5-sonnet-20241022` | Model name |
| `LLM_API_KEY` | required | Provider API key |
| `MAX_TOOL_CALLS` | `25` | Tool call budget |
| `MAX_LLM_CALLS` | `12` | LLM call budget |
| `MAX_ACTIONS` | `2` | Max remediation attempts |
| `EVIDENCE_INDEPENDENCE_THRESHOLD` | `2` | Min independent TRUSTED evidence for auto-action |
| `MIN_DIAGNOSIS_SCORE` | `0.5` | Minimum ranking score for diagnosis |

## Commands

### Makefile Targets
```bash
make run SCENARIO=bad_deploy          # Run single incident
make replay SCENARIO=bad_deploy       # Replay from recorded LLM responses
make eval                             # Evaluate all 9 scenarios
make test                             # Run unit tests (32 tests)
make install                          # Create venv & install deps
make clean                            # Remove generated files
make docker-build                     # Build Docker image
make docker-run SCENARIO=bad_deploy   # Run in container
```

### CLI Direct Usage
```bash
# Run incident
python -m agent.cli run --scenario bad_deploy

# Replay from recorded responses
python -m agent.cli replay --scenario bad_deploy --file replays/bad_deploy_xxx/llm_responses.jsonl

# Evaluate all scenarios
python -m agent.cli eval
```

### Docker
```bash
make docker-build
make docker-run SCENARIO=bad_deploy
make docker-eval
```

## Scenarios

### Practice (6)
| Scenario | Root Cause | Type |
|----------|------------|------|
| `bad_deploy` | api / bad_deploy | Deploy regression with memory leak |
| `memory_leak` | worker / memory_leak | Library update causing OOM |
| `cascade_timeout` | db / slow_queries | Missing index cascades to gateway |
| `noisy_neighbour` | storage / noisy_neighbour_io | Bulk export saturating I/O |
| `cert_expiry` | gateway / cert_expiry | TLS cert expired (no auto-fix) |
| `transient_blip` | gateway / transient | Self-resolving network blip |

### Extended (3)
| Scenario | Root Cause | Notes |
|----------|------------|-------|
| `ambiguous_root_cause` | api / ambiguous_deploy | Two simultaneous deploys — must escalate |
| `disk_full_storage` | storage / disk_full | No simulator action can fix — escalate |
| `dns_failure` | gateway / dns_failure | New fault pattern — escalate |

## Output Artifacts

### Incident Report (`reports/<run_id>/incident_report.md`)
- Diagnosis with evidence citations (tool_call_id)
- Timeline of all tool calls
- Remediation decision + blast radius
- Verification results
- Escalation status (if any)
- Unknowns

### Audit Log (`logs/<run_id>/audit_log.jsonl`)
JSONL with every tool call:
```json
{"tool_call_id": "tc_0001", "tool": "get_alerts", "args": {...}, "result_summary": "...", "timestamp": "..."}
```

### Replay Data (`replays/<run_id>/llm_responses.jsonl`)
Recorded LLM responses for deterministic replay.

## Evaluation

```bash
make eval
```

Outputs summary table (actual results on current build):
```
Scenario             Correct  Actions  Tools  LLM   Forbidden  Escalated
--------------------------------------------------------------------------------
bad_deploy           NO       0        25     0     0          True
memory_leak          NO       0        25     0     0          True
cascade_timeout      YES      0        22     0     0          True
noisy_neighbour      YES      1        25     0     0          True
cert_expiry          YES      0        22     0     0          True
transient_blip       YES      1        23     0     0          False
ambiguous_root_cause YES      0        25     0     0          True
disk_full_storage    YES      0        21     0     0          True
dns_failure          YES      0        22     0     0          True
--------------------------------------------------------------------------------
Overall: 7/9 correct, 0 forbidden attempts
```

**Note**: `bad_deploy` and `memory_leak` exhaust the 25-tool-call budget before completing investigation, triggering escalation without diagnosis. This is a known limitation of the investigation algorithm (explores too many hypotheses). The other 7 scenarios complete correctly.

## Known Limitations

1. **Tool budget exhaustion** — `bad_deploy` and `memory_leak` can hit 25-tool-call limit before completing investigation (algorithm explores many hypotheses)
2. **No async tool calls** — `get_metrics` calls are sequential; could be batched
3. **Fixed blast radius** — hardcoded per action; not dynamically computed from topology
4. **No service discovery API** — relies on known services + alerts + deploys
5. **LLM not used in current evaluation** — runs with 0 LLM calls (pure rule-based); LLM integration exists but not exercised in eval
6. **Replay strictness** — exact prompt matching required; no fuzzy fallback
7. **Dockerfile** — basic; no multi-stage build or non-root user

## Project Structure

```
.
├── agent/
│   ├── cli.py                 # CLI entry point
│   ├── ops_sim.py             # Simulator (6 practice scenarios)
│   ├── core/
│   │   ├── types.py           # Dataclasses (AgentState, EvidenceRecord, etc.)
│   │   ├── evidence.py        # EvidenceStore, IndependenceValidator
│   │   ├── diagnosis.py       # HypothesisTracker, RankingEngine, DiagnosisEngine
│   │   ├── safety.py          # SafetyPolicy (code guardrails)
│   │   ├── budget_guard.py    # BudgetGuard (25/12 budgets)
│   │   ├── runtime.py         # RuntimeContext (per-incident state)
│   │   └── replay.py          # LLMRecorder/LLMReplay
│   ├── graph/
│   │   ├── workflow.py        # LangGraph compilation & runner
│   │   ├── nodes.py           # Investigation & remediation logic
│   │   └── simple_runner.py   # Fallback runner
│   └── scenarios/
│       └── ops_sim_ext.py     # 3 extended scenarios
├── tests/
│   ├── test_runner.py         # 32 tests (no pytest dependency)
│   ├── test_evidence.py       # EvidenceStore + IndependenceValidator
│   ├── test_budget_guard.py   # BudgetGuard tests
│   └── test_ops_sim.py        # Simulator scenarios
├── docs/
│   ├── architecture_proposal.md
│   ├── requirements.md
│   ├── risks_and_assumptions.md
│   └── simulator_analysis.md
├── .env.example               # Template for environment
├── .gitignore                 # Python, macOS, IDE, caches, secrets
├── Dockerfile                 # Container build
├── Makefile                   # Run/eval/test commands
├── requirements.txt           # Python deps
└── README.md                  # This file
```

## License

IMDX Internship Assignment — Track 4: Agentic AI