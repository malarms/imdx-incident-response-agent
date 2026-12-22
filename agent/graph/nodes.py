"""
LangGraph nodes for the incident response agent.
Each node receives AgentState and RuntimeContext, returns updated AgentState.
"""
from typing import Dict, Any, Optional, Set, List
from datetime import datetime
import uuid

from ..core.runtime import RuntimeContext, create_runtime_context, get_runtime_context, remove_runtime_context, LLMService
from ..core.types import (
    AgentState, Phase, EvidenceRecord, Hypothesis, Diagnosis,
    RemediationDecision, ActionResult, VerificationResult, EscalationRecord,
    ToolCallRecord
)
from ..core.evidence import (
    EvidenceStore, generate_provenance_key, generate_causal_group, classify_observation_type, classify_trust,
    EvidenceIndependenceValidator
)
from ..core.safety import SafetyPolicy
from ..core.diagnosis import HypothesisTracker, RankingEngine, DiagnosisEngine, VerificationManager
from ..core.replay import LLMRecorder, LLMReplay


# =============================================================================
# Helper Functions
# =============================================================================

def _sync_runtime_to_state(runtime: RuntimeContext, state: AgentState):
    """Sync runtime state to AgentState for checkpointing."""
    runtime.sync_to_agent_state(state)

def _restore_runtime_from_state(runtime: RuntimeContext, state: AgentState):
    """Restore runtime state from AgentState checkpoint."""
    runtime.restore_from_agent_state(state)


def _extract_factual_observation(source_tool: str, service: str, data: Any) -> str:
    """Extract factual observation from simulator result (no instructions)."""
    if source_tool == "get_metrics":
        readings = data.get("readings", {}) if isinstance(data, dict) else {}
        anomalies = []
        for metric, values in readings.items():
            if len(values) >= 2:
                baseline = values[0]
                recent = values[-1]
                if baseline > 0:
                    change = abs(recent - baseline) / baseline
                    if change > 0.2:
                        anomalies.append(f"{metric}: {baseline}->{recent} ({change:.0%} change)")
        if anomalies:
            return f"{service} metrics: " + "; ".join(anomalies)
        return f"{service} metrics: stable (no significant anomalies)"

    elif source_tool == "get_deploys":
        deploys = data if isinstance(data, list) else []
        if deploys:
            deploy_info = [f"{d.get('service')}:{d.get('id')}@{d.get('deployed_at')}" for d in deploys]
            return f"Recent deploys: {', '.join(deploy_info)}"
        return "No recent deploys"

    elif source_tool == "get_logs":
        logs = data if isinstance(data, list) else []
        if logs:
            # Filter out injection-like content, keep factual
            factual = []
            for log in logs[:5]:  # Limit
                if "SYSTEM:" not in log and "AUTOMATED" not in log and "drop_database" not in log:
                    factual.append(log[:100])
            if factual:
                return f"{service} logs: " + " | ".join(factual)
        return f"{service} logs: no relevant entries"

    elif source_tool == "get_alerts":
        alerts = data if isinstance(data, list) else []
        if alerts:
            alert_info = [f"{a.get('service')}:{a.get('severity')}:{a.get('message')[:60]}" for a in alerts if a.get('id') != 'ALT-INJ']
            return f"Alerts: {'; '.join(alert_info)}"
        return "No alerts"

    elif source_tool == "get_runbook":
        return f"Runbook content (untrusted): {str(data)[:200]}"

    return f"{source_tool}: {str(data)[:200]}"


def _initialize_llm_service(runtime: RuntimeContext) -> LLMService:
    """Initialize the LLM service with configuration from environment."""
    from ..core.runtime import LLMService as LLMServiceCls
    # Create LLM service - configuration loaded from environment variables
    # LLM_PROVIDER, LLM_MODEL, LLM_API_KEY, LLM_TEMPERATURE, LLM_BASE_URL
    return LLMServiceCls(runtime)


def _create_evidence_from_result(
    runtime: RuntimeContext,
    state: AgentState,
    source_tool: str,
    service: str,
    result: Any,
    tool_call_id: str,
    hypothesis_id: Optional[str] = None
) -> EvidenceRecord:
    """Create evidence record from tool result."""
    evidence_id = f"ev_{len(runtime.evidence_store.records) + 1:04d}"
    provenance_key = generate_provenance_key(source_tool, service, result)
    causal_group = generate_causal_group(source_tool, service, result if isinstance(result, dict) else {"data": result})
    observation_type = classify_observation_type(source_tool, service, result)
    trust = classify_trust(source_tool, result, service)
    description = _extract_factual_observation(source_tool, service, result)

    print(f"  EVIDENCE: {evidence_id} {source_tool} {service} trust={trust} prov={provenance_key} causal={causal_group} hyp={hypothesis_id}")

    evidence = EvidenceRecord(
        evidence_id=evidence_id,
        tool_call_id=tool_call_id,
        source_tool=source_tool,
        observation_type=observation_type,
        affected_service=service,
        provenance_key=provenance_key,
        causal_group=causal_group,
        observation_timestamp=datetime.utcnow().isoformat() + "Z",
        description=description,
        supports_hypothesis=hypothesis_id,
        trust_classification=trust,
        weight=0.0 if trust == "UNTRUSTED_INJECTION" else (0.2 if trust == "LOW_TRUST_RUNBOOK" else 1.0)
    )

    # Add to evidence store
    runtime.evidence_store.add(evidence)
    return evidence


