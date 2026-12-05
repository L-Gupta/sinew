"""Offline contract regressions; only synthetic records, no device dependencies."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.audit_sessions import audit_reports, main, validate_report, ReportError


def report(identifier='private-session', flags=(True, False), latencies=(10.0, 20.0)):
    reps = [dict(timestamp=100 + i, trigger_latency_ms=latency,
                 ems_duration_ms=0, grip_type='none', claude_confidence='low',
                 target_object='private target text', patient_completed_reach=flag,
                 self_initiated=flag)
            for i, (flag, latency) in enumerate(zip(flags, latencies))]
    n = len(reps)
    return dict(session_id=identifier, date='private date', duration_minutes=1.0,
                total_reps=n, self_initiated_count=sum(flags),
                self_initiated_pct=round(sum(flags)/n*100, 1),
                completion_rate=round(sum(flags)/n*100, 1),
                avg_trigger_latency_ms=round(sum(latencies)/n, 1), reps=reps)


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def save(self, name, data):
        p = self.root / name
        p.write_text(json.dumps(data), encoding='utf-8')
        return p

    def test_valid_report(self):
        result = validate_report(report())
        self.assertEqual((result['total'], result['initiated'], result['latency_sum']), (2, 1, 30))

    def test_weighted_aggregate_not_average_of_session_rates(self):
        a = self.save('a.json', report('one', (True,), (100.0,)))
        b = self.save('b.json', report('two', (False,)*3, (20.0,)*3))
        result = audit_reports([a, b])['summary']
        self.assertEqual(result['recorded_self_initiated_pct'], 25.0)
        self.assertEqual(result['mean_recorded_trigger_latency_ms'], 40.0)
        self.assertEqual(result['recorded_reps'], 4)

    def test_summary_inconsistency_rejected(self):
        for key in ('total_reps', 'self_initiated_count', 'completion_rate',
                    'self_initiated_pct', 'avg_trigger_latency_ms'):
            data = report()
            data[key] += 1
            with self.subTest(key=key), self.assertRaises(ReportError):
                validate_report(data)

    def test_duplicate_session_suppresses_all_totals(self):
        a = self.save('a.json', report())
        b = self.save('b.json', report())
        result = audit_reports([a, b])
        self.assertEqual(result['status'], 'invalid')
        self.assertIsNone(result['summary'])
        self.assertIn('duplicate', result['errors'][0]['error'])

    def test_invalid_file_suppresses_good_file_totals(self):
        a = self.save('a.json', report())
        b = self.root / 'private name.json'
        b.write_text('{broken')
        result = audit_reports([a, b])
        self.assertIsNone(result['summary'])
        self.assertEqual(result['errors'][0]['input_index'], 2)

    def test_boolean_is_not_number_and_string_is_not_boolean(self):
        for field, value in [('timestamp', True), ('self_initiated', 'false'),
                             ('ems_duration_ms', 1.5), ('trigger_latency_ms', -1)]:
            data = report()
            data['reps'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ReportError):
                validate_report(data)

    def test_nonfinite_input_rejected(self):
        for value in (float('nan'), float('inf'), -float('inf'), 10**400):
            data = report()
            data['reps'][0]['trigger_latency_ms'] = value
            result = audit_reports([self.save('bad.json', data)])
            self.assertEqual(result['status'], 'invalid')

    def test_duplicate_json_key_rejected(self):
        path = self.root / 'dup.json'
        path.write_text('{"session_id":"a","session_id":"b"}')
        self.assertIn('duplicate JSON key', audit_reports([path])['errors'][0]['error'])

    def test_no_identifiers_or_free_text_in_output(self):
        path = self.save('private filename.json', report())
        buf = io.StringIO()
        before = path.read_bytes()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main([str(path)]), 0)
        self.assertEqual(path.read_bytes(), before)
        for secret in ('private-session', 'private date', 'private filename', 'private target text'):
            self.assertNotIn(secret, buf.getvalue())

    def test_cli_failure_status_and_sanitized_error(self):
        data = report()
        data['reps'][0]['grip_type'] = 'private invalid value'
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main([str(self.save('secret.json', data))]), 1)
        self.assertNotIn('private invalid value', buf.getvalue())
        self.assertNotIn('secret.json', buf.getvalue())

    def test_empty_reports_are_invalid(self):
        data = report()
        data['reps'] = []
        with self.assertRaises(ReportError):
            validate_report(data)
        self.assertEqual(audit_reports([])['status'], 'invalid')


if __name__ == '__main__':
    unittest.main()
