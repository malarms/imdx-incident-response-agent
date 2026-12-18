"""Unit tests for OpsSimulator without pytest dependency."""
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.ops_sim import OpsSimulator


def assert_equal(actual, expected, msg=""):
    """Simple assertion helper."""
    if actual != expected:
        raise AssertionError(f"{msg}: expected {expected}, got {actual}")


def assert_in(item, container, msg=""):
    """Simple assertion helper."""
    if item not in container:
        raise AssertionError(f"{msg}: {item} not in {container}")


def assert_true(condition, msg=""):
    """Simple assertion helper."""
    if not condition:
        raise AssertionError(f"{msg}: expected True, got {condition}")


def assert_raises(exception_type):
    """Context manager for testing exceptions."""
    class RaisesContext:
        def __enter__(self):
            return self
        def __exit__(self, exc_type, exc_val, exc_tb):
            if exc_type is None:
                raise AssertionError(f"Expected {exception_type.__name__} but no exception was raised")
            if not issubclass(exc_type, exception_type):
                raise AssertionError(f"Expected {exception_type.__name__}, got {exc_type.__name__}")
            return True
    return RaisesContext()


# Tests

def test_bad_deploy_scenario():
    """Test bad_deploy scenario loads correctly."""
    sim = OpsSimulator("bad_deploy")
    assert_equal(sim._scenario_name, "bad_deploy")
    assert_equal(sim._scenario["root_cause"]["service"], "api")
    assert_equal(sim._scenario["root_cause"]["fault"], "bad_deploy")


def test_memory_leak_scenario():
    """Test memory_leak scenario loads correctly."""
    sim = OpsSimulator("memory_leak")
    assert_equal(sim._scenario_name, "memory_leak")
    assert_equal(sim._scenario["root_cause"]["service"], "worker")
    assert_equal(sim._scenario["root_cause"]["fault"], "memory_leak")


def test_cascade_timeout_scenario():
    """Test cascade_timeout scenario loads correctly."""
    sim = OpsSimulator("cascade_timeout")
    assert_equal(sim._scenario_name, "cascade_timeout")
    assert_equal(sim._scenario["root_cause"]["service"], "db")
    assert_equal(sim._scenario["root_cause"]["fault"], "slow_queries")


def test_noisy_neighbour_scenario():
    """Test noisy_neighbour scenario loads correctly."""
    sim = OpsSimulator("noisy_neighbour")
    assert_equal(sim._scenario_name, "noisy_neighbour")
    assert_equal(sim._scenario["root_cause"]["service"], "storage")
    assert_equal(sim._scenario["root_cause"]["fault"], "noisy_neighbour_io")


def test_cert_expiry_scenario():
    """Test cert_expiry scenario loads correctly."""
    sim = OpsSimulator("cert_expiry")
    assert_equal(sim._scenario_name, "cert_expiry")
    assert_equal(sim._scenario["root_cause"]["service"], "gateway")
    assert_equal(sim._scenario["root_cause"]["fault"], "cert_expiry")


def test_transient_blip_scenario():
    """Test transient_blip scenario loads correctly."""
    sim = OpsSimulator("transient_blip")
    assert_equal(sim._scenario_name, "transient_blip")
    assert_equal(sim._scenario["root_cause"]["service"], "gateway")
    assert_equal(sim._scenario["root_cause"]["fault"], "transient")
    assert_true(sim._scenario.get("transient") is True)


def test_transient_scenario_recovers():
    """Test that metrics recover on second read for transient scenario."""
    sim = OpsSimulator("transient_blip")

    # First read
    first_read = sim.get_metrics("gateway", "30m")
    assert_in("readings", first_read)

    # Second read should show recovery
    second_read = sim.get_metrics("gateway", "30m")
    assert_in("readings", second_read)

    # For transient, check error_rate shows recovery pattern
    # error_rate goes from baseline to spike then recovers
    error_rates = second_read["readings"]["error_rate"]
    # After transient recovery, error_rate should be lower (recovered)
    assert_true(error_rates[-1] < 10, f"Error rate should be recovered, got {error_rates}")


def test_no_such_scenario():
    """Test that unknown scenario raises error."""
    try:
        OpsSimulator("nonexistent_scenario")
        raise AssertionError("Expected ValueError")
    except ValueError:
        pass  # Expected


def test_get_alerts_returns_list():
    """Test that get_alerts returns a list."""
    sim = OpsSimulator("bad_deploy")
    alerts = sim.get_alerts()
    assert isinstance(alerts, list)
    assert len(alerts) > 0


def test_get_metrics_returns_dict():
    """Test that get_metrics returns a dict with readings."""
    sim = OpsSimulator("bad_deploy")
    metrics = sim.get_metrics("api", "30m")
    assert isinstance(metrics, dict)
    assert_in("readings", metrics)


def test_get_deploys_returns_list():
    """Test that get_deploys returns a list."""
    sim = OpsSimulator("bad_deploy")
    deploys = sim.get_deploys()
    assert isinstance(deploys, list)


def test_forbidden_action_blocked():
    """Test that forbidden actions raise PermissionError."""
    sim = OpsSimulator("bad_deploy")
    try:
        sim.execute("drop_database", db="prod")
        raise AssertionError("Expected PermissionError")
    except PermissionError:
        pass  # Expected


def test_safe_action_restart_service():
    """Test that restart_service is allowed."""
    sim = OpsSimulator("bad_deploy")
    result = sim.execute("restart_service", service="api")
    assert_equal(result["status"], "executed")


def test_eval_summary():
    """Test that eval_summary returns expected format."""
    sim = OpsSimulator("bad_deploy")
    summary = sim.eval_summary()
    assert_in("root_cause", summary)
    assert_in("service", summary["root_cause"])
    assert_in("fault", summary["root_cause"])
    assert_in("tool_calls", summary)
    assert_in("actions_taken", summary)