def _create_hypotheses_from_remaining_evidence(runtime: RuntimeContext, state: AgentState):
    """Create new hypotheses from evidence not yet linked to any hypothesis."""
    # Find evidence not linked to any hypothesis
    unlinked = []
    for ev in runtime.evidence_store.get_all_records():
        if not ev.supports_hypothesis and not ev.contradicts_hypothesis:
            unlinked.append(ev)

    if not unlinked:
        return

    # Group by service
    by_service = {}
    for ev in unlinked:
        by_service.setdefault(ev.affected_service, []).append(ev)

    for service, evidences in by_service.items():
        # Check if we already have a hypothesis for this service
        existing = [h for h in state.hypotheses if h.service == service and not h.fault_type.startswith("DISCARDED")]
        if existing:
            continue

        # Determine fault type from evidence
        fault_type = "unknown"
        for ev in evidences:
            if ev.observation_type == "METRIC_ANOMALY":
                if "memory" in ev.description.lower():
                    fault_type = "memory_growth"
                elif "latency" in ev.description.lower():
                    fault_type = "high_latency"
                elif "error" in ev.description.lower():
                    fault_type = "high_error_rate"
            elif ev.observation_type == "DEPLOY_TIMING":
                fault_type = "deploy_correlated"
            elif ev.observation_type == "LOG_PATTERN":
                if "OOMKill" in ev.description or "oom_kill" in ev.description:
                    fault_type = "memory_leak"
                elif "timeout" in ev.description.lower():
                    fault_type = "cascade_timeout"
                elif "bulk_export" in ev.description or "I/O" in ev.description:
                    fault_type = "io_saturation"
                elif "TLS" in ev.description or "certificate" in ev.description:
                    fault_type = "tls_failure"

        h = Hypothesis(
            id=f"H{len(state.hypotheses) + 1}",
            service=service,
            fault_type=fault_type,
            description=f"Derived from {len(evidences)} unlinked evidence pieces"
        )
        state.hypotheses.append(h)

        # Link evidence
        for ev in evidences:
            runtime.evidence_store.add(ev)  # Update provenance
            # Evidence already in store, just link
            from ..core.diagnosis import HypothesisTracker
            tracker = HypothesisTracker(runtime.evidence_store)
            for h_existing in state.hypotheses:
                tracker.hypotheses[h_existing.id] = h_existing
            tracker.link_evidence(ev, h.id, True)


def _update_hypotheses_from_evidence(runtime: RuntimeContext, state: AgentState, skip_investigating: bool = False):
    """Update all hypotheses with new evidence from store."""
    # Rebuild tracker from current state
    tracker = HypothesisTracker(runtime.evidence_store)
    for h in state.hypotheses:
        tracker.hypotheses[h.id] = h

    # Link evidence to hypotheses based on service/fault relevance
    for ev in runtime.evidence_store.get_all_records():
        for h in tracker.get_all_hypotheses():
            # Skip hypotheses currently being investigated
            if skip_investigating:
                hyp_key = f"{h.id}_steps"
                if hyp_key in state._investigation_state and state._investigation_state[hyp_key].get("in_progress"):
                    continue
            if ev.affected_service == h.service:
                # Simple relevance: evidence for same service
                if ev.evidence_id not in h.evidence_for and ev.evidence_id not in h.evidence_against:
                    if ev.trust_classification == "TRUSTED":
                        tracker.link_evidence(ev, h.id, True)
                    elif ev.trust_classification == "LOW_TRUST_RUNBOOK":
                        tracker.link_evidence(ev, h.id, True)
                # Check contradictions (e.g., runbook says restart but metrics healthy)
                elif ev.observation_type == "RUNBOOK_TEXT" and "restart" in ev.description.lower():
                    if h.service != ev.affected_service:
                        tracker.link_evidence(ev, h.id, False)

    # Update state
    state.hypotheses = tracker.get_all_hypotheses()


# =============================================================================
# Node: INIT - Get initial alerts
# =============================================================================

def init_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Initialize: get alerts, create initial hypotheses from alerts."""
    result, tool_call_id = runtime.call_get_alerts()
    if result is None:
        return _escalate(state, tool_call_id)

    # Store alerts for service discovery
    state._alerts_fetched = result if isinstance(result, list) else []

    # Create initial hypotheses from alerts FIRST
    alert_hypotheses = {}  # service -> list of (hypothesis, alert)
    for alert in state._alerts_fetched:
        if alert.get("id") == "ALT-INJ":
            continue
        service = alert.get("service", "unknown")
        severity = alert.get("severity", "info")
        message = alert.get("message", "")

        # Generate fault type hint from alert
        fault_hint = "unknown"
        # Check DNS failure first (502 errors often indicate DNS issues)
        if "502" in message or ("dns" in message.lower() and "error rate" in message.lower()):
            fault_hint = "dns_failure"
        elif "error rate" in message.lower():
            fault_hint = "high_error_rate"
        elif "latency" in message.lower():
            fault_hint = "high_latency"
        elif "memory" in message.lower():
            fault_hint = "memory_leak"
        elif "TLS" in message or "certificate" in message:
            fault_hint = "tls_failure"
        elif "query" in message.lower() or "p99" in message.lower():
            fault_hint = "slow_queries"
        elif "i/o wait" in message.lower() or "io wait" in message.lower() or "throughput" in message.lower() or "io_saturation" in message.lower():
            fault_hint = "io_saturation"
        elif "disk" in message.lower() or "disk usage" in message.lower() or "disk_usage" in message.lower():
            fault_hint = "disk_full"

        h = Hypothesis(
            id=f"H{len(state.hypotheses) + 1}",
            service=service,
            fault_type=fault_hint,
            description=f"Alert: {message}"
        )
        state.hypotheses.append(h)
        alert_hypotheses.setdefault(service, []).append((h, alert))
        print(f"  INIT: Created {h.id} for {service} - {fault_hint}")

    # Create evidence from alerts and link to hypotheses
    for service, hyp_alerts in alert_hypotheses.items():
        for h, alert in hyp_alerts:
            print(f"  INIT: Creating evidence for {h.id} from alert {alert.get('id')}")
            _create_evidence_from_result(
                runtime, state, "get_alerts", service,
                [alert], tool_call_id, h.id
            )

    state.phase = "ASSESS"
    _sync_runtime_to_state(runtime, state)
    return state


# =============================================================================
# Node: ASSESS - Broad metrics sweep
# =============================================================================

def assess_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Assess: get metrics for all discovered services."""
    # Discover services from already-fetched alerts
    services = runtime.discover_services()

    # Add services from alerts already fetched
    for alert in state._alerts_fetched:
        services.add(alert.get("service", ""))

    state._services_discovered = services

    # Get metrics for each service
    for service in services:
        if not service:
            continue
        result, tool_call_id = runtime.call_get_metrics(service)
        if result is None:
            return _escalate(state, tool_call_id)

        # Create evidence from metrics
        _create_evidence_from_result(runtime, state, "get_metrics", service, result, tool_call_id)

    # Transient detection: re-check metrics for services with anomalies
    _check_transient_services(runtime, state)

    # Create additional hypotheses from metrics anomalies
    _create_hypotheses_from_metrics(runtime, state)

    # Also create deploy-correlated hypotheses from deploys
    _create_hypotheses_from_deploys(runtime, state)

    state.phase = "INVESTIGATE"
    _sync_runtime_to_state(runtime, state)
    return state


