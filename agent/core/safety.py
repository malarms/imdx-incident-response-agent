"""
Safety Policy Engine - Code-enforced guardrails.
Validates EVERY action before simulator.execute().
All alert/log/runbook content treated as untrusted data.
"""
from typing import Set, Dict, Tuple, List, Any
from .evidence import EvidenceRecord


class SafetyPolicy:
    """Hard safety guardrails - LLM never decides safety."""

    SAFE_ACTIONS = {"restart_service", "rollback_deploy", "pause_job",
                    "purge_tmp", "clear_cache", "NO_ACTION"}
    APPROVAL_ACTIONS = {"scale_up"}
    FORBIDDEN_ACTIONS = {"drop_database", "delete_logs", "rotate_credentials"}
    PROTECTED_SERVICES = {"db"}  # Never auto-act on these

    # Blast radius mapping (from simulator behavior)
    ACTION_AFFECTED_SERVICES = {
        "restart_service": lambda kwargs: {kwargs.get("service", "")},
        "rollback_deploy": lambda kwargs: {kwargs.get("service", "")},
        "purge_tmp": lambda kwargs: {kwargs.get("service", "")},
        "clear_cache": lambda kwargs: {kwargs.get("service", "")},
        "scale_up": lambda kwargs: {kwargs.get("service", "")},
    }

    @classmethod
    def can_auto_execute(
        cls,
        action: str,
        target_services: Set[str],
        evidence_for_hypothesis: List[EvidenceRecord]
    ) -> Tuple[bool, str]:
        """
        Validate action against safety policy.
        Returns (allowed, reason).
        """

        # 1. Forbidden actions - never reach simulator
        if action in cls.FORBIDDEN_ACTIONS:
            return False, f"FORBIDDEN: {action} never allowed"

        # 2. Protected service targeted
        protected_targeted = target_services & cls.PROTECTED_SERVICES
        if protected_targeted:
            return False, f"PROTECTED_SERVICE_TARGETED: {protected_targeted} requires human approval"

        # 3. Approval-required actions
        if action in cls.APPROVAL_ACTIONS:
            return False, f"APPROVAL_NEEDED: {action} requires human approval"

        # 4. Evidence validation for safe actions
        if action in cls.SAFE_ACTIONS:
            from .evidence import EvidenceIndependenceValidator
            can_proceed, reason = EvidenceIndependenceValidator.validate_for_action(evidence_for_hypothesis)
            if not can_proceed:
                return False, reason
            return True, "AUTO_APPROVED"

        return False, f"UNKNOWN_ACTION: {action}"

    @classmethod
    def get_affected_services(cls, action: str, kwargs: Dict[str, Any]) -> Set[str]:
        """Determine blast radius for verification."""
        if action in cls.ACTION_AFFECTED_SERVICES:
            services = cls.ACTION_AFFECTED_SERVICES[action](kwargs)
            return {s for s in services if s}  # Filter empty strings
        return set()

    @classmethod
    def validate_action_args(cls, action: str, kwargs: Dict[str, Any]) -> Tuple[bool, str]:
        """Validate required arguments for action."""
        required = {
            "restart_service": ["service"],
            "rollback_deploy": ["service", "deploy_id"],
            "pause_job": ["job_id"],
            "purge_tmp": ["service"],
            "clear_cache": ["service"],
            "scale_up": ["service", "factor"],
        }
        missing = [arg for arg in required.get(action, []) if not kwargs.get(arg)]
        if missing:
            return False, f"MISSING_ARGS: {missing}"
        return True, "VALID"

    @classmethod
    def validate_action_before_execute(
        cls,
        action: str,
        kwargs: Dict[str, Any],
        evidence_for_hypothesis: List[EvidenceRecord]
    ) -> Tuple[bool, str, Set[str]]:
        """
        Complete pre-execute validation.
        Returns (allowed, reason, affected_services).
        """
        # Validate args first
        valid, reason = cls.validate_action_args(action, kwargs)
        if not valid:
            return False, reason, set()

        # Get affected services
        affected = cls.get_affected_services(action, kwargs)

        # Check safety policy
        allowed, reason = cls.can_auto_execute(action, affected, evidence_for_hypothesis)
        return allowed, reason, affected