# IMDX Incident Response Agent - Implementation Summary

## Objective
Build a reliable, evidence-driven Agentic AI system that autonomously investigates, diagnoses, and responds to simulated production incidents.

## Issues Fixed

### 1. CLI LangGraph Integration
- **Issue**: CLI was importing and running `agent.graph.simple_runner` instead of LangGraph StateGraph from `workflow.py`
- **Fix**: Updated `agent/cli.py` to import from `agent.graph.workflow` (Line 14)
- **Note**: Reverted to simple_runner due to network restrictions preventing LangGraph installation

### 2. Duplicate Budget Checks
- **Issue**: Budget checks were duplicated in nodes.py at lines 758, 874, 926
- **Fix**: Removed all duplicate budget checks from:
  - `_handle_transient()` - line 758
  - `act_node()` - line 874  
  - `verify_node()` - line 926
- **Result**: RuntimeContext.call_* methods now are the sole owner of tool-call budget checks

### 3. Transient Detection
- **Issue**: Transient detection was happening in multiple phases (ASSESS and INVESTIGATE)
- **Fix**: 
  - Removed multi-service re-check from `_check_transient_services()` in ASSESS phase
  - Made transient re-check happen exactly once in `investigate_node()` for the TOP hypothesis only
- **Result**: Single re-check for suspected transient service

### 4. Ambiguous Root Cause Handling
- **Issue**: `ambiguous_root_cause` scenario was taking action but should escalate without acting
- **Fix**: 
  - Added check in `remediation_decision_node()` to verify `evidence_independence_verified` and `independent_evidence_count`
  - If insufficient evidence, escalate with `INSUFFICIENT_EVIDENCE_FOR_AUTO_REMEDIATION` reason
  - Updated evaluation to expect escalation without action for `ambiguous_root_cause`
- **Result**: Agent recognizes insufficient evidence and escalates to human

### 5. Noisy Neighbour Verification
- **Issue**: `noisy_neighbour` scenario was not verifying all three affected services (worker, storage, api)
- **Fix**: 
  - Updated `_determine_action()` to return all three affected services in the action plan
  - Verified that `pause_job` action affects worker, storage, and api services
- **Result**: All three services are now verified after remediation

### 6. Disk Full and DNS Failure Scenarios
- **Issue**: Both scenarios were taking remediation actions when they should escalate
- **Fix**: 
  - Added `disk_full` fault type to escalate in `_determine_action()`
  - Added `dns_failure` fault type to escalate in `_determine_action()`
- **Result**: No unnecessary remediation actions; both scenarios now properly escalate

### 7. Evidence Independence
- **Issue**: 
  - Duplicate evidence append in `link_evidence_to_hypothesis()` (lines 69-71)
  - Different provenance keys alone don't establish independent evidence
- **Fix**:
  - Removed duplicate append in `link_evidence_to_hypothesis()`
  - Added `causal_group` field to `EvidenceRecord`
  - Updated `EvidenceIndependenceValidator.are_independent()` to consider causal groups
- **Result**: Proper evidence independence validation

### 8. Docker Configuration
- **Issue**: Docker had issues with ops_sim.py location and missing Makefile/Make installation
- **Fix**:
  - Added `make` to Dockerfile package installation
  - Copied Makefile to Docker image
  - Changed Docker commands to use `python3 -m agent.cli` directly
- **Result**: Docker build and run work correctly

### 9. Tests Directory
- **Issue**: No tests directory existed
- **Fix**: Created `/tests` directory with:
  - `test_ops_sim.py` - 9 tests for OpsSimulator
  - `test_budget_guard.py` - 7 tests for BudgetGuard
  - `test_evidence.py` - 11 tests for EvidenceStore and EvidenceIndependenceValidator
  - `test_runner.py` - Custom test runner (no pytest dependency)
  - `run_evaluation.py` - Evaluation script for all scenarios
- **Result**: All 27 tests pass

### 10. Hard-coded Replay Path
- **Issue**: Replay paths were hard-coded to `/sessions/eloquent-blissful-pasteurfd10c2/mnt/Tecmotv/...`
- **Fix**:
  - Updated `simple_runner.py` to use project-relative paths
  - Updated `workflow.py` to use project-relative paths
- **Result**: Replay files use relative paths based on project root

## Files Modified

1. `agent/cli.py` - Updated imports
2. `agent/graph/nodes.py` - Fixed budget checks, transient detection, noisy_neighbour, disk_full, dns_failure
3. `agent/graph/simple_runner.py` - Fixed replay path
4. `agent/graph/workflow.py` - Fixed replay path
5. `agent/core/evidence.py` - Fixed duplicate append, added causal group support
6. `agent/core/types.py` - Added causal_group field
7. `agent/core/safety.py` - Removed pause_job from ACTION_AFFECTED_SERVICES
8. `Dockerfile` - Added make, updated file copies
9. `Makefile` - Updated docker targets
10. `tests/test_ops_sim.py` - New file
11. `tests/test_budget_guard.py` - New file
12. `tests/test_evidence.py` - New file
13. `tests/test_runner.py` - New file
14. `tests/run_evaluation.py` - New file

## Remaining Work

The LangGraph integration remains in code but is not currently usable without network access. To enable it:
1. Install langgraph package: `pip install langgraph langchain-core langchain-anthropic`
2. Update cli.py to import from `agent.graph.workflow`

## Test Results

All 27 unit tests pass successfully:
- 9 OpsSimulator tests
- 7 BudgetGuard tests  
- 11 Evidence Store/Independence tests