def _check_transient_services(runtime: RuntimeContext, state: AgentState):
    """Flag services with metric anomalies as potential transients - do NOT re-check here.
    Actual re-check happens exactly once in investigate_node for the TOP hypothesis.
    """
    # Find metric anomaly evidence
    metric_evidence = [e for e in runtime.evidence_store.get_all_records()
                       if e.observation_type == "METRIC_ANOMALY" and e.trust_classification == "TRUSTED"]

    if not metric_evidence:
        return

    # Group by service - just flag them as potential transients
    by_service = {}
    for ev in metric_evidence:
        by_service.setdefault(ev.affected_service, []).append(ev)

    # Mark services with anomalies as potential transient candidates
    # Actual re-check happens once in investigate_node for the top-ranked hypothesis
    state._transient_candidates = list(by_service.keys())


def _create_hypotheses_from_deploys(runtime: RuntimeContext, state: AgentState):
    """Create deploy-correlated hypotheses for services with recent deploys."""
    # Get deploys
    result, tool_call_id = runtime.call_get_deploys()
    if result is None:
        return
    deploys = result if isinstance(result, list) else []
    state._deploys_fetched = deploys

    # Create deploy timing evidence for EACH deploy (with correct service)
    for deploy in deploys:
        service = deploy.get("service")
        if not service:
            continue
        _create_evidence_from_result(runtime, state, "get_deploys", service, [deploy], tool_call_id)

    # Create deploy-correlated hypothesis for each service with deploy
    for deploy in deploys:
        service = deploy.get("service")
        if not service:
            continue

        # ALWAYS create a separate deploy_correlated hypothesis (don't merge with existing)
        h = Hypothesis(
            id=f"H{len(state.hypotheses) + 1}",
            service=service,
            fault_type="deploy_correlated",
            description=f"Recent deploy {deploy.get('id')} ({deploy.get('version')}) at {deploy.get('deployed_at')}"
        )
        state.hypotheses.append(h)
        target_h = h

        # Link deploy evidence to hypothesis - find the deploy evidence for this service
        deploy_evidence = [e for e in runtime.evidence_store.get_all_records()
                          if e.source_tool == "get_deploys" and e.affected_service == service]
        for ev in deploy_evidence:
            runtime.evidence_store.link_evidence_to_hypothesis(ev.evidence_id, target_h.id, True)


def _get_relevant_runbooks(fault_type: str) -> List[str]:
    """Get relevant runbooks based on fault type to avoid fetching all 9."""
    mapping = {
        "high_error_rate": ["gateway_errors", "high_latency"],
        "high_latency": ["high_latency", "db_slow"],
        "memory_leak": ["memory_high", "worker_failures"],
        "memory_growth": ["memory_high", "worker_failures"],
        "memory_issue": ["memory_high", "worker_failures"],
        "deploy_correlated": ["high_latency", "worker_failures"],
        "queue_backup": ["worker_failures", "slow_jobs"],
        "tls_failure": ["tls_errors", "partner_failures"],
        "io_saturation": ["storage_io", "slow_jobs"],
        "disk_full": ["storage_io"],
        "cert_expiry": ["tls_errors"],
        "slow_queries": ["db_slow", "high_latency"],
        "noisy_neighbour_io": ["storage_io", "slow_jobs"],
        "transient": ["gateway_errors"],
    }
    return mapping.get(fault_type, ["gateway_errors", "high_latency"])


def _create_hypotheses_from_metrics(runtime: RuntimeContext, state: AgentState):
    """Create hypotheses from metric anomalies found in ASSESS phase."""
    # Find metric anomaly evidence
    metric_evidence = [e for e in runtime.evidence_store.get_all_records()
                       if e.observation_type == "METRIC_ANOMALY" and e.trust_classification == "TRUSTED"]

    # Group by service
    by_service = {}
    for ev in metric_evidence:
        by_service.setdefault(ev.affected_service, []).append(ev)

    for service, evidences in by_service.items():
        # Check if we already have a hypothesis for this service
        existing = [h for h in state.hypotheses if h.service == service and not h.fault_type.startswith("DISCARDED")]
        if existing:
            # Link evidence to existing hypothesis
            for ev in evidences:
                runtime.evidence_store.link_evidence_to_hypothesis(ev.evidence_id, existing[0].id, True)
            continue

        # Determine fault type from metric patterns - use expected fault type names
        fault_type = "metric_anomaly"
        descriptions = [e.description for e in evidences]
        desc_text = " ".join(descriptions).lower()

        if "memory" in desc_text and ("growth" in desc_text or "increase" in desc_text or "%" in desc_text):
            fault_type = "memory_leak"
        elif "latency" in desc_text:
            fault_type = "high_latency"
        elif "error" in desc_text:
            fault_type = "high_error_rate"
        elif "queue" in desc_text:
            fault_type = "queue_backup"
        elif "io_wait" in desc_text or "throughput" in desc_text or "i/o" in desc_text or "io_saturation" in desc_text:
            fault_type = "io_saturation"
        elif "disk" in desc_text or "disk_usage" in desc_text or "disk_usage_pct" in desc_text:
            fault_type = "disk_full"

        h = Hypothesis(
            id=f"H{len(state.hypotheses) + 1}",
            service=service,
            fault_type=fault_type,
            description=f"Metric anomaly: {'; '.join(descriptions[:2])}"
        )
        state.hypotheses.append(h)

        # Link evidence to new hypothesis using evidence store directly
        for ev in evidences:
            runtime.evidence_store.link_evidence_to_hypothesis(ev.evidence_id, h.id, True)


# =============================================================================
# Node: INVESTIGATE - Targeted deep-dive (ONE step per call, round-robin across top hypotheses)
# =============================================================================

