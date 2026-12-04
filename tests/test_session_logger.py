"""
tests/test_session_logger.py

Pytest suite for app.session_logger.SessionLogger.

Strategy:
  * Every logger writes to pytest's tmp_path, never app/logs/sessions.
  * time.time is monkeypatched so session ids and durations are deterministic.
  * Metrics are checked against hand-computed values, then the written JSON
    is read back and compared with the returned report.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

import app.session_logger as sl  # noqa: E402
from app.session_logger import RepEvent, SessionLogger  # noqa: E402
from app.state import Confidence, GripType  # noqa: E402


class _Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = _Clock(1_700_000_000.0)
    monkeypatch.setattr(sl.time, "time", c)
    return c


def _rep(latency=100.0, reached=True, self_init=False) -> RepEvent:
    return RepEvent(timestamp=0.0, trigger_latency_ms=latency, ems_duration_ms=800,
                    grip_type=GripType.PINCH, claude_confidence=Confidence.HIGH,
                    target_object="cup", patient_completed_reach=reached, self_initiated=self_init)


def test_constructor_creates_the_sessions_dir(tmp_path):
    SessionLogger(tmp_path / "a" / "b")
    assert (tmp_path / "a" / "b").is_dir()


def test_session_id_comes_from_the_start_time(tmp_path, clock):
    assert SessionLogger(tmp_path).start_session() == "session_1700000000"


def test_end_without_start_returns_none(tmp_path):
    assert SessionLogger(tmp_path).end_session() is None


def test_session_with_no_reps_writes_nothing(tmp_path, clock):
    log = SessionLogger(tmp_path)
    log.start_session()
    assert log.end_session() is None
    assert list(tmp_path.iterdir()) == []


def test_report_metrics_hand_computed(tmp_path, clock, capsys):
    """3 reps: 1 self-initiated (33.3%), 2 reached (66.7%), latencies 100/200/400 (avg 233.3),
    90 s long (1.5 min)."""
    log = SessionLogger(tmp_path)
    log.start_session()
    log.log_rep(_rep(100, reached=True, self_init=True))
    log.log_rep(_rep(200, reached=True))
    log.log_rep(_rep(400, reached=False))
    clock.t += 90
    r = log.end_session()
    assert (r.total_reps, r.self_initiated_count) == (3, 1)
    assert r.self_initiated_pct == 33.3 and r.completion_rate == 66.7
    assert r.avg_trigger_latency_ms == 233.3 and r.duration_minutes == 1.5
    assert "SESSION COMPLETE" in capsys.readouterr().out


def test_written_json_matches_report_with_enum_values_as_strings(tmp_path, clock):
    log = SessionLogger(tmp_path)
    sid = log.start_session()
    log.log_rep(_rep())
    r = log.end_session()
    data = json.loads((tmp_path / f"{sid}.json").read_text())
    assert data["session_id"] == sid and data["total_reps"] == r.total_reps
    assert data["reps"][0]["grip_type"] == "pinch"
    assert data["reps"][0]["claude_confidence"] == "high"


def test_starting_a_new_session_clears_previous_reps(tmp_path, clock):
    log = SessionLogger(tmp_path)
    log.start_session()
    log.log_rep(_rep())
    log.log_rep(_rep())
    clock.t += 5
    log.start_session()
    log.log_rep(_rep())
    assert log.end_session().total_reps == 1


@pytest.mark.xfail(strict=True, reason="BUG: session ids have one-second resolution, so two sessions "
                   "started in the same second write the same JSON file and the first report is lost")
def test_two_sessions_in_the_same_second_keep_both_reports(tmp_path, clock):
    log = SessionLogger(tmp_path)
    for _ in range(2):
        log.start_session()
        log.log_rep(_rep())
        log.end_session()
    assert len(list(tmp_path.glob("*.json"))) == 2
