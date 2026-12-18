# GitHub Repository Presentation

## Repository Description

**Short (for GitHub header):**
> Autonomous incident response agent using LangGraph for structured investigation, evidence-based diagnosis, and safety-gated remediation. IMDX Internship Track 4 submission.

**Long (for GitHub About section):**
This agent simulates an on-call engineer investigating production incidents in a distributed system. It uses a LangGraph workflow to systematically collect evidence (alerts, metrics, logs, deployments, runbooks), generate and rank hypotheses with formal evidence independence validation, diagnose root causes with citations, and execute safe remediation actions under strict code-enforced safety guardrails. Features include: evidence independence validation, transient detection, deterministic replay, JSONL audit logging, Markdown incident reports, and deterministic evaluation across 9 scenarios (6 practice + 3 extended).

## GitHub Topics (Suggested)

```
langgraph
incident-response
agentic-ai
langchain
python
distributed-systems
safety-engineering
deterministic-replay
evidence-based-reasoning
```

## .gitignore Verification

The `.gitignore` covers:

| Category | Patterns |
|---------|----------|
| Python caches | `__pycache__/`, `*.py[cod]`, `*.so`, `.pytest_cache/`, `.mypy_cache/` |
| Virtual environments | `.venv/`, `venv/`, `env/`, `ENV/` |
| macOS artifacts | `.DS_Store`, `._*`, `Icon`, `.Spotlight-V100`, `.Trashes` |
| IDE/Editor | `.vscode/`, `.idea/`, `*.swp`, `*.swo`, `*~` |
| Secrets | `.env`, `.env.local`, `*.pem`, `*.key`, `*.crt`, `secrets/` |
| Logs & outputs | `logs/`, `*.log`, `eval_output.txt`, `eval_results/`, `replays/`, `reports/` |
| Packaging | `__MACOSX/`, `*.tar.gz`, `*.zip` |
| Test artifacts | `.coverage`, `htmlcov/`, `*.cover` |

## Files Excluded from Repository (by .gitignore)

| Path | Reason |
|------|--------|
| `.venv/` | Virtual environment (large, platform-specific) |
| `logs/` | Runtime audit logs (generated per run) |
| `replays/` | Recorded LLM responses (per-run artifacts) |
| `reports/` | Generated incident reports |
| `eval_results/` | Evaluation JSON outputs |
| `eval_output.txt` | Raw evaluation stdout capture |
| `.pytest_cache/` | Test cache |
| `.DS_Store` | macOS metadata |
| `__pycache__/` | Python bytecode |
| `*.pyc` | Compiled Python files |

## Files NOT Committed (Correctly Excluded)

| File/Directory | Status |
|----------------|--------|
| `.venv/` | ✅ Excluded |
| `logs/` | ✅ Excluded |
| `replays/` | ✅ Excluded |
| `reports/` | ✅ Excluded |
| `eval_results/` | ✅ Excluded |
| `eval_output.txt` | ✅ Excluded |
| `.pytest_cache/` | ✅ Excluded |
| `__pycache__/` | ✅ Excluded |
| `*.pyc` | ✅ Excluded |
| `.DS_Store` | ✅ Excluded |

## Files Committed (34 files, 7358 lines)

```
.env.example
.gitignore
Dockerfile
IMPLEMENTATION_SUMMARY.md
Makefile
agent/__init__.py
agent/cli.py
agent/core/budget_guard.py
agent/core/diagnosis.py
agent/core/evidence.py
agent/core/replay.py
agent/core/runtime.py
agent/core/safety.py
agent/core/types.py
agent/graph/nodes.py
agent/graph/simple_runner.py
agent/graph/workflow.py
agent/ops_sim.py
agent/scenarios/ops_sim_ext.py
ai_log.md
decisions.md
docs/architecture_proposal.md
docs/requirements.md
docs/risks_and_assumptions.md
docs/simulator_analysis.md
requirements.txt
requirements_table.md
standins_table.md
tests/__init__.py
tests/run_evaluation.py
tests/test_budget_guard.py
tests/test_evidence.py
tests/test_ops_sim.py
tests/test_runner.py
README.md
```

## No Secrets or Credentials

- `.env.example` is committed (template only)
- `.env` is in `.gitignore` (not committed)
- No API keys, tokens, or credentials in any committed file
- `LLM_API_KEY=your_key_here` in `.env.example` is a placeholder

## Repository Health Check

✅ No virtual environments committed  
✅ No cache directories  
✅ No macOS artifacts  
✅ No IDE configuration  
✅ No secrets or credentials  
✅ No large binary artifacts  
✅ No temporary or generated files  
✅ Clean working tree (`git status` = clean)