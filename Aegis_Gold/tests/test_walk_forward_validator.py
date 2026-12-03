"""Chronological and purged walk-forward split regression tests."""
import numpy as np
import pytest
from brain.walk_forward_validator import PurgedWalkForwardCV


def test_splits_are_strictly_chronological_and_embargoed():
    n = 120
    cv = PurgedWalkForwardCV(n_splits=4, embargo_pct=0.05)
    splits = cv.split(np.zeros((n, 2)), np.zeros(n), list(range(n)))
    assert splits
    for train_idx, test_idx in splits:
        assert len(train_idx) > 0
        assert len(test_idx) > 0
        assert train_idx.max() < test_idx.min()
        assert np.all(np.diff(train_idx) > 0)
        assert np.all(np.diff(test_idx) > 0)
        assert test_idx.min() - train_idx.max() > 1


@pytest.mark.parametrize("times", [
    [0, 1, 2, 4, 3, 5],
    [0, 1, 1, 2, 3, 4],
    [0, 1, 2, 3, float("nan"), 5],
])
def test_unsorted_duplicate_or_nonfinite_timestamps_rejected(times):
    cv = PurgedWalkForwardCV(n_splits=2, embargo_pct=0.1)
    with pytest.raises(ValueError):
        cv.split(np.zeros((6, 1)), np.zeros(6), times)


def test_mismatched_lengths_rejected():
    cv = PurgedWalkForwardCV()
    with pytest.raises(ValueError):
        cv.split(np.zeros((6, 1)), np.zeros(5), list(range(6)))


def test_too_few_samples_for_requested_splits_rejected():
    cv = PurgedWalkForwardCV(n_splits=5, embargo_pct=0.0)
    with pytest.raises(ValueError):
        cv.split(np.zeros((3, 1)), np.zeros(3), list(range(3)))
