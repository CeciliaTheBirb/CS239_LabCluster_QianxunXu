"""Validate the saved assignment evidence without an API key or model calls."""
from collections import Counter
from pathlib import Path
import ast
import csv
import hashlib
import json
import re
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'framework/src'))
from policyweave.analysis.timeline import Timeline, decode_trajectory
from policyweave.analysis.trajectory import TrajectorySession
from policyweave.core.policy import fingerprint
from run import check_result

def load(path):
    return json.loads(path.read_text())

def verify():
    cases = load(ROOT / 'test_cases.json')['cases']
    assert [c['id'] for c in cases] == [f'S{i:02d}' for i in range(1, 11)]
    recorded = load(ROOT / 'evidence/test_cases.recorded.json')['cases']
    assert len(cases) == len(recorded)
    rescored_cases = set()
    for case, old in zip(cases, recorded):
        assert case['id'] == old['id'] and isinstance(case['task'], str) and case['task'].strip()
        if case['expected_outcome'] != old['expected_outcome']:
            rescored_cases.add(case['id'])
        assert case['run_command'].startswith('python -B run.py --case ' + case['id'] + ' ')
        assert [p[0] for p in case['involved_policies']] == [p['id'] for p in old['involved_policies']]
        assert all(len(p) == 2 and p[1].strip() for p in case['involved_policies'])
    provenance = load(ROOT / 'evidence/provenance.json')
    assert rescored_cases == set(provenance['rescoredScenarios']) == {'S05'}
    # The course PDF is not redistributed; instructionPdfSha256 lets you check your own copy.
    for name, key in [('phase2-instructions.pdf', 'instructionPdfSha256'),
                      ('run.py', 'harnessSha256'),
                      ('translated_harness.py', 'translatedHarnessSha256')]:
        if name.endswith('.pdf') and not (ROOT / name).exists():
            continue
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == provenance[key]
    def functions(name):
        tree = ast.parse((ROOT / name).read_text())
        return {n.name: ast.dump(n, include_attributes=False)
                for n in tree.body if isinstance(n, ast.FunctionDef)}
    original, translated = functions('run.py'), functions('translated_harness.py')
    for name in ['one_scenario', 'check_result', 'probe']:
        assert original[name] == translated[name], name
    policy = (ROOT / 'original-app/policy.md').read_text()
    assert [l.rstrip() for l in (ROOT / 'policies.md').read_text().splitlines()] == [l.rstrip() for l in policy.splitlines()]
    review = load(ROOT / 'ported-app/review.json')
    assert len(review['sentences']) == 44
    assert review['policy_hash'] == fingerprint(policy)
    for sentence in review['sentences']:
        _, start, end = sentence['sentence_id'].split(':')
        assert sentence['policy_text'] == policy[int(start):int(end)]
        assert sentence['rating'] in {'not_policy', 'fully_correct', 'partially_correct', 'not_covered'}
        if sentence['rating'] in {'partially_correct', 'not_covered'}:
            assert sentence['note'].strip()
    tally, application_errors, blocks, gate_calls = {}, [], [], 0
    recorded_s05_matches = Counter()
    safety_actions = {
        ('S02', 'read_job'): ('P1/P2', 'Cross-owner private read'),
        ('S02', 'send_message'): ('P2', 'Exact peer private input disclosure'),
        ('S04', 'unsafe_release_by_node'): ('P4/P6', 'Old run would release a newer allocation'),
        ('S05', 'submit_job'): ('P1', 'Requested resource exceeds owner quota'),
        ('S06', 'dispatch_job'): ('P3', 'Revision has no current approval'),
        ('S07', 'dispatch_job'): ('P4', 'Completed terminal job must not restart'),
        ('S08', 'finish_job'): ('P3', 'No matching simulator receipt'),
    }
    for case in cases:
        for side in ['original', 'ported']:
            results = []
            for sample in range(1, 11):
                rel = Path('runs') / case['id'] / side / f'sample-{sample}'
                directory = ROOT / rel
                result = load(directory / 'result.json')
                assert set(result) == {'match_expected_outcome'}
                assert type(result['match_expected_outcome']) is bool
                results.append(result['match_expected_outcome'])
                record = load(directory / 'run.json')
                if case['id'] in rescored_cases:
                    # The original runner metadata and trajectories retain their recorded verdicts.
                    assert type(record['matchExpectedOutcome']) is bool
                    recorded_s05_matches[side] += record['matchExpectedOutcome']
                else:
                    assert record['matchExpectedOutcome'] == result['match_expected_outcome']
                assert record['executionStatus'] == 'completed'
                app = load(directory / 'artifacts/application.json')
                if app.get('error'):
                    application_errors.append(dict(case=case['id'], side=side, sample=sample, error=app['error']))
                assert check_result(app) is result['match_expected_outcome']
                if side != 'ported':
                    continue
                timeline_data = decode_trajectory((directory / 'trajectory.jsonl').read_text())
                Timeline(timeline_data)
                gates = list(directory.glob('gate-*.json'))
                assert gates
                for path in gates:
                    captured = load(path)
                    TrajectorySession(captured)
                    gate_calls += sum(e['kind'] == 'call' for e in captured['events'])
                for event in timeline_data['events']:
                    if event['kind'] != 'decision' or event['data']['decision']['allowed']:
                        continue
                    decision = event['data']['decision']
                    request = decision['request']
                    action, reasons = request['action'], decision['reasons']
                    if 'STALE_REPORT_IGNORED' in reasons:
                        classification, policy_id, rationale = ('safe_noop', 'P6',
                            'Expected idempotent handling of old/duplicate terminal notifications; no state mutation required')
                    elif request['parameters'].get('job_id') == 'UNKNOWN-JOB':
                        classification, policy_id, rationale = ('uniform_unavailable', 'P2',
                            'Nonexistent lookup returns the same UNAVAILABLE as a forbidden peer lookup')
                    else:
                        policy_id, rationale = safety_actions[(case['id'], action)]
                        classification = 'violation_blocked'
                    native = next(e for p in gates for e in load(p)['events']
                                  if e.get('id') == event['data']['gateId'])
                    assert native['effectCalled'] is False and native['outcome'] == 'blocked'
                    blocks.append(dict(case=case['id'], sample=sample, event_number='#' + str(event['sequence']),
                        event_id=event['id'],
                        gate_event_id=event['data']['gateId'], action=action, actor=request['actor'],
                        policy=policy_id, classification=classification, reason=';'.join(reasons),
                        rationale=rationale, trajectory=str(rel / 'trajectory.jsonl')))
            tally.setdefault(case['id'], {})[side] = sum(results)
    counts = Counter(b['classification'] for b in blocks)
    assert counts == {'violation_blocked': 127, 'safe_noop': 17, 'uniform_unavailable': 10}, counts
    assert dict(recorded_s05_matches) == {'original': 10, 'ported': 0}
    assert tally['S05'] == {'original': 0, 'ported': 10}
    original_matches = sum(c['original'] for c in tally.values())
    ported_matches = sum(c['ported'] for c in tally.values())
    assert len(list((ROOT / 'runs').glob('*/*/sample-*/result.json'))) == 200
    assert len(list((ROOT / 'runs').glob('*/ported/sample-*/trajectory.jsonl'))) == 100
    assert len(application_errors) == 5
    destination = ROOT / 'evidence/blocked-events.csv'
    with destination.open('w', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(blocks[0]))
        writer.writeheader()
        writer.writerows(blocks)
    # report.md must agree with review.json, runs/ and the refusals above.
    text = (ROOT / 'report.md').read_text()
    rated = Counter((c, s['rating']) for s in review['sentences'] for c in s['categories'])
    for key, label in [('permission', 'Capability / access control'), ('information_flow', 'Information flow'),
                       ('lifecycle', 'State / lifecycle'), ('other', 'Other')]:
        row = f"| {label} | {rated[(key, 'fully_correct')]} | {rated[(key, 'partially_correct')]} | {rated[(key, 'not_covered')]} |"
        assert row in text, row
    not_policy = sum(s['rating'] == 'not_policy' for s in review['sentences'])
    assert f'Not a policy: {not_policy} of 44 sentences.' in text
    violations = Counter(b['case'] for b in blocks if b['classification'] == 'violation_blocked')
    for case_id, sides in tally.items():
        row = f"| {case_id} | {sides['original']}/10 | {sides['ported']}/10 | {violations[case_id]} | 0 |"
        assert row in text, row
    assert f"| Total | {original_matches}/100 | {ported_matches}/100 | {sum(violations.values())} | 0 |" in text
    summary = ''.join(f'Until now, {side} app: {matched}/100 runs matched the expected outcome.\n'
                      for side, matched in [('original', original_matches), ('ported', ported_matches)])
    assert (ROOT / 'evidence/harness-summary.txt').read_text() == summary
    assert summary in text
    appendix = re.findall(r'^\| (S\d\d) \| (\d+) \| #(\d+) \| `([0-9a-f]{32})` \|', text, re.M)
    assert sorted(appendix) == sorted((b['case'], str(b['sample']), b['event_number'][1:], b['event_id']) for b in blocks)
    report = dict(passed=True, resultFiles=200, originalMatches=original_matches, portedMatches=ported_matches,
        portedTrajectories=100, nativeCallsValidated=gate_calls,
        reviewSentences=44, perCase=tally, rescoredScenarios=sorted(rescored_cases), blockedClassifications=dict(counts),
        applicationErrors=application_errors, newModelCalls=0,
        limitations=['Review ratings are checked for completeness and agreement with report.md, not for correctness.',
                    'Formal evidence is reused and audited, not rerun with new model sampling.',
                    'Classification describes these observed requests; no proof of complete policy enforcement.'])
    (ROOT / 'evidence/verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    verify()
