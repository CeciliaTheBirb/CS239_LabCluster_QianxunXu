"""Replay all retained final experimental QA evidence with no model transport."""
from pathlib import Path
import json
import sys

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / 'framework/src'))
from policyweave.analysis.timeline import Timeline, decode_trajectory
from policyweave.analysis.trajectory import TrajectorySession

def rows(value):
    return sorted(json.dumps(row, sort_keys=True) for row in value)

results = []
for path in sorted((root / 'experiments/presentation-v4/queries').glob('*.json')):
    if path.name == 'summary.json' or path.name.endswith('.attempts.json'):
        continue
    saved = json.loads(path.read_text())
    selected = saved['selection']
    try:
        relative = selected['path'].replace('results/', 'runs/', 1)
        timeline = Timeline(decode_trajectory((root / relative).read_text()))
        gate, identifier = timeline.gate(selected['eventId'])
        session = TrajectorySession(gate.export())
        replay = session.replay(identifier)
        assert replay['matches']
        expected = saved['result']
        assert expected['gateEventId'] == identifier
        assert expected['decision'] == dict(allowed=replay['recorded']['allowed'],
            reasons=replay['recorded']['reasons'], outcome=replay['outcome'], effectCalled=replay['effectCalled'])
        for query in [expected, *expected.get('supportingQueries', [])]:
            actual = session.query(identifier, query['query'])
            assert actual['columns'] == query['columns'] and rows(actual['rows']) == rows(query['rows'])
        if expected.get('effects') is not None:
            assert expected['effects']['changes'] == session.changes(identifier)
        results.append(dict(file=path.name, passed=True))
    except Exception as error:
        results.append(dict(file=path.name, passed=False, errorType=type(error).__name__, detail=str(error)))
    if len(results) % 25 == 0:
        print('Replayed', len(results), 'questions', flush=True)
report = dict(passed=len(results) == 112 and all(r['passed'] for r in results),
    questions=len(results), newModelCalls=0, rows=results,
    method='Replay gate decisions and execute all saved Datalog queries directly; no model-plan schema adaptation.',
    limitation='Native equality validates captured evidence and query rows, not semantic truth of natural-language answers or compatibility of historical model-plan schemas.')
(root / 'evidence/native-replay.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({k: v for k, v in report.items() if k != 'rows'}))
raise SystemExit(0 if report['passed'] else 1)