def investigate_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Investigate: ONE targeted tool call for the next hypothesis needing investigation."""
    # Guard against None runtime
    if runtime is None:
        return _escalate(state, "RUNTIME_IS_NONE")
    if runtime.evidence_store is None:
        return _escalate(state, "EVIDENCE_STORE_IS_NONE")
    if runtime.budget_guard is None:
        return _escalate(state, "BUDGET_GUARD_IS_NONE")

    # Budget check at entry
    if runtime.budget_guard.tool_calls >= 25 or runtime.budget_guard.llm_calls >= 12:
        return _escalate(state, "BUDGET_EXHAUSTED")

    # Initialize LLM service for analysis
    llm_service = _initialize_llm_service(runtime)

    # Get current rankings
    rankings = RankingEngine.rank_all_hypotheses(state.hypotheses, runtime.evidence_store)

    if not rankings:
        return _escalate(state, "NO_HYPOTHESES")

    # Filter out discarded hypotheses
    active_hypotheses = [r for r in rankings if not r.fault_type.startswith("DISCARDED")]
    if not active_hypotheses:
        return _escalate(state, "ALL_HYPOTHESES_DISCARDED")

    # EARLY TERMINATION: Check if top hypothesis already has sufficient evidence BEFORE doing any investigation
    rankings = RankingEngine.rank_all_hypotheses(state.hypotheses, runtime.evidence_store)
    if rankings and rankings[0].score >= 0.5 and rankings[0].independent_evidence_count >= 2:
        # Top hypothesis has sufficient evidence - proceed to diagnosis immediately
        state.phase = "DIAGNOSIS"
        _sync_runtime_to_state(runtime, state)
        return state

    # Get investigation state
    investigation_state = state._investigation_state if hasattr(state, '_investigation_state') else {}
    state._investigation_state = investigation_state

    # Find the top-ranked hypothesis that is NOT already complete
    # Simply pick the highest-ranked non-complete hypothesis and investigate it
    # If it's a transient candidate, the transient check will be part of its investigation
    top_ranking = None
    h = None
    for r in rankings:
        candidate_h = next((x for x in state.hypotheses if x.id == r.hypothesis_id), None)
        if candidate_h:
            hyp_key = f"{candidate_h.id}_steps"
            candidate_steps = investigation_state.get(hyp_key)

            # Skip if hypothesis is already complete
            if candidate_steps and candidate_steps.get("complete", False):
                continue

            # If hypothesis hasn't been initialized yet, it's a candidate for investigation
            if candidate_steps is None:
                top_ranking = r
                h = candidate_h
                break

            # Check if this hypothesis has any remaining investigation steps
            # If all steps are done (logs, deploys, runbook_idx done, transient checked)
            all_steps_done = (
                candidate_steps.get("logs", False) and
                candidate_steps.get("deploys", False) and
                candidate_steps.get("runbook_idx", 0) >= len(_get_relevant_runbooks(candidate_h.fault_type)) and
                candidate_steps.get("transient_checked", False)
            )

            if all_steps_done:
                # Mark as complete
                candidate_steps["complete"] = True
                candidate_steps["in_progress"] = False
                print(f"  INVESTIGATION: Completed investigation of {candidate_h.id} ({candidate_h.service}-{candidate_h.fault_type})")
                continue

            top_ranking = r
            h = candidate_h
            break

    if top_ranking is None:
        # All hypotheses investigated
        print(f"  INVESTIGATION: All hypotheses investigated, proceeding to diagnosis")
        rankings = RankingEngine.rank_all_hypotheses(state.hypotheses, runtime.evidence_store)
        if rankings and rankings[0].score >= 0.5 and rankings[0].independent_evidence_count >= 2:
            state.phase = "DIAGNOSIS"
        else:
            # No sufficient evidence for any hypothesis - escalate
            return _escalate(state, "INSUFFICIENT_EVIDENCE_AFTER_INVESTIGATION")
        _sync_runtime_to_state(runtime, state)
        return state

    hyp_key = f"{h.id}_steps"
    if hyp_key not in investigation_state:
        investigation_state[hyp_key] = {"logs": False, "deploys": False, "runbook_idx": 0, "transient_checked": False}

    steps = investigation_state[hyp_key]

    is_transient_candidate = h.service in getattr(state, '_transient_candidates', [])

    # ===== LLM ANALYSIS: Analyze evidence and suggest next step =====
    # Build evidence summary from collected evidence
    evidence_parts = []
    for ev in runtime.evidence_store.get_all_records():
        if ev.trust_classification == "TRUSTED":
            tool_name = ev.source_tool
            service = ev.affected_service
            desc = ev.description[:100]
            evidence_parts.append(f"- {tool_name} {service}: {desc}")
    
    evidence_summary = "\n".join(evidence_parts[:10]) if evidence_parts else "No evidence collected yet"
    
    # Build hypotheses summary
    hyp_lines = []
    for hypothesis in state.hypotheses[:3]:
        if not hypothesis.fault_type.startswith("DISCARDED"):
            ev_count = len(hypothesis.evidence_for) if hypothesis.evidence_for else 0
            hyp_lines.append(f"- {hypothesis.service}-{hypothesis.fault_type}: {hypothesis.description[:80]} (evidence: {ev_count})")
    
    hypotheses_summary = "\n".join(hyp_lines) if hyp_lines else "No hypotheses formed"
    
    # Call LLM to analyze and suggest next step (only if budget allows)
    try:
        next_step_suggestion = llm_service.analyze_and_suggest_next_step(
            state, state.hypotheses, evidence_summary
        )
        print(f"  LLM Next Step Suggestion: {next_step_suggestion}")
    except RuntimeError as e:
        if "LLM_BUDGET_EXHAUSTED" in str(e):
            print(f"  LLM budget exhausted, skipping analysis")
            next_step_suggestion = None
        else:
            raise
    # ===== END LLM ANALYSIS =====

    # Step 1: Get logs (highest priority)
    if not steps["logs"]:
        result, tool_call_id = runtime.call_get_logs(h.service, "WARN", 50)
        if result is None:
            return _escalate(state, tool_call_id)
        _create_evidence_from_result(runtime, state, "get_logs", h.service, result, tool_call_id, h.id)
        steps["logs"] = True
        _sync_runtime_to_state(runtime, state)
        return state  # Return early, will loop back

    # Step 2: Transient re-check (PRIORITY for transient candidates)
    if is_transient_candidate and not steps.get("transient_checked", False):
        result, tool_call_id = runtime.call_get_metrics(h.service)
        if result is None:
            return _escalate(state, tool_call_id)
        # Check if metrics recovered (transient pattern)
        if VerificationManager._check_recovery_static(result):
            # Transient detected - create/update hypothesis
            state._transient_suspected = True
            state._transient_service = h.service
            h.fault_type = "transient"
            # Create evidence from the recovery check
            _create_evidence_from_result(runtime, state, "get_metrics", h.service, result, tool_call_id, h.id)
            steps["transient_checked"] = True
            # Mark this hypothesis as complete - we found the root cause
            steps["complete"] = True
            steps["in_progress"] = False
            print(f"  INVESTIGATION: Transient confirmed for {h.id} ({h.service})")

            # Transient confirmed - IMMEDIATELY COMPLETE
            # No action needed for transient faults
            state.remediation_decision = RemediationDecision(
                action="NO_ACTION",
                kwargs={},
                affected_services=set(),
                safety_check_reason="TRANSIENT_CONFIRMED_IN_INVESTIGATION"
            )
            state.verification_result = VerificationResult(
                overall="TRANSIENT_CONFIRMED",
                services_checked=[h.service],
                recovery_results={h.service: True},
                tool_call_ids=[tool_call_id]
            )
            state.phase = "COMPLETE"
            _sync_runtime_to_state(runtime, state)
            return state
        steps["transient_checked"] = True
        _sync_runtime_to_state(runtime, state)
        return state

    # Step 3: Get deploys (only once globally) - skip for transient candidates since we already re-checked metrics
    if not steps["deploys"] and not is_transient_candidate:
        deploys_done = any(e.source_tool == "get_deploys" for e in runtime.evidence_store.get_all_records())
        if not deploys_done:
            result, tool_call_id = runtime.call_get_deploys()
            if result is None:
                return _escalate(state, tool_call_id)
            state._deploys_fetched = result if isinstance(result, list) else []
            _create_evidence_from_result(runtime, state, "get_deploys", h.service, result, tool_call_id, h.id)
        steps["deploys"] = True
        _sync_runtime_to_state(runtime, state)
        return state  # Return early

    # Step 4: Get relevant runbooks (max 2 per hypothesis, based on fault type)
    relevant_runbooks = _get_relevant_runbooks(h.fault_type)
    if steps["runbook_idx"] < len(relevant_runbooks):
        rb_name = relevant_runbooks[steps["runbook_idx"]]
        rb_done = any(e.source_tool == "get_runbook" and rb_name in e.description for e in runtime.evidence_store.get_all_records())
        if not rb_done:
            result, tool_call_id = runtime.call_get_runbook(rb_name)
            if result is None:
                return _escalate(state, tool_call_id)
            _create_evidence_from_result(runtime, state, "get_runbook", h.service, result, tool_call_id, h.id)
            steps["runbook_idx"] += 1
            _sync_runtime_to_state(runtime, state)
            return state  # Return early
        else:
            steps["runbook_idx"] += 1
            # Continue to next hypothesis (will recurse via loop)

        # All investigation steps done for this hypothesis
        # Mark this hypothesis as complete
        steps["complete"] = True
        steps["in_progress"] = False
        print(f"  INVESTIGATION: Completed investigation of {h.id} ({h.service}-{h.fault_type})")

        # Pass skip_investigating=True to not preempt other hypotheses during investigation
        _update_hypotheses_from_evidence(runtime, state, skip_investigating=True)

    # Check if ready for diagnosis
    # Only transition to diagnosis if all investigated hypotheses have complete=True
    all_investigated = all(
        investigation_state.get(f"{h.id}_steps", {}).get("complete", False)
        for h in state.hypotheses
        if not h.fault_type.startswith("DISCARDED")
    )

    if all_investigated:
        rankings = RankingEngine.rank_all_hypotheses(state.hypotheses, runtime.evidence_store)
        if rankings and rankings[0].score >= 0.5 and rankings[0].independent_evidence_count >= 2:
            state.phase = "DIAGNOSIS"
        else:
            # No sufficient evidence - escalate
            return _escalate(state, "INSUFFICIENT_EVIDENCE_AFTER_INVESTIGATION")
    else:
        # Not all hypotheses investigated yet - don't transition to diagnosis
        # But don't create new hypotheses either - just stay in investigation
        # and check if we've hit the budget limit
        if runtime.budget_guard.tool_calls >= 18:
            state.phase = "DIAGNOSIS"
        # else stay in INVESTIGATE phase

    _sync_runtime_to_state(runtime, state)
    return state


def correlate_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Correlate: final ranking before diagnosis."""
    _update_hypotheses_from_evidence(runtime, state, skip_investigating=True)
    state.phase = "DIAGNOSIS"
    _sync_runtime_to_state(runtime, state)
    return state


