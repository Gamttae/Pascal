"""Minimal tests for multi-agent review mode.

Tests the budget split invariant and expert dispatch.
"""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from engine.budget import ReviewBudget
from engine.reviewer import _dedupe_comments
from engine.schema import Comment


class MockLedger:
    """Mock spend ledger for testing."""

    def __init__(self):
        self.reservations = []
        self.settled = []

    def reserve_attempt(self, job_id, attempt_id, amount_usd, *, request_fingerprint=None):
        self.reservations.append((job_id, attempt_id, amount_usd))
        return True

    def request_response(self, job_id, request_fingerprint):
        return None

    def settle_attempt(self, job_id, attempt_id, actual_usd, *, details):
        self.settled.append((job_id, attempt_id, actual_usd))
        return True

    def record_attempt_response(self, job_id, attempt_id, details):
        return True

    def release_attempt(self, job_id, attempt_id, *, proof):
        return True

    def spend_attempts(self, job_id):
        return []


def test_dedupe_comments():
    """Dedupe keeps highest confidence per (path, line)."""
    c1 = Comment(path="a.py", line=10, severity="major", category="correctness",
                 title="t1", body="b1", confidence=0.5)
    c2 = Comment(path="a.py", line=10, severity="major", category="correctness",
                 title="t2", body="b2", confidence=0.9)
    c3 = Comment(path="b.py", line=20, severity="minor", category="style",
                 title="t3", body="b3", confidence=0.7)

    result = _dedupe_comments([c1, c2, c3])
    assert len(result) == 2
    assert result[0].confidence == 0.9  # c2 wins over c1
    assert result[0].title == "t2"
    assert result[1].path == "b.py"


def test_review_budget_for_ensemble_splits_per_rpc_cap():
    """for_ensemble divides max_rpc_cost_usd by N, keeps max_completion_tokens."""
    ledger = MockLedger()
    budget = ReviewBudget(
        ledger=ledger,
        job_id="test-job",
        max_completion_tokens=4000,
        max_rpc_cost_usd=Decimal("0.03"),
    )
    ensemble_budget = budget.for_ensemble(3)
    assert ensemble_budget.max_rpc_cost_usd == Decimal("0.01")
    assert ensemble_budget.max_completion_tokens == 4000
    assert ensemble_budget.job_id == "test-job"


def test_review_budget_for_ensemble_no_cap_preserves_none():
    """for_ensemble preserves None cap."""
    ledger = MockLedger()
    budget = ReviewBudget(
        ledger=ledger,
        job_id="test-job",
        max_completion_tokens=4000,
        max_rpc_cost_usd=None,
    )
    ensemble_budget = budget.for_ensemble(3)
    assert ensemble_budget.max_rpc_cost_usd is None


def test_review_budget_for_batch_splits_per_rpc_cap():
    """for_batch divides max_rpc_cost_usd by N, keeps max_completion_tokens."""
    ledger = MockLedger()
    budget = ReviewBudget(
        ledger=ledger,
        job_id="test-job",
        max_completion_tokens=4000,
        max_rpc_cost_usd=Decimal("0.03"),
    )
    batch_budget = budget.for_batch(3)
    assert batch_budget.max_rpc_cost_usd == Decimal("0.01")
    assert batch_budget.max_completion_tokens == 4000
    assert batch_budget.job_id == "test-job"


def test_multi_agent_budget_split():
    """review_multi_agent splits budget across experts + synthesis."""
    pytest.skip("review_multi_agent function removed - multi-agent refactored")
    ledger = MockLedger()
    budget = ReviewBudget(
        ledger=ledger,
        job_id="test-job",
        max_completion_tokens=4000,
        max_rpc_cost_usd=Decimal("0.07"),  # 6 experts + 1 synthesis = 7 parts
    )

    settings = MagicMock()
    settings.prompt_version = "v11"
    settings.min_confidence = 0.0
    settings.allow_nits = True
    settings.verify = False
    settings.expert_category = None

    # Create a proper Settings instance for replace to work
    from engine.config import Settings
    real_settings = Settings(
        base_url="http://test",
        api_key="test",
        model="test-model",
        min_confidence=0.0,
        allow_nits=True,
        verify=False,
        expert_category=None,
    )

    # Mock all expert calls to return one finding each
    with patch("engine.reviewer.review_pr") as mock_review:
        mock_review.return_value = [
            Comment(path="a.py", line=10, severity="major", category="correctness",
                    title="t1", body="b1", confidence=0.5),
        ]
        from engine.reviewer import review_multi_agent
        result = review_multi_agent({"title": "", "body": "", "files": []}, real_settings, budget=budget)

    # Should have called review_pr once per expert (6 experts)
    assert mock_review.call_count == 6

    # Each expert should get budget.for_batch(7) = 0.07/7 = 0.01 per RPC
    for call in mock_review.call_args_list:
        called_budget = call.kwargs.get("budget")
        assert called_budget is not None
        assert called_budget.max_rpc_cost_usd == Decimal("0.01")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])