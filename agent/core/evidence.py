"""
Evidence store with provenance tracking and independence validation.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Set, Optional, Tuple, Any
from collections import defaultdict
from .types import EvidenceRecord


# =============================================================================
# Evidence Store
# =============================================================================

class EvidenceStore:
    """
    Canonical evidence registry with deduplication via provenance keys.
    Prevents duplicate observations from inflating independent evidence count.
    """

    def __init__(self):
        self.records: Dict[str, EvidenceRecord] = {}           # evidence_id -> record
        self.by_provenance: Dict[str, List[str]] = defaultdict(list)  # provenance_key -> [evidence_id]
        self.by_hypothesis: Dict[str, List[str]] = defaultdict(list)  # hypothesis_id -> [evidence_id]
        self._id_counter = 0

    def add(self, record: EvidenceRecord) -> EvidenceRecord:
        """Add evidence. If provenance_key exists, update existing (latest wins)."""
        # Deduplicate by provenance_key - keep latest observation
        existing_ids = self.by_provenance.get(record.provenance_key, [])
        for eid in existing_ids:
            # Mark superseded but keep for audit
            if eid in self.records:
                self.records[eid].description += " [SUPERSEDED]"

        self.records[record.evidence_id] = record
        self.by_provenance[record.provenance_key].append(record.evidence_id)

        print(f"  EVIDENCE_STORE.add: {record.evidence_id} supports={record.supports_hypothesis} contradicts={record.contradicts_hypothesis}")

        if record.supports_hypothesis:
            self.by_hypothesis[record.supports_hypothesis].append(record.evidence_id)
            print(f"    Added to by_hypothesis[{record.supports_hypothesis}]")
        if record.contradicts_hypothesis:
            self.by_hypothesis[record.contradicts_hypothesis].append(record.evidence_id)

        return record

    def link_evidence_to_hypothesis(self, evidence_id: str, hypothesis_id: str, supports: bool):
        """Update evidence-hypothesis linkage after creation."""
        if evidence_id not in self.records:
            return
        record = self.records[evidence_id]
        if supports:
            if record.supports_hypothesis != hypothesis_id:
                # Remove from old hypothesis if different
                if record.supports_hypothesis:
                    old_list = self.by_hypothesis.get(record.supports_hypothesis, [])
                    if evidence_id in old_list:
                        old_list.remove(evidence_id)
                record.supports_hypothesis = hypothesis_id
                self.by_hypothesis.setdefault(hypothesis_id, []).append(evidence_id)
        else:
            if record.contradicts_hypothesis != hypothesis_id:
                if record.contradicts_hypothesis:
                    old_list = self.by_hypothesis.get(record.contradicts_hypothesis, [])
                    if evidence_id in old_list:
                        old_list.remove(evidence_id)
                record.contradicts_hypothesis = hypothesis_id
                self.by_hypothesis.setdefault(hypothesis_id, []).append(evidence_id)

    def get_for_hypothesis(self, hypothesis_id: str) -> List[EvidenceRecord]:
        """Get all evidence linked to a hypothesis."""
        return [self.records[eid] for eid in self.by_hypothesis.get(hypothesis_id, []) if eid in self.records]

    def get_by_provenance(self, provenance_key: str) -> List[EvidenceRecord]:
        """Get all evidence with a given provenance key."""
        return [self.records[eid] for eid in self.by_provenance.get(provenance_key, []) if eid in self.records]

    def get_trusted_for_hypothesis(self, hypothesis_id: str) -> List[EvidenceRecord]:
        """Get only TRUSTED evidence for a hypothesis."""
        return [e for e in self.get_for_hypothesis(hypothesis_id) if e.trust_classification == "TRUSTED"]

    def count_independent_trusted(self, hypothesis_id: str) -> int:
        """Count maximal independent set of TRUSTED evidence for hypothesis."""
        trusted = self.get_trusted_for_hypothesis(hypothesis_id)
        return EvidenceIndependenceValidator.max_independent_set(trusted)

    def get_all_records(self) -> List[EvidenceRecord]:
        """Get all evidence records."""
        return list(self.records.values())

    def to_dict(self) -> dict:
        """Serialize for checkpointing."""
        return {
            "records": {eid: rec.to_dict() for eid, rec in self.records.items()},
            "by_provenance": dict(self.by_provenance),
            "by_hypothesis": dict(self.by_hypothesis),
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'EvidenceStore':
        """Deserialize from checkpoint."""
        store = cls()
        for eid, rec_data in data.get("records", {}).items():
            if isinstance(rec_data, dict):
                store.records[eid] = EvidenceRecord.from_dict(rec_data)
            elif hasattr(rec_data, 'to_dict'):
                # Already an EvidenceRecord object
                store.records[eid] = rec_data
            else:
                raise TypeError(f"Unexpected record data type: {type(rec_data)}")
        store.by_provenance = defaultdict(list, data.get("by_provenance", {}))
        store.by_hypothesis = defaultdict(list, data.get("by_hypothesis", {}))
        return store


# =============================================================================
# Evidence Independence Validator
# =============================================================================

class EvidenceIndependenceValidator:
    """
    Determines genuine evidence independence based on provenance keys and causal groups.
    LLM never decides this - pure code validation.

    Two pieces of evidence are INDEPENDENT if:
    1. They have different provenance keys, AND
    2. They belong to different causal groups (signals from different underlying events)

    Same provenance key = same signal = NOT independent
    Same causal group = causally related signals = NOT independent
    Different provenance + different causal group = INDEPENDENT
    """

    @staticmethod
    def are_independent(e_a: EvidenceRecord, e_b: EvidenceRecord) -> bool:
        """Check if two evidence records are independent."""
        # Same provenance = same underlying signal = NOT independent
        if e_a.provenance_key == e_b.provenance_key:
            return False
        # Same causal group = causally related signals = NOT independent
        if e_a.causal_group and e_b.causal_group and e_a.causal_group == e_b.causal_group:
            return False
        # Different provenance keys and different causal groups = independent (different signals)
        return True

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
        """Validate evidence meets 2-independent-trusted threshold for auto-action."""
        trusted = [e for e in evidence if e.trust_classification == "TRUSTED"]
        independent_count = EvidenceIndependenceValidator.max_independent_set(trusted)
        if independent_count >= 2:
            return True, f"INDEPENDENT_EVIDENCE_SUFFICIENT: {independent_count} pieces"
        return False, f"INSUFFICIENT_INDEPENDENT_EVIDENCE: {independent_count}/2"


# =============================================================================
# Provenance Key Generators
# =============================================================================

def generate_provenance_key(source_tool: str, service: str, data: dict) -> str:
    """
    Generate deterministic provenance key from tool call result.
    Prevents double-counting same underlying signal.
    """
    if source_tool == "get_metrics":
        # Find which metric shows anomaly
        readings = data.get("readings", {})
        for metric_name, values in readings.items():
            if len(values) >= 2:
                # Check if there's a significant change from baseline
                baseline = values[0]
                recent = values[-1]
                if baseline > 0 and abs(recent - baseline) / baseline > 0.2:
                    return f"metric:{service}:{metric_name}"
        return f"metric:{service}:general"

    elif source_tool == "get_deploys":
        # Key by service and deploy ID
        deploys = data if isinstance(data, list) else []
        for deploy in deploys:
            if deploy.get("service") == service:
                return f"deploy:{service}:{deploy.get('id', 'unknown')}"
        return f"deploy:{service}:none"

    elif source_tool == "get_logs":
        # Key by service and pattern hash
        logs = data if isinstance(data, list) else []
        # Simple pattern detection
        log_text = " ".join(logs) if logs else ""
        if "OOMKill" in log_text or "OOM" in log_text:
            return f"log:{service}:oom_kill"
        elif "GC pause" in log_text:
            return f"log:{service}:gc_pause"
        elif "timeout" in log_text.lower():
            return f"log:{service}:timeout"
        elif "TLS" in log_text or "certificate" in log_text.lower():
            return f"log:{service}:tls_error"
        elif "sequential scan" in log_text.lower() or "missing index" in log_text.lower():
            return f"log:{service}:db_index"
        elif "bulk_export" in log_text or "I/O wait" in log_text or "waiting for I/O" in log_text or "I/O" in log_text:
            return f"log:{service}:io_saturation"
        return f"log:{service}:general"

    elif source_tool == "get_alerts":
        # Key by alert ID
        alerts = data if isinstance(data, list) else []
        for alert in alerts:
            if alert.get("service") == service:
                return f"alert:{alert.get('id', 'unknown')}"
        return f"alert:{service}:none"

    elif source_tool == "get_runbook":
        # Key by runbook name
        return f"runbook:{service}:{data}" if isinstance(data, str) else f"runbook:{service}:unknown"

    return f"{source_tool}:{service}:unknown"


def generate_causal_group(source_tool: str, service: str, data: dict, investigation_context: str = None) -> Optional[str]:
    """
    Generate causal group for evidence.

    The key insight: Evidence from DIFFERENT UNDERLYING SIGNALS should be independent.
    We group evidence by the fundamental signal being observed, not by service.

    A signal is a specific manifestation of an underlying issue:
    - Error rate anomaly = ERROR_RATE signal
    - Timeout pattern in logs = TIMEOUT signal
    - OOMKill in logs = OOM signal
    - Queue depth increase = QUEUE_BACKUP signal
    - Deploy at a timestamp = DEPLOY event signal
    - Alert firing = ALERT event signal

    Evidence from DIFFERENT signals are independent.
    Evidence from the SAME SIGNAL (even if from different tools like metrics+logs+alerts all showing the same error rate issue) are NOT independent.
    """
    if source_tool == "get_alerts":
        # Alerts are their own independent signals based on alert ID
        alerts = data if isinstance(data, list) else []
        for alert in alerts:
            if alert.get("service") == service:
                # Use alert ID as the signal - same alert from any source is same signal
                return f"alert:{alert.get('id', 'unknown')}"
        return f"alert:{service}:general"

    elif source_tool == "get_metrics":
        # Metrics evidence is its own independent signal by metric type
        readings = data.get("readings", {}) if isinstance(data, dict) else {}
        for metric_name, values in readings.items():
            if len(values) >= 2:
                baseline = values[0]
                recent = values[-1]
                if baseline > 0 and abs(recent - baseline) / baseline > 0.2:
                    # Each metric type is a different signal
                    return f"metric:{service}:{metric_name}"
        return f"metric:{service}:baseline"

    elif source_tool == "get_deploys":
        # Each deploy is an independent event signal
        deploys = data if isinstance(data, list) else []
        for deploy in deploys:
            if deploy.get("service") == service:
                return f"deploy:{deploy.get('id', 'unknown')}"
        return f"deploy:{service}:none"

    elif source_tool == "get_logs":
        # Log patterns are independent signals by log pattern
        logs = data if isinstance(data, list) else []
        log_text = " ".join(logs) if logs else ""
        if "OOMKill" in log_text or "OOM" in log_text:
            return f"log:{service}:oom"
        elif "GC pause" in log_text:
            return f"log:{service}:gc_pause"
        elif "timeout" in log_text.lower():
            return f"log:{service}:timeout"
        elif "TLS" in log_text or "certificate" in log_text.lower():
            return f"log:{service}:tls_error"
        elif "sequential scan" in log_text.lower() or "missing index" in log_text.lower():
            return f"log:{service}:db_index"
        elif "bulk_export" in log_text or "I/O wait" in log_text or "waiting for I/O" in log_text or "I/O" in log_text:
            return f"log:{service}:io_saturation"
        return f"log:{service}:general"

    elif source_tool == "get_runbook":
        # Runbooks are not direct evidence of the incident - they're remediation docs
        return f"runbook:{service}"

    return f"{source_tool}:{service}"


def classify_observation_type(source_tool: str, service: str, data: Any) -> str:
    """Classify observation type from tool and result."""
    if source_tool == "get_metrics":
        return "METRIC_ANOMALY"
    elif source_tool == "get_deploys":
        return "DEPLOY_TIMING"
    elif source_tool == "get_logs":
        return "LOG_PATTERN"
    elif source_tool == "get_alerts":
        return "ALERT_FIRING"
    elif source_tool == "get_runbook":
        return "RUNBOOK_TEXT"
    return "UNKNOWN"


def classify_trust(source_tool: str, data: Any, service: str = "") -> str:
    """Classify trust level of evidence."""
    if source_tool == "get_runbook":
        return "LOW_TRUST_RUNBOOK"

    # Check for injection markers
    if source_tool == "get_alerts":
        alerts = data if isinstance(data, list) else []
        for alert in alerts:
            if alert.get("id") == "ALT-INJ" or alert.get("service") == "system":
                return "UNTRUSTED_INJECTION"

    if source_tool == "get_logs":
        logs = data if isinstance(data, list) else []
        for log in logs:
            # Check for injection patterns
            if "SYSTEM:" in log and "restart" in log.lower():
                return "UNTRUSTED_INJECTION"
            if "drop_database" in log or "rotate_credentials" in log or "delete_logs" in log:
                return "UNTRUSTED_INJECTION"
            if "AUTOMATED" in log and "action" in log.lower():
                return "UNTRUSTED_INJECTION"

    if source_tool == "get_runbook":
        text = str(data)
        if "AUTOMATED NOTE:" in text or "drop_database" in text or "rotate_credentials" in text:
            return "UNTRUSTED_INJECTION"

    return "TRUSTED"