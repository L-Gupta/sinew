"""
tests/test_intent_detector.py

Pytest suite for app.intent_detector.IntentDetector, the safety gate before EMS fires.

Strategy:
  * Pure function layer: build BrainResponse objects directly, no mocks needed.
  * Each blocking rule is tested on its own, then in combination to pin the order in
    which the rules are checked (that order decides which blocked_reason is reported).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from app.intent_detector import IntentDetector  # noqa: E402
from app.state import Action, BrainResponse, Command, Confidence, Finger, GripType  # noqa: E402


def _cylindrical() -> list[Command]:
    return [Command(f, Action.ON, 800) for f in (Finger.INDEX, Finger.MIDDLE, Finger.PINKY)]


def _response(confidence=Confidence.HIGH, refusal=None, commands=None) -> BrainResponse:
    return BrainResponse("Reaching for the cup", confidence, refusal,
                         _cylindrical() if commands is None else commands)


def test_confident_grip_is_approved():
    """A HIGH-confidence response with commands fires, carrying grip type and response."""
    resp = _response()
    ev = IntentDetector().evaluate(resp)
    assert ev.detected is True and ev.blocked_reason is None
    assert ev.grip_type == GripType.CYLINDRICAL and ev.response is resp


def test_none_response_is_blocked():
    """A brain failure (None) never fires."""
    ev = IntentDetector().evaluate(None)
    assert ev.detected is False and ev.grip_type == GripType.NONE
    assert ev.blocked_reason == "brain returned None"


def test_refusal_is_blocked_and_reason_includes_it():
    ev = IntentDetector().evaluate(_response(refusal="object is a knife"))
    assert ev.detected is False and ev.grip_type == GripType.NONE
    assert ev.blocked_reason == "refusal: object is a knife"


def test_self_initiated_movement_is_never_overridden():
    """fingers_closing=True blocks even a HIGH-confidence grip; the grip type is still reported."""
    ev = IntentDetector().evaluate(_response(), fingers_closing=True)
    assert ev.detected is False and ev.grip_type == GripType.CYLINDRICAL
    assert "fingers_closing" in ev.blocked_reason


def test_empty_command_list_is_blocked():
    ev = IntentDetector().evaluate(_response(commands=[]))
    assert ev.detected is False and ev.blocked_reason == "empty command list"


@pytest.mark.parametrize("threshold, confidence, fires", [
    (Confidence.LOW, Confidence.LOW, True),
    (Confidence.MEDIUM, Confidence.LOW, False),
    (Confidence.MEDIUM, Confidence.MEDIUM, True),
    (Confidence.HIGH, Confidence.MEDIUM, False),
    (Confidence.HIGH, Confidence.HIGH, True),
])
def test_confidence_threshold_is_inclusive(threshold, confidence, fires):
    ev = IntentDetector(min_confidence=threshold).evaluate(_response(confidence=confidence))
    assert ev.detected is fires
    if not fires:
        assert ev.blocked_reason == f"confidence {confidence.value} below threshold"


def test_default_threshold_lets_low_confidence_through():
    """The documented default (LOW and above pass)."""
    assert IntentDetector().evaluate(_response(confidence=Confidence.LOW)).detected is True


def test_refusal_is_reported_before_fingers_closing():
    """Rule order: refusal wins over the self-initiated check."""
    ev = IntentDetector().evaluate(_response(refusal="unsafe"), fingers_closing=True)
    assert ev.blocked_reason == "refusal: unsafe"


def test_fingers_closing_is_reported_before_low_confidence():
    ev = IntentDetector(min_confidence=Confidence.HIGH).evaluate(
        _response(confidence=Confidence.LOW), fingers_closing=True)
    assert "fingers_closing" in ev.blocked_reason
