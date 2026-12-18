"""Unit tests for BudgetGuard without pytest dependency."""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.core.budget_guard import BudgetGuard


def assert_equal(actual, expected, msg=""):
    if actual != expected:
        raise AssertionError(f"{msg}: expected {expected}, got {actual}")


def assert_true(condition, msg=""):
    if not condition:
        raise AssertionError(f"{msg}: expected True, got {condition}")


def assert_in(item, container, msg=""):
    if item not in container:
        raise AssertionError(f"{msg}: {item} not in {container}")


def test_initial_state():
    """Test initial budget state."""
    guard = BudgetGuard()
    assert_equal(guard.tool_calls, 0)
    assert_equal(guard.llm_calls, 0)
    assert_equal(guard.max_tool_calls, 25)
    assert_equal(guard.max_llm_calls, 12)


def test_tool_budget_check():
    """Test tool budget check and increment."""
    guard = BudgetGuard()
    allowed, reason = guard.check_tool_budget("get_metrics")
    assert_true(allowed)
    assert_equal(reason, "ALLOWED")
    assert_equal(guard.tool_calls, 1)


def test_llm_budget_check():
    """Test LLM budget check and increment."""
    guard = BudgetGuard()
    allowed, reason = guard.check_llm_budget()
    assert_true(allowed)
    assert_equal(reason, "ALLOWED")
    assert_equal(guard.llm_calls, 1)


def test_tool_budget_exhaustion():
    """Test that tool budget exhausts after max calls."""
    guard = BudgetGuard(max_tool_calls=3)
    for i in range(3):
        allowed, _ = guard.check_tool_budget(f"tool_{i}")
        assert_true(allowed)
    allowed, reason = guard.check_tool_budget("tool_4")
    assert_true(not allowed)
    assert_true("TOOL_BUDGET_EXHAUSTED" in reason)


def test_llm_budget_exhaustion():
    """Test that LLM budget exhausts after max calls."""
    guard = BudgetGuard(max_llm_calls=2)
    for i in range(2):
        allowed, _ = guard.check_llm_budget()
        assert_true(allowed)
    allowed, reason = guard.check_llm_budget()
    assert_true(not allowed)
    assert_true("LLM_BUDGET_EXHAUSTED" in reason)


def test_get_state_for_checkpoint():
    """Test state serialization for checkpointing."""
    guard = BudgetGuard()
    guard.check_tool_budget("get_metrics")
    guard.check_llm_budget()
    state = guard.get_state_for_checkpoint()
    assert_equal(state["tool_calls"], 1)
    assert_equal(state["llm_calls"], 1)
    assert_in("tool_history", state)


def test_restore_from_checkpoint():
    """Test restoring state from checkpoint."""
    guard = BudgetGuard()
    checkpoint = {"tool_calls": 5, "llm_calls": 2, "tool_history": []}
    guard.restore_from_checkpoint(checkpoint)
    assert_equal(guard.tool_calls, 5)
    assert_equal(guard.llm_calls, 2)


def test_restore_from_stale_checkpoint():
    """Test that restoring from stale checkpoint doesn't overwrite progress."""
    guard = BudgetGuard()
    guard.check_tool_budget("tool_1")  # 1 call
    stale_checkpoint = {"tool_calls": 0, "llm_calls": 0, "tool_history": []}
    guard.restore_from_checkpoint(stale_checkpoint)
    assert_equal(guard.tool_calls, 1)  # Should keep the higher value