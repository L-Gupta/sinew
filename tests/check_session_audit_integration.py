"""Run against the real logger in a cloned repository, using synthetic events only."""
import contextlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory

from app.session_logger import RepEvent, SessionLogger
from app.state import Confidence, GripType
from tools.audit_sessions import audit_reports


def main():
    with TemporaryDirectory() as tmp:
        logger = SessionLogger(Path(tmp))
        logger.start_session()
        for i, flag in enumerate((True, False, True)):
            logger.log_rep(RepEvent(timestamp=100.0+i, trigger_latency_ms=10.0+i,
                                   ems_duration_ms=0, grip_type=GripType.NONE,
                                   claude_confidence=Confidence.LOW,
                                   target_object='synthetic', patient_completed_reach=flag,
                                   self_initiated=flag))
        with contextlib.redirect_stdout(io.StringIO()):
            written = logger.end_session()
        result = audit_reports(Path(tmp).glob('*.json'))
        assert written is not None and result['status'] == 'verified', result
        summary = result['summary']
        assert summary['recorded_reps'] == 3
        assert summary['recorded_self_initiated_pct'] == 66.7
        assert summary['mean_recorded_trigger_latency_ms'] == 11.0
    print('Real session logger compatibility: passed (synthetic data only)')


if __name__ == '__main__':
    main()