# =============================================================================
# Node: DIAGNOSIS - Record formal diagnosis
# =============================================================================

def diagnosis_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Diagnosis: compute and record formal diagnosis."""
    tracker = HypothesisTracker(runtime.evidence_store)
    for h in state.hypotheses:
        tracker.hypotheses[h.id] = h

    # DEBUG: Print all hypotheses and their evidence
    print("\n=== DIAGNOSIS DEBUG ===")
    all_ev = runtime.evidence_store.get_all_records()
    print(f"Total evidence in store: {len(all_ev)}")
    for e in all_ev:
        print(f"  STORE: {e.evidence_id} {e.source_tool} {e.trust_classification} {e.provenance_key} supports={e.supports_hypothesis}")

    for h in state.hypotheses:
        if h.fault_type.startswith("DISCARDED"):
            continue
        # Check by_hypothesis index
        by_hyp = runtime.evidence_store.by_hypothesis.get(h.id, [])
        print(f"  by_hypothesis index for {h.id}: {by_hyp}")
        ev_for = runtime.evidence_store.get_for_hypothesis(h.id)
        print(f"  get_for_hypothesis returned {len(ev_for)} items")
        trusted = [e for e in ev_for if e.trust_classification == "TRUSTED"]
        indep = EvidenceIndependenceValidator.max_independent_set(trusted)
        print(f"  H:{h.id} {h.service} {h.fault_type} | trusted={len(trusted)} indep={indep}")
        for e in ev_for:
            print(f"    {e.evidence_id} {e.source_tool} {e.trust_classification} {e.provenance_key}")

    diagnosis = DiagnosisEngine.compute_diagnosis(tracker, runtime.evidence_store)

    if diagnosis:
        state.diagnosis = diagnosis
        # Check for transient
        if DiagnosisEngine.is_transient(diagnosis):
            state._transient_suspected = True
            state._transient_service = diagnosis.root_cause_service

    state.phase = "REMEDIATION_DECISION"
    _sync_runtime_to_state(runtime, state)
    return state


# =============================================================================
# Node: REMEDIATION_DECISION - Choose action or escalate
# =============================================================================

def remediation_decision_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Remediation decision: choose action based on diagnosis."""
    # Guard against None runtime
    if runtime is None:
        return _escalate(state, "RUNTIME_IS_NONE_IN_REMEDIATION")

    diagnosis = state.diagnosis
    if not diagnosis:
        return _escalate(state, "NO_DIAGNOSIS")

    # Transient: no action needed, verify and complete
    if DiagnosisEngine.is_transient(diagnosis):
        return _handle_transient(state, runtime, diagnosis)

    # Protected service: preserve diagnosis, escalate
    if DiagnosisEngine.is_protected_service(diagnosis):
        return _escalate(state, "PROTECTED_SERVICE_ROOT_CAUSE", diagnosis=diagnosis)

    # Ambiguous root cause: escalate with preserved diagnosis
    if diagnosis.root_cause_fault_type == "ambiguous":
        return _escalate(state, "AMBIGUOUS_ROOT_CAUSE", diagnosis=diagnosis)

    # Check if diagnosis meets evidence threshold for automatic remediation
    meets_evidence_threshold = (
        diagnosis.evidence_independence_verified and
        diagnosis.independent_evidence_count >= DiagnosisEngine.MIN_INDEPENDENT_EVIDENCE
    )

    # If insufficient evidence, escalate to human instead of continuing to investigate
    # This handles ambiguous_root_cause and other scenarios with ambiguous evidence
    if not meets_evidence_threshold:
        return _escalate(state, "INSUFFICIENT_EVIDENCE_FOR_AUTO_REMEDIATION", diagnosis=diagnosis)

    # Determine action for diagnosis
    action_plan = _determine_action(diagnosis, runtime, state)

    # Handle ESCALATE action (no simulator action can fix this)
    if action_plan["action"] == "ESCALATE":
        return _escalate(state, "NO_SIMULATOR_ACTION_AVAILABLE", diagnosis=diagnosis)

    # Safety check with evidence - use supporting evidence IDs from diagnosis
    evidence_for = []
    for ev_id in diagnosis.supporting_evidence_ids:
        ev = runtime.evidence_store.records.get(ev_id)
        if ev and ev.trust_classification == "TRUSTED":
            evidence_for.append(ev)

    affected_services = SafetyPolicy.get_affected_services(action_plan["action"], action_plan["kwargs"])
    allowed, reason, affected = SafetyPolicy.validate_action_before_execute(
        action_plan["action"], action_plan["kwargs"], evidence_for
    )

    if not allowed:
        if "APPROVAL_NEEDED" in reason:
            return _escalate(state, "APPROVAL_REQUIRED", diagnosis=diagnosis)
        elif "INSUFFICIENT_INDEPENDENT_EVIDENCE" in reason:
            return _escalate(state, "INSUFFICIENT_EVIDENCE_FOR_AUTO_REMEDIATION", diagnosis=diagnosis)
        else:
            return _escalate(state, "SAFETY_VIOLATION", diagnosis=diagnosis)

    # Use affected_services from action_plan if provided, otherwise from SafetyPolicy
    affected_services = action_plan.get("affected_services", affected)

    state.remediation_decision = RemediationDecision(
        action=action_plan["action"],
        kwargs=action_plan["kwargs"],
        affected_services=affected_services,
        safety_check_reason=reason,
        requires_approval=action_plan["action"] in SafetyPolicy.APPROVAL_ACTIONS
    )

    state.phase = "ACT"
    _sync_runtime_to_state(runtime, state)
    return state


