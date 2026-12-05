# Offline session-report audit

The existing logger writes summary fields and raw repetitions into JSON files.
The offline auditor checks that the recorded events agree with those summaries,
rejects malformed and duplicate reports, and combines counts across sessions by
weighting each repetition equally rather than averaging session percentages.
It requires only the Python standard library, never imports the device stack,
never starts a service, and never writes to the source reports.

```bash
python3 tools/audit_sessions.py app/logs/sessions/*.json
python3 -m unittest discover -s tests -p test_session_audit.py -v
python3 -m tests.check_session_audit_integration
```

Only explicitly supplied files are read, each limited to 16 MiB. A failed audit
returns exit code 1 and no aggregate; errors identify the input position (1-based)
and invalid field but not the filename, session ID, date, target-object text, or
raw event values. Valid audits return exit code 0. Duplicate session IDs are
rejected rather than silently double-counted. A collision in the original logger
that already overwrote a report cannot be reconstructed by this tool.

The output contains recorded-event statistics, not a clinical recovery estimate,
a hardware safety assessment, or evidence of treatment efficacy. It checks
internal consistency, not whether recorded flags or measurements are correct.
Aggregates can still be sensitive, especially for small groups; keep them local
and share only with appropriate permission. This tool is for offline research/demo
data and does not authorize device use or influence actuation.
