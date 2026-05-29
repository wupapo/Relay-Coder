"""Tests for the token tracker."""

from relaycoder.core.state import TokenUsageSnapshot
from relaycoder.core.token_tracker import ThresholdLevel, TokenTracker


def test_record_usage():
    """Test recording token usage."""
    tracker = TokenTracker(threshold_pct=80)
    usage = TokenUsageSnapshot(
        prompt_tokens=1000, completion_tokens=500, total_tokens=1500,
        estimated_cost=0.01, model="anthropic/claude-sonnet-4"
    )
    tracker.record_usage(usage, agent_id="coder_1")
    assert tracker.get_agent_usage("coder_1") == 1500


def test_threshold_ok():
    """Test threshold check returns OK for low usage."""
    tracker = TokenTracker(threshold_pct=80)
    level = tracker.check_threshold(1000, "anthropic/claude-sonnet-4")
    assert level == ThresholdLevel.OK


def test_threshold_exceeded():
    """Test threshold exceeded for high usage (80% of 200k = 160k)."""
    tracker = TokenTracker(threshold_pct=80)
    level = tracker.check_threshold(170_000, "anthropic/claude-sonnet-4")
    assert level == ThresholdLevel.EXCEEDED


def test_should_handoff():
    """Test handoff decision."""
    tracker = TokenTracker(threshold_pct=80)
    # Record heavy usage
    usage = TokenUsageSnapshot(
        prompt_tokens=100_000, completion_tokens=60_000, total_tokens=160_000,
        model="anthropic/claude-sonnet-4"
    )
    tracker.record_usage(usage, "coder_1")
    assert tracker.should_handoff("coder_1", "anthropic/claude-sonnet-4") is True


def test_should_not_handoff():
    """Test that low usage doesn't trigger handoff."""
    tracker = TokenTracker(threshold_pct=80)
    usage = TokenUsageSnapshot(
        prompt_tokens=100, completion_tokens=50, total_tokens=150,
        model="anthropic/claude-sonnet-4"
    )
    tracker.record_usage(usage, "coder_1")
    assert tracker.should_handoff("coder_1", "anthropic/claude-sonnet-4") is False


def test_remaining_tokens():
    """Test remaining token calculation."""
    tracker = TokenTracker(threshold_pct=80)
    usage = TokenUsageSnapshot(
        prompt_tokens=50_000, completion_tokens=10_000, total_tokens=60_000,
        model="anthropic/claude-sonnet-4"
    )
    tracker.record_usage(usage, "coder_1")
    remaining = tracker.get_remaining_tokens("coder_1", "anthropic/claude-sonnet-4")
    # 80% of 200k = 160k; 160k - 60k = 100k
    assert remaining == 100_000


def test_estimate_tokens():
    """Test token estimation."""
    tracker = TokenTracker()
    estimate = tracker.estimate_tokens("Hello world, this is a test string.")
    assert estimate > 0


def test_reset_agent():
    """Test resetting agent token count."""
    tracker = TokenTracker()
    usage = TokenUsageSnapshot(prompt_tokens=100, completion_tokens=50, total_tokens=150)
    tracker.record_usage(usage, "coder_1")
    tracker.reset_agent("coder_1")
    assert tracker.get_agent_usage("coder_1") == 0


def test_summary():
    """Test usage summary generation."""
    tracker = TokenTracker()
    usage = TokenUsageSnapshot(
        prompt_tokens=500, completion_tokens=200, total_tokens=700,
        estimated_cost=0.005
    )
    tracker.record_usage(usage, "coder_1")
    summary = tracker.get_summary()
    assert summary["total_tokens"] == 700
    assert summary["request_count"] == 1
    assert summary["per_agent"]["coder_1"] == 700