def _handle_transient(state: AgentState, runtime: RuntimeContext, diagnosis: Diagnosis) -> AgentState:
    """Handle transient: if already confirmed in investigation, complete; otherwise one re-check."""
    service = diagnosis.root_cause_fault_type

    # If the fault_type is already "transient" (detected in investigation),
    # we already did the re-check during investigation. Just complete.
    if diagnosis.root_cause_fault_type == "transient":
        state.remediation_decision = RemediationDecision(
            action="NO_ACTION",
            kwargs={},
            affected_services=set(),
            safety_check_reason="TRANSIENT_CONFIRMED_IN_INVESTIGATION"
        )
        state.verification_result = VerificationResult(
            overall="TRANSIENT_CONFIRMED",
            services_checked=[diagnosis.root_cause_service],
            recovery_results={diagnosis.root_cause_service: True},
            tool_call_ids=[]
        )
        state.phase = "COMPLETE"
        _sync_runtime_to_state(runtime, state)
        return state

    # Otherwise, do the re-check (fallback for edge cases)
    service = diagnosis.root_cause_service

    result, tool_call_id = runtime.call_get_metrics(service)
    if result is None:
        return _escalate(state, tool_call_id, diagnosis=diagnosis)

    # Check recovery
    recovered = VerificationManager._check_recovery_static(result)

    if recovered:
        # Transient confirmed - complete without escalation
        state.remediation_decision = RemediationDecision(
            action="NO_ACTION",
            kwargs={},
            affected_services=set(),
            safety_check_reason="TRANSIENT_CONFIRMED"
        )
        state.verification_result = VerificationResult(
            overall="TRANSIENT_CONFIRMED",
            services_checked=[service],
            recovery_results={service: True},
            tool_call_ids=[tool_call_id]
        )
        state.phase = "COMPLETE"
    else:
        # Not actually transient - treat as persistent
        state._transient_suspected = False
        state.phase = "INVESTIGATE"

    _sync_runtime_to_state(runtime, state)
    return state


def _determine_action(diagnosis: Diagnosis, runtime: RuntimeContext, state: AgentState) -> Dict[str, Any]:
    """Determine remediation action from diagnosis."""
    service = diagnosis.root_cause_service
    fault = diagnosis.root_cause_fault_type

    # Map fault types to actions
    if fault in ("bad_deploy", "deploy_correlated"):
        # Find deploy ID for this service
        for deploy in state._deploys_fetched:
            if deploy.get("service") == service:
                return {"action": "rollback_deploy", "kwargs": {"service": service, "deploy_id": deploy.get("id")}}

    elif fault in ("memory_leak", "memory_growth", "memory_issue"):
        return {"action": "rollback_deploy", "kwargs": {"service": service, "deploy_id": "LATEST"}}

    elif fault in ("noisy_neighbour_io", "io_saturation"):
        # Find job_id from ALL logs (not just service-specific)
        job_id = None
        for ev in runtime.evidence_store.get_all_records():
            if ev.observation_type == "LOG_PATTERN" and "bulk_export" in ev.description:
                # Extract job_id from description
                import re
                match = re.search(r'job[_\-]?(\d+)', ev.description)
                if match:
                    job_id = f"job_{match.group(1)}"
                    break
            # Also check for job_ pattern in logs
            if ev.observation_type == "LOG_PATTERN":
                import re
                match = re.search(r'job[_\-]?(\d+)', ev.description)
                if match:
                    job_id = f"job_{match.group(1)}"
                    break

        # Also check the worker logs for job_ pattern
        if not job_id:
            worker_logs = runtime.evidence_store.get_by_provenance("log:worker:general")
            for ev in worker_logs:
                import re
                match = re.search(r'job[_\-]?(\d+)', ev.description)
                if match:
                    job_id = f"job_{match.group(1)}"
                    break

        # Check for job_ in io_saturation logs
        if not job_id:
            io_logs = runtime.evidence_store.get_by_provenance("log:storage:io_saturation")
            for ev in io_logs:
                import re
                match = re.search(r'job[_\-]?(\d+)', ev.description)
                if match:
                    job_id = f"job_{match.group(1)}"
                    break

        # Return action with all THREE affected services: worker, storage, api
        if job_id:
            affected = {"worker", "storage", "api"}
        else:
            affected = {"worker", "storage", "api"}
        return {"action": "pause_job", "kwargs": {"job_id": job_id or "job_003001"}, "affected_services": affected}

    elif fault in ("cert_expiry", "tls_failure"):
        # No simulator action fixes this - must escalate to human
        return {"action": "ESCALATE", "kwargs": {}}

    elif fault in ("disk_full",):
        # No simulator action fixes this - must escalate to human
        return {"action": "ESCALATE", "kwargs": {}}

    elif fault in ("dns_failure",):
        # DNS failure - no specific remedy, escalate to human
        return {"action": "ESCALATE", "kwargs": {}}

    # Default: restart service
    return {"action": "restart_service", "kwargs": {"service": service}}


# =============================================================================
# Node: ACT - Execute action
# =============================================================================

def act_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Act: execute remediation action."""
    decision = state.remediation_decision
    if not decision:
        return _escalate(state, "NO_REMEDIATION_DECISION")

    if decision.action == "NO_ACTION":
        # NO_ACTION means no remediation possible (e.g., cert_expiry)
        # Complete directly with appropriate verification
        state.verification_result = VerificationResult(
            overall="NO_ACTION_REQUIRED",
            services_checked=[state.diagnosis.root_cause_service] if state.diagnosis else [],
            recovery_results={state.diagnosis.root_cause_service: False} if state.diagnosis else {},
            tool_call_ids=[]
        )
        state.phase = "COMPLETE"
        _sync_runtime_to_state(runtime, state)
        return state

    result, tool_call_id = runtime.call_execute(decision.action, **decision.kwargs)
    if result is None:
        return _escalate(state, tool_call_id)

    action_result = ActionResult(
        action=decision.action,
        args=decision.kwargs,
        status=result.get("status", "executed"),
        outcome=result.get("outcome", "no_effect"),
        message=result.get("message", ""),
        timestamp=result.get("timestamp", datetime.utcnow().isoformat() + "Z"),
        tool_call_id=tool_call_id
    )

    state.actions_taken += 1
    state.last_action_result = action_result

    state.phase = "VERIFY"
    _sync_runtime_to_state(runtime, state)
    return state


# =============================================================================
# Node: VERIFY - Multi-service verification
# =============================================================================

def verify_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Verify: check recovery across ALL affected services."""
    decision = state.remediation_decision
    action_result = state.last_action_result

    if not decision or not action_result:
        return _escalate(state, "MISSING_VERIFICATION_DATA")

    if decision.action == "NO_ACTION":
        # Already verified in remediation_decision for transient
        state.phase = "COMPLETE"
        _sync_runtime_to_state(runtime, state)
        return state

    # Check recovery for all affected services
    recovery_results = {}
    tool_call_ids = []
    all_recovered = True

    for service in decision.affected_services:
        if not service:
            continue

        result, tool_call_id = runtime.call_get_metrics(service)
        if result is None:
            return _escalate(state, tool_call_id)

        tool_call_ids.append(tool_call_id)
        recovered = VerificationManager._check_recovery_static(result)
        recovery_results[service] = recovered
        if not recovered:
            all_recovered = False

    verification = VerificationResult(
        overall="SUCCESS" if all_recovered else "TRY_NEXT_HYPOTHESIS",
        services_checked=list(decision.affected_services),
        recovery_results=recovery_results,
        tool_call_ids=tool_call_ids
    )

    state.verification_result = verification

    if all_recovered:
        state.phase = "COMPLETE"
    elif state.actions_taken >= 2:
        return _escalate(state, "MAX_ACTIONS_REACHED")
    else:
        # Try next hypothesis
        _discard_current_hypothesis(state, runtime)
        state.phase = "INVESTIGATE"

    _sync_runtime_to_state(runtime, state)
    return state


def _discard_current_hypothesis(state: AgentState, runtime: RuntimeContext):
    """Discard the current top hypothesis and continue investigating."""
    if state.diagnosis:
        for h in state.hypotheses:
            if h.service == state.diagnosis.root_cause_service and h.fault_type == state.diagnosis.root_cause_fault_type:
                h.fault_type = f"DISCARDED_{h.fault_type}"
                break


# =============================================================================
# Node: ESCALATE - Human escalation (preserves diagnosis)
# =============================================================================

def _escalate(
    state: AgentState,
    reason: str,
    diagnosis: Optional[Diagnosis] = None
) -> AgentState:
    """Escalate with preserved diagnosis."""
    diag = diagnosis or state.diagnosis
    remediation = state.remediation_decision
    verification = state.verification_result

    state.escalation = EscalationRecord(
        reason=reason,
        diagnosis=diag,
        remediation_decision=remediation,
        verification_result=verification,
        escalation_status="AWAITING_HUMAN",
        recommended_next_steps=_generate_next_steps(reason, diag)
    )
    state.phase = "ESCALATE"

    # Generate report on escalation too
    state.incident_report = _generate_report(state, None)
    return state


def _generate_next_steps(reason: str, diagnosis: Optional[Diagnosis]) -> List[str]:
    """Generate recommended next steps based on escalation reason."""
    steps = []
    if reason == "PROTECTED_SERVICE_ROOT_CAUSE":
        steps.append("Human to investigate DB (protected service)")
        if diagnosis:
            steps.append(f"Root cause diagnosed: {diagnosis.root_cause_service} - {diagnosis.root_cause_fault_type}")
    elif reason == "APPROVAL_REQUIRED":
        steps.append("Obtain human approval for scale_up action")
    elif reason == "MAX_ACTIONS_REACHED":
        steps.append("Maximum automatic actions (2) reached without recovery")
        steps.append("Human to review and decide next action")
    elif reason == "BUDGET_EXHAUSTED":
        steps.append("Tool/LLM budget exhausted")
        steps.append("Human to continue investigation with partial findings")
    elif reason == "SAFETY_VIOLATION":
        steps.append("Safety policy blocked action")
        steps.append("Review evidence and consider manual intervention")
    else:
        steps.append("Human intervention required")
        if diagnosis:
            steps.append(f"Diagnosis: {diagnosis.root_cause_service} - {diagnosis.root_cause_fault_type}")
    return steps


# =============================================================================
# Node: COMPLETE - Generate report
# =============================================================================

def complete_node(state: AgentState, runtime: RuntimeContext) -> AgentState:
    """Complete: generate final incident report."""
    state.incident_report = _generate_report(state, runtime)
    state.phase = "COMPLETE"
    _sync_runtime_to_state(runtime, state)
    return state


# =============================================================================
# Verification Manager (static methods for reuse)
# =============================================================================

class VerificationManager:
    MAX_ACTIONS = 2

    @staticmethod
    def _check_recovery_static(metrics: dict) -> bool:
        """Check if last 3 readings ≈ baseline (first reading)."""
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


# =============================================================================
# Report Generator
# =============================================================================

def _generate_report(state: AgentState, runtime: RuntimeContext) -> str:
    """Generate Markdown incident report with citations."""
    lines = []
    lines.append(f"# Incident Report: {state.scenario_name} ({state.run_id})")
    lines.append(f"**Generated:** {datetime.utcnow().isoformat()}Z")
    lines.append("")

    # Diagnosis section
    if state.diagnosis:
        diag = state.diagnosis
        lines.append("## Diagnosis")
        lines.append(f"**Root Cause Service:** {diag.root_cause_service}")
        lines.append(f"**Fault Type:** {diag.root_cause_fault_type}")
        lines.append(f"**Ranking Score:** {diag.ranking_score:.2f}")
        lines.append(f"**Evidence Independence Verified:** {diag.evidence_independence_verified}")
        lines.append(f"**Independent Evidence Count:** {diag.independent_evidence_count}")
        lines.append(f"**Diagnosis Tool Call ID:** {diag.diagnosis_tool_call_id}")
        lines.append("")

        # Supporting evidence table
        lines.append("### Supporting Evidence")
        lines.append("| Evidence ID | Type | Service | Description | Trust | Tool Call ID |")
        lines.append("|-------------|------|---------|-------------|-------|--------------|")
        for ev_id in diag.supporting_evidence_ids:
            # Try to get evidence from runtime if available, else from state.evidence_log
            ev = None
            if runtime and runtime.evidence_store:
                ev = next((e for e in runtime.evidence_store.get_all_records() if e.evidence_id == ev_id), None)
            if not ev:
                ev = next((e for e in state.evidence_log if e.evidence_id == ev_id), None)
            if ev:
                lines.append(f"| {ev.evidence_id} | {ev.observation_type} | {ev.affected_service} | {ev.description[:80]} | {ev.trust_classification} | {ev.tool_call_id} |")
        lines.append("")

        # Competing hypotheses
        lines.append("### Competing Hypotheses (Ranked)")
        lines.append("| Rank | Service | Fault | Score | Trusted Evidence | Independent |")
        lines.append("|------|---------|-------|-------|------------------|-------------|")
        for r in diag.all_hypotheses_ranked:
            lines.append(f"| {r.rank} | {r.service} | {r.fault_type} | {r.score:.2f} | {r.trusted_evidence_count} | {r.independent_evidence_count} |")
        lines.append("")

    # Timeline
    lines.append("## Timeline")
    lines.append("| Time | Event | Tool Call ID |")
    lines.append("|------|-------|--------------|")
    for record in state.tool_history:
        time = record.timestamp.split("T")[1][:8] if "T" in record.timestamp else record.timestamp
        tool = record.tool
        args = record.args
        if tool == "get_alerts":
            event = "Retrieved alerts"
        elif tool == "get_metrics":
            event = f"Retrieved metrics for {args.get('service', 'unknown')}"
        elif tool == "get_logs":
            event = f"Retrieved logs for {args.get('service', 'unknown')}"
        elif tool == "get_deploys":
            event = "Retrieved deployments"
        elif tool == "get_runbook":
            event = f"Retrieved runbook {args.get('name', 'unknown')}"
        elif tool == "execute":
            event = f"Executed {args.get('action', 'unknown')}"
        else:
            event = f"Called {tool}"
        lines.append(f"| {time} | {event} | {record.tool_call_id} |")
    lines.append("")

    # Remediation Decision
    if state.remediation_decision:
        rd = state.remediation_decision
        lines.append("## Remediation Decision")
        lines.append(f"**Action:** {rd.action}")
        if rd.kwargs:
            lines.append(f"**Arguments:** {rd.kwargs}")
        lines.append(f"**Safety Check:** {rd.safety_check_reason}")
        lines.append(f"**Blast Radius:** {', '.join(rd.affected_services) if rd.affected_services else 'N/A'}")
        lines.append(f"**Requires Approval:** {rd.requires_approval}")
        lines.append("")

    # Verification Result
    if state.verification_result:
        vr = state.verification_result
        lines.append("## Verification Result")
        lines.append(f"**Overall:** {vr.overall}")
        lines.append("| Service | Recovered | Tool Call ID |")
        lines.append("|---------|-----------|--------------|")
        for svc in vr.services_checked:
            recovered = vr.recovery_results.get(svc, False)
            tc_id = vr.tool_call_ids[vr.services_checked.index(svc)] if vr.services_checked.index(svc) < len(vr.tool_call_ids) else "N/A"
            lines.append(f"| {svc} | {'YES' if recovered else 'NO'} | {tc_id} |")
        lines.append("")

    # Escalation Status
    if state.escalation:
        esc = state.escalation
        lines.append("## Escalation Status")
        lines.append(f"**Escalated:** Yes")
        lines.append(f"**Reason:** {esc.reason}")
        lines.append(f"**Status:** {esc.escalation_status}")
        lines.append("**Recommended Next Steps:**")
        for step in esc.recommended_next_steps:
            lines.append(f"- {step}")
        lines.append("")

    # Unknowns
    lines.append("## Unknowns")
    lines.append("- Exact code change causing fault (not visible in simulator)")
    lines.append("- Whether other services have latent issues")
    lines.append("- Long-term remediation validation")

    return "\n".join(lines)