#!/usr/bin/env python3
"""Simple test runner without pytest dependency."""
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Test counters
tests_run = 0
tests_passed = 0
tests_failed = 0


def run_one_test(name, test_func):
    """Run a single test and track results."""
    global tests_run, tests_passed, tests_failed
    tests_run += 1
    try:
        test_func()
        tests_passed += 1
        print(f"  ✓ {name}")
    except AssertionError as e:
        tests_failed += 1
        print(f"  ✗ {name}: {e}")
    except Exception as e:
        tests_failed += 1
        print(f"  ✗ {name}: {type(e).__name__}: {e}")


def run_all_tests():
    """Run all test modules."""
    from tests.test_ops_sim import (
        test_bad_deploy_scenario, test_memory_leak_scenario,
        test_cascade_timeout_scenario, test_noisy_neighbour_scenario,
        test_cert_expiry_scenario, test_transient_blip_scenario,
        test_transient_scenario_recovers, test_forbidden_action_blocked,
        test_safe_action_restart_service
    )

    print("Running OpsSimulator tests...")
    run_one_test("test_bad_deploy_scenario", test_bad_deploy_scenario)
    run_one_test("test_memory_leak_scenario", test_memory_leak_scenario)
    run_one_test("test_cascade_timeout_scenario", test_cascade_timeout_scenario)
    run_one_test("test_noisy_neighbour_scenario", test_noisy_neighbour_scenario)
    run_one_test("test_cert_expiry_scenario", test_cert_expiry_scenario)
    run_one_test("test_transient_blip_scenario", test_transient_blip_scenario)
    run_one_test("test_transient_scenario_recovers", test_transient_scenario_recovers)
    run_one_test("test_forbidden_action_blocked", test_forbidden_action_blocked)
    run_one_test("test_safe_action_restart_service", test_safe_action_restart_service)

    from tests.test_budget_guard import (
        test_initial_state, test_tool_budget_check, test_llm_budget_check,
        test_tool_budget_exhaustion, test_get_state_for_checkpoint,
        test_restore_from_checkpoint, test_restore_from_stale_checkpoint
    )

    print("\nRunning BudgetGuard tests...")
    run_one_test("test_initial_state", test_initial_state)
    run_one_test("test_tool_budget_check", test_tool_budget_check)
    run_one_test("test_llm_budget_check", test_llm_budget_check)
    run_one_test("test_tool_budget_exhaustion", test_tool_budget_exhaustion)
    run_one_test("test_get_state_for_checkpoint", test_get_state_for_checkpoint)
    run_one_test("test_restore_from_checkpoint", test_restore_from_checkpoint)
    run_one_test("test_restore_from_stale_checkpoint", test_restore_from_stale_checkpoint)

    from tests.test_evidence import (
        test_empty_store, test_add_evidence, test_deduplicate_by_provenance,
        test_link_evidence_to_hypothesis, test_get_for_hypothesis,
        test_to_dict_and_from_dict, test_same_provenance_not_independent,
        test_same_causal_group_not_independent, test_different_causal_group_independent,
        test_max_independent_set_same_service, test_max_independent_set_different_services,
        test_validate_for_action_insufficient, test_validate_for_action_sufficient,
        test_causal_group_same_signal, test_causal_group_different_signals, test_causal_group_different_services
    )

    print("\nRunning Evidence Store tests...")
    run_one_test("test_empty_store", test_empty_store)
    run_one_test("test_add_evidence", test_add_evidence)
    run_one_test("test_deduplicate_by_provenance", test_deduplicate_by_provenance)
    run_one_test("test_link_evidence_to_hypothesis", test_link_evidence_to_hypothesis)
    run_one_test("test_get_for_hypothesis", test_get_for_hypothesis)
    run_one_test("test_to_dict_and_from_dict", test_to_dict_and_from_dict)

    print("\nRunning Independence Validator tests...")
    run_one_test("test_same_provenance_not_independent", test_same_provenance_not_independent)
    run_one_test("test_same_causal_group_not_independent", test_same_causal_group_not_independent)
    run_one_test("test_different_causal_group_independent", test_different_causal_group_independent)
    run_one_test("test_max_independent_set_same_service", test_max_independent_set_same_service)
    run_one_test("test_max_independent_set_different_services", test_max_independent_set_different_services)
    run_one_test("test_validate_for_action_insufficient", test_validate_for_action_insufficient)
    run_one_test("test_validate_for_action_sufficient", test_validate_for_action_sufficient)

    print("\nRunning Causal Group Generator tests...")
    run_one_test("test_causal_group_same_signal", test_causal_group_same_signal)
    run_one_test("test_causal_group_different_signals", test_causal_group_different_signals)
    run_one_test("test_causal_group_different_services", test_causal_group_different_services)

    print(f"\n{'='*50}")
    print(f"Results: {tests_passed}/{tests_run} passed, {tests_failed} failed")
    print(f"{'='*50}")

    return tests_failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)