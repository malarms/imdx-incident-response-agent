# Stand-ins and Simplifications Table

| Area | Full Implementation | Stand-in for MVP | Documented as Assumption |
|------|---------------------|------------------|--------------------------|
| LLM Provider | Multi-provider abstraction (Anthropic, OpenAI, Local) | Single provider (Anthropic) | List in .env.example |
| Replay Prompt Matching | Full semantic comparison | Exact string match (strict) | No fuzzy matching - fail on mismatch |
| Blast Radius | Dependency graph analysis | Hard-coded per action type in SafetyPolicy | Documented in report |
| Hypothesis Generation | LLM-driven creative | Template-based from anomalies + LLM refinement | Note in decisions.md |
| Transient Detection | Statistical test | Simple baseline comparison (last 3 ≈ first) | Document threshold in code |
| Human Escalation | Real notification (Slack, PagerDuty) | Structured JSON output | Simulate in test |
| Docker | Multi-stage build with caching | Basic Dockerfile | Works for eval |
| Parallel Scenarios | Concurrent eval with process pool | Sequential in make eval | Note in README |
| Temporal Correlation | ML-based time series analysis | Heuristic: deploy within 15min of metric inflection | Note in decisions.md |
| Contradiction Detection | NLP-based semantic analysis | Keyword-based: runbook suggests X but evidence shows ¬X | Note in decisions.md |
| Observation Classification | ML-based classifier | Rule-based on tool+result structure | Note in decisions.md |
| Evidence Independence | Full causal graph analysis | Provenance key matching | Documented in code |
| LLM Provider | Multi-provider with fallback | Single provider (Anthropic) | List in .env.example |
| Budget Enforcement | Distributed across nodes | Centralized BudgetGuard wrapper | All calls go through BudgetGuard |
| Replay Determinism | Semantic equivalence | Exact prompt string match | No fuzzy matching - fail on mismatch |
| Service Discovery | Dynamic registry query | Known inventory + alerts + deploys | Simulator has no service list API |
| Evidence Trust Classification | LLM-based with confidence | Rule-based on source tool + injection markers | Documented in evidence.py |
| Blast Radius Verification | Service mesh dependency check | Static mapping per action | Hard-coded in SafetyPolicy |
| Human Approval Workflow | Interactive approval UI | Structured JSON escalation record | Simulated in test |
| Extended Scenarios | 10+ diverse patterns | 3 scenarios (ambiguous, disk_full, dns) | Documented in ops_sim_ext.py |
| Evidence Provenance | Full lineage tracking | Provenance keys per observation type | Documented in evidence.py |
| Runbook Parsing | Structured parsing with sections | Simple string search + keyword matching | Documented in _get_relevant_runbooks |
| Evidence Independence | Causal graph with timestamps | Provenance key equality | Documented in EvidenceIndependenceValidator |
| Budget Allocation | Dynamic per-phase allocation | Fixed per-phase limits | Documented in budget_guard.py |

---

## Documented Limitations

1. **No true service discovery**: Simulator has no service enumeration API; agent uses known inventory + alerts + deploys
2. **No real human escalation**: JSON output only; no Slack/PagerDuty integration
3. **No parallel execution**: All tool calls sequential; budget counts sequentially
4. **No LLM provider failover**: Single provider configured via .env
5. **No semantic replay matching**: Exact string match required
6. **Static blast radius**: No dynamic dependency analysis
7. **Heuristic temporal correlation**: Deploy within 15min = high correlation
8. **Keyword-based contradiction detection**: Not semantic
9. **No real alerting/notification**: JSON escalation record only
10. **No metric anomaly ML detection**: Rule-based threshold crossing