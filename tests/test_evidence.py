"""Unit tests for Evidence Store and Independence Validation without pytest dependency."""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.core.evidence import EvidenceStore, EvidenceIndependenceValidator, generate_causal_group
from agent.core.types import EvidenceRecord


def assert_equal(actual, expected, msg=""):
    if actual != expected:
        raise AssertionError(f"{msg}: expected {expected}, got {actual}")


def assert_true(condition, msg=""):
    if not condition:
        raise AssertionError(f"{msg}: expected True, got {condition}")


def assert_in(item, container, msg=""):
    if item not in container:
        raise AssertionError(f"{msg}: {item} not in {container}")


def create_evidence(ev_id, tool_id, service, prov_key, causal_group, hyp=None, trust="TRUSTED"):
    """Helper to create evidence records."""
    return EvidenceRecord(
        evidence_id=ev_id,
        tool_call_id=tool_id,
        source_tool="get_metrics",
        observation_type="METRIC_ANOMALY",
        affected_service=service,
        provenance_key=prov_key,
        causal_group=causal_group,
        observation_timestamp="2024-01-01T00:00:00Z",
        description=f"Test evidence {ev_id}",
        supports_hypothesis=hyp,
        trust_classification=trust
    )


# Evidence Store Tests

def test_empty_store():
    store = EvidenceStore()
    assert_equal(len(store.records), 0)
    assert_equal(len(store.get_all_records()), 0)


def test_add_evidence():
    store = EvidenceStore()
    ev = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    store.add(ev)
    assert_equal(len(store.records), 1)
    assert_in("ev_0001", store.records)


def test_deduplicate_by_provenance():
    store = EvidenceStore()
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "api", "metric:api:error_rate", "service_investigation:api")  # Same provenance
    store.add(ev1)
    store.add(ev2)  # Should update existing
    assert_equal(len(store.records), 2)  # Both records exist (one superseded flag)


def test_link_evidence_to_hypothesis():
    store = EvidenceStore()
    ev = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    store.add(ev)
    store.link_evidence_to_hypothesis("ev_0001", "H1", True)
    ev_record = store.records["ev_0001"]
    assert_equal(ev_record.supports_hypothesis, "H1")
    assert_in("ev_0001", store.by_hypothesis["H1"])


def test_get_for_hypothesis():
    store = EvidenceStore()
    ev = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api", "H1")
    store.add(ev)
    evidence = store.get_for_hypothesis("H1")
    assert_equal(len(evidence), 1)
    assert_equal(evidence[0].evidence_id, "ev_0001")


def test_to_dict_and_from_dict():
    store = EvidenceStore()
    ev = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api", "H1")
    store.add(ev)
    state = store.to_dict()
    new_store = EvidenceStore.from_dict(state)
    assert_equal(len(new_store.records), 1)
    assert_in("ev_0001", new_store.records)


# EvidenceIndependenceValidator Tests

def test_same_provenance_not_independent():
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "api", "metric:api:error_rate", "service_investigation:api")  # Same provenance
    assert_true(not EvidenceIndependenceValidator.are_independent(ev1, ev2))


def test_same_causal_group_not_independent():
    """Evidence for same service investigation should not be independent."""
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "api", "alert:api:high_error", "service_investigation:api")  # Different provenance, same causal group
    assert_true(not EvidenceIndependenceValidator.are_independent(ev1, ev2))


def test_different_causal_group_independent():
    """Evidence from different services should be independent."""
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "worker", "metric:worker:queue", "service_investigation:worker")  # Different service, different causal group
    assert_true(EvidenceIndependenceValidator.are_independent(ev1, ev2))


def test_max_independent_set_same_service():
    """All evidence for same service should count as 1 independent piece."""
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "api", "alert:api:high_error", "service_investigation:api")  # Same causal group
    ev3 = create_evidence("ev_0003", "tc_0003", "api", "log:api:503_error", "service_investigation:api")  # Same causal group
    evidence = [ev1, ev2, ev3]
    independent_count = EvidenceIndependenceValidator.max_independent_set(evidence)
    # All same causal group = 1 independent piece
    assert_equal(independent_count, 1)


def test_max_independent_set_different_services():
    """Evidence from different services should count as independent."""
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "worker", "metric:worker:queue", "service_investigation:worker")
    evidence = [ev1, ev2]
    independent_count = EvidenceIndependenceValidator.max_independent_set(evidence)
    # Different causal groups = 2 independent pieces
    assert_equal(independent_count, 2)


def test_validate_for_action_insufficient():
    """Insufficient independent evidence for same service should fail."""
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "api", "log:api:error_log", "service_investigation:api")  # Same causal group
    allowed, reason = EvidenceIndependenceValidator.validate_for_action([ev1, ev2])
    assert_true(not allowed)
    assert_in("INSUFFICIENT_INDEPENDENT_EVIDENCE", reason)


def test_validate_for_action_sufficient():
    """Two different services with evidence should pass."""
    ev1 = create_evidence("ev_0001", "tc_0001", "api", "metric:api:error_rate", "service_investigation:api")
    ev2 = create_evidence("ev_0002", "tc_0002", "worker", "metric:worker:queue", "service_investigation:worker")  # Different causal group
    allowed, reason = EvidenceIndependenceValidator.validate_for_action([ev1, ev2])
    assert_true(allowed)
    assert_in("INDEPENDENT_EVIDENCE_SUFFICIENT", reason)


# Causal Group Generator Tests

def test_causal_group_same_signal():
    """Same underlying signal (e.g., same alert ID from different sources) should produce same causal group."""
    # Alert ID uniquely identifies the signal
    alert_group1 = generate_causal_group("get_alerts", "api", [{"id": "ALT-001", "service": "api"}])
    alert_group2 = generate_causal_group("get_alerts", "api", [{"id": "ALT-001", "service": "api"}])
    assert_equal(alert_group1, alert_group2)

    # Same deploy ID should produce same causal group
    deploy_group1 = generate_causal_group("get_deploys", "api", [{"id": "DEP-992", "service": "api"}])
    deploy_group2 = generate_causal_group("get_deploys", "api", [{"id": "DEP-992", "service": "api"}])
    assert_equal(deploy_group1, deploy_group2)


def test_causal_group_different_signals():
    """Different underlying signals (metrics, alerts, logs, deploys) should produce different causal groups."""
    metrics_group = generate_causal_group("get_metrics", "api", {"readings": {"error_rate": [1, 42]}})
    alert_group = generate_causal_group("get_alerts", "api", [{"id": "ALT-001", "service": "api"}])
    logs_group = generate_causal_group("get_logs", "api", ["[ERROR] 503 error"])
    deploy_group = generate_causal_group("get_deploys", "api", [{"id": "DEP-992", "service": "api"}])

    # All four should be different - they represent different signal types
    assert_true(metrics_group != alert_group)
    assert_true(alert_group != logs_group)
    assert_true(logs_group != deploy_group)
    assert_true(metrics_group != deploy_group)


def test_causal_group_different_services():
    """Evidence for different services should produce different causal groups."""
    api_group = generate_causal_group("get_metrics", "api", {"readings": {"error_rate": [1, 42]}})
    worker_group = generate_causal_group("get_metrics", "worker", {"readings": {"queue_depth": [10, 95]}})

    assert_true(api_group != worker_group)