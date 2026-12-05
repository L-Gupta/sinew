"""Read-only audit of Sinew's recorded session reports; no hardware imports."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

MAX_REPORT_BYTES = 16 * 1024 * 1024
GRIPS = frozenset(('cylindrical', 'pinch', 'lateral', 'none'))
CONFIDENCES = frozenset(('high', 'medium', 'low'))


class ReportError(ValueError):
    """A sanitized validation error; never include raw session values."""


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReportError('duplicate JSON key')
        result[key] = value
    return result


def _reject_constant(_value):
    raise ReportError('non-finite JSON constant')


def load_report(path: Path) -> dict:
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            raise ReportError('report exceeds size limit')
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_keys,
                          parse_constant=_reject_constant)
    except ReportError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise ReportError('report is unreadable or malformed') from None


def _number(value, name, *, integer=False):
    if type(value) not in (int, float) or (integer and type(value) is not int):
        raise ReportError(f'{name} must be a finite nonnegative number')
    try:
        valid = math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ReportError(f'{name} must be a finite nonnegative number')
    return value


def _text(value, name, *, nonempty=False):
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise ReportError(f'{name} must be text')
    return value


def _flag(value, name):
    if type(value) is not bool:
        raise ReportError(f'{name} must be a boolean')
    return int(value)


def validate_report(report: dict) -> dict:
    """Recompute summary fields from recorded events, not cached totals."""
    if not isinstance(report, dict):
        raise ReportError('report must be a JSON object')
    session_id = _text(report.get('session_id'), 'session_id', nonempty=True)
    _text(report.get('date'), 'date', nonempty=True)
    _number(report.get('duration_minutes'), 'duration_minutes')
    reps = report.get('reps')
    if not isinstance(reps, list) or not reps:
        raise ReportError('reps must be a nonempty array')
    total, initiated, completed = len(reps), 0, 0
    latencies = []
    for i, rep in enumerate(reps, 1):
        prefix = f'rep {i}'
        if not isinstance(rep, dict):
            raise ReportError(f'{prefix} must be an object')
        _number(rep.get('timestamp'), f'{prefix} timestamp')
        latencies.append(_number(rep.get('trigger_latency_ms'), f'{prefix} trigger_latency_ms'))
        _number(rep.get('ems_duration_ms'), f'{prefix} ems_duration_ms', integer=True)
        if not isinstance(rep.get('grip_type'), str) or rep['grip_type'] not in GRIPS:
            raise ReportError(f'{prefix} grip_type is invalid')
        if not isinstance(rep.get('claude_confidence'), str) or rep['claude_confidence'] not in CONFIDENCES:
            raise ReportError(f'{prefix} claude_confidence is invalid')
        _text(rep.get('target_object'), f'{prefix} target_object')
        initiated += _flag(rep.get('self_initiated'), f'{prefix} self_initiated')
        completed += _flag(rep.get('patient_completed_reach'), f'{prefix} patient_completed_reach')
    latency_sum = _number(sum(latencies), 'latency sum')
    expected = {
        'total_reps': total,
        'self_initiated_count': initiated,
        'self_initiated_pct': round(initiated / total * 100, 1),
        'completion_rate': round(completed / total * 100, 1),
        'avg_trigger_latency_ms': round(latency_sum / total, 1),
    }
    for name, value in expected.items():
        actual = _number(report.get(name), name, integer=name in ('total_reps', 'self_initiated_count'))
        if actual != value:
            raise ReportError(f'{name} disagrees with recorded reps')
    # The ID is used for deduplication internally, never returned by the CLI.
    return {'session_id': session_id, 'total': total, 'initiated': initiated,
            'completed': completed, 'latency_sum': latency_sum}


def audit_reports(paths) -> dict:
    """Fail closed: any invalid or duplicated input suppresses the aggregate."""
    seen = set()
    errors = []
    totals = dict(total=0, initiated=0, completed=0, latency_sum=0.0)
    for i, path in enumerate(paths, 1):
        try:
            verified = validate_report(load_report(Path(path)))
            if verified['session_id'] in seen:
                raise ReportError('duplicate session identifier')
            seen.add(verified['session_id'])
            for key in totals:
                totals[key] += verified[key]
        except ReportError as exc:
            errors.append({'input_index': i, 'error': str(exc)})
    if not seen and not errors:
        errors.append({'error': 'no reports supplied'})
    if not math.isfinite(totals['latency_sum']):
        errors.append({'error': 'aggregate latency sum is non-finite'})
    if errors:
        return {'status': 'invalid', 'errors': errors, 'summary': None}
    count = totals['total']
    return {'status': 'verified', 'errors': [], 'summary': {
        'report_count': len(seen), 'recorded_reps': count,
        'recorded_self_initiated_count': totals['initiated'],
        'recorded_self_initiated_pct': round(totals['initiated'] / count * 100, 1),
        'recorded_completed_count': totals['completed'],
        'recorded_completion_pct': round(totals['completed'] / count * 100, 1),
        'mean_recorded_trigger_latency_ms': round(totals['latency_sum'] / count, 1),
        'interpretation': 'Recorded-event aggregates only; not clinical recovery or safety evidence.',
    }}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reports', nargs='+', type=Path, help='session JSON files to audit')
    args = parser.parse_args(argv)
    result = audit_reports(args.reports)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result['status'] == 'verified' else 1


if __name__ == '__main__':
    raise SystemExit(main())
