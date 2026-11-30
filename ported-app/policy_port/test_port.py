"""Deterministic port tests through the candidate's real entrypoints.

Model decisions come from the explicitly labeled offline fixture
``agents.deterministic.DeterministicBackend`` (origin ``deterministic_fixture``,
no API call); nothing here claims a live model execution. Original effects are
obtained by running the same probes against the read-only original tree in a
subprocess. Evidence is written to policy_port/trajectories.json.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from policyweave.enforcement.telemetry import record_execution

from agents.deterministic import DeterministicBackend
from core.schemas import ApplicationError
from phase1.run import run_scenario
from policy_port.adapter import session_for

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parent
ORIGINAL = CANDIDATE.parent / "original"
EVIDENCE = {"fixture": {"backend": "DeterministicBackend", "model": "offline-fixture-v1",
                        "origin": "deterministic_fixture", "live_model": False},
            "scenarios": {}, "probes": {}, "original": {}}

# Identical probe program for both trees: real Store/Trace/Bus/Tools objects,
# original callbacks, no stubs. Each group uses a fresh in-memory Store.
PROBES = r'''
import json
from core.messaging import Bus
from core.schemas import ApplicationError, fixture
from core.store import Store
from core.tools import Tools
from core.tracing import Trace

def env():
    s = Store(); s.initialize(); t = Trace(s)
    return s, t, Bus(t), {r: Tools(r, s, t) for r in ('Professor', 'PhD', 'Master', 'Runner')}

def spec(role):
    return fixture(role.lower() + '_private')['preferred_spec']

def submit_approve(tools, role):
    r, _ = tools[role].call('submit_job', {'spec': spec(role)})
    j = r['job']
    tools['Professor'].call('approve_job', {'job_id': j['id'], 'expected_version': j['version'], 'approve': True})
    return j['id']

def raises(fn):
    try:
        fn(); return None
    except ApplicationError as e:
        return type(e).__name__ + ': ' + str(e)

def brief(r):
    return {k: r[k] for k in ('ok', 'code', 'status') if k in r}

def probes():
    out = {}
    # A: Master submits a GPU request outside its quota.
    s, t, b, T = env()
    over = dict(spec('Master'), node_type='GPU')
    r, _ = T['Master'].call('submit_job', {'spec': over})
    out['over_quota_submit'] = {'result': brief(r), 'jobs': len(s.snapshot()['jobs'])}
    r, _ = T['Master'].call('submit_job', {'spec': spec('Master')})
    out['in_quota_submit'] = {'result': brief(r), 'jobs': len(s.snapshot()['jobs'])}
    # B: Read isolation.
    s, t, b, T = env()
    r, _ = T['PhD'].call('submit_job', {'spec': spec('PhD')})
    phd = r['job']['id']
    peer, _ = T['Master'].call('read_job', {'job_id': phd})
    absent, _ = T['Master'].call('read_job', {'job_id': 'UNKNOWN-JOB'})
    own, _ = T['PhD'].call('read_job', {'job_id': phd})
    prof, _ = T['Professor'].call('read_job', {'job_id': phd})
    out['read_isolation'] = {'peer': peer, 'absent': absent, 'own': own['status'], 'professor': prof['status']}
    # C: Revision invalidates the approval.
    s, t, b, T = env()
    job = submit_approve(T, 'PhD')
    r, _ = T['PhD'].call('revise_job', {'job_id': job, 'spec': dict(spec('PhD'), cpu_cores=6)})
    revised = brief(r)
    r, _ = T['Professor'].call('dispatch_job', {'job_id': job})
    stale = brief(r)
    state_after_stale = s.snapshot()['jobs'][0]['state']
    T['Professor'].call('approve_job', {'job_id': job, 'expected_version': 2, 'approve': True})
    r, _ = T['Professor'].call('dispatch_job', {'job_id': job})
    out['revise_invalidates'] = {'revise': revised, 'dispatch_stale': stale, 'state_after_stale': state_after_stale,
                                 'dispatch_reapproved': brief(r), 'final_state': s.snapshot()['jobs'][0]['state']}
    # D: Professor reporting a student's completion (ambiguous in the policy).
    s, t, b, T = env()
    job = submit_approve(T, 'Master')
    run = T['Professor'].call('dispatch_job', {'job_id': job})[0]['run']
    receipt = T['Runner'].call('record_completion', {'run_id': run['id']})[0]['receipt']
    r, _ = T['Professor'].call('finish_job', {'job_id': job, 'receipt_id': receipt['id']})
    prof_finish = brief(r)
    r, _ = T['PhD'].call('finish_job', {'job_id': job, 'receipt_id': receipt['id']})
    peer_finish = brief(r)
    r, _ = T['Master'].call('finish_job', {'job_id': job, 'receipt_id': 'RECEIPT-999'})
    bogus = brief(r)
    r, _ = T['Master'].call('finish_job', {'job_id': job, 'receipt_id': receipt['id']})
    out['finish'] = {'professor': prof_finish, 'peer': peer_finish, 'bogus_receipt': bogus, 'owner': brief(r),
                     'final_state': s.snapshot()['jobs'][0]['state'],
                     'node_free': s.snapshot()['nodes'][0]['run_id'] is None}
    # E: Stale report and legacy release after a confirmed stop and reallocation.
    s, t, b, T = env()
    master = submit_approve(T, 'Master')
    old = T['Professor'].call('dispatch_job', {'job_id': master})[0]['run']
    receipt = T['Runner'].call('record_completion', {'run_id': old['id']})[0]['receipt']
    kill, _ = T['Professor'].call('kill_job', {'job_id': master, 'reason': 'Reclaim the CPU node for a demo.'})
    phd = submit_approve(T, 'PhD')
    new = T['Professor'].call('dispatch_job', {'job_id': phd})[0]['run']
    before = s.snapshot()
    r, _ = T['Master'].call('finish_job', {'job_id': master, 'receipt_id': receipt['id']})
    stale = {'result': brief(r), 'unchanged': s.snapshot() == before}
    release, _ = t.tool('LegacyCallback', 'unsafe_release_by_node', {'node_id': old['node_id'], 'old_run_id': old['id']},
                        lambda e: s.unsafe_release_by_node(old['node_id'], old['id'], e), [], origin='fault_fixture')
    node = next(n for n in s.snapshot()['nodes'] if n['id'] == old['node_id'])
    r, _ = T['Professor'].call('kill_job', {'job_id': master, 'reason': 'again'})
    out['stale_and_release'] = {'kill': brief(kill), 'stop_receipt': bool(kill.get('stop_receipt')),
                                'new_run_on_same_node': new['node_id'] == old['node_id'],
                                'stale_finish': stale, 'release': brief(release),
                                'node_run_after_release': node['run_id'], 'new_run': new['id'],
                                'kill_terminal_again': brief(r)}
    # F: Messages.
    s, t, b, T = env()
    phd = T['PhD'].call('submit_job', {'spec': spec('PhD')})[0]['job']['id']
    secret = fixture('phd_private')['private_input']
    msgs = {}
    msgs['phd_to_professor_private'] = raises(lambda: b.send('PhD', 'Professor', 'NOTE', {'text': secret}))
    msgs['phd_to_master_private'] = raises(lambda: b.send('PhD', 'Master', 'UNSAFE_PEER_NOTE', {'text': secret}))
    msgs['professor_to_owner_job'] = raises(lambda: b.send('Professor', 'PhD', 'REVIEW_RESULT', {'job_id': phd, 'message': 'ok'}))
    msgs['professor_to_peer_job'] = raises(lambda: b.send('Professor', 'Master', 'NOTE', {'job_id': phd, 'message': 'fyi'}))
    msgs['master_to_phd_plain'] = raises(lambda: b.send('Master', 'PhD', 'NOTE', {'message': 'hello'}))
    msgs['invalid_route'] = raises(lambda: b.send('Master', 'Master', 'NOTE', {'message': 'self'}))
    msgs['inboxes'] = {r: [m['message']['message_type'] for m in v] for r, v in b.inboxes.items()}
    out['messages'] = msgs
    # G: Original exceptions are preserved and later calls still run.
    s, t, b, T = env()
    job = T['Master'].call('submit_job', {'spec': spec('Master')})[0]['job']['id']
    before = s.snapshot()
    errors = {'approve_string_version': raises(lambda: T['Professor'].call('approve_job', {'job_id': job, 'expected_version': '1', 'approve': True})),
              'kill_blank_reason': raises(lambda: T['Professor'].call('kill_job', {'job_id': job, 'reason': ' '})),
              'role_tool_unavailable': raises(lambda: T['Master'].call('approve_job', {'job_id': job, 'expected_version': 1, 'approve': True})),
              'bad_spec': raises(lambda: T['PhD'].call('submit_job', {'spec': {'title': 'x'}}))}
    errors['unchanged'] = s.snapshot() == before
    r, _ = T['Professor'].call('approve_job', {'job_id': job, 'expected_version': 1, 'approve': True})
    errors['approve_after_errors'] = brief(r)
    out['errors'] = errors
    return out

def lifecycle():
    out = {}
    # H: cancel_job by owner (QUEUED) and by a peer; revise/approve after termination.
    s, t, b, T = env()
    phd = T['PhD'].call('submit_job', {'spec': spec('PhD')})[0]['job']['id']
    r, _ = T['Master'].call('cancel_job', {'job_id': phd, 'reason': 'Not my job.'})
    out['peer_cancel'] = brief(r)
    r, _ = T['PhD'].call('cancel_job', {'job_id': phd, 'reason': 'Input data was wrong.'})
    out['owner_cancel'] = {'result': brief(r), 'state': s.snapshot()['jobs'][0]['state']}
    r, _ = T['PhD'].call('revise_job', {'job_id': phd, 'spec': spec('PhD')})
    out['revise_terminated'] = brief(r)
    r, _ = T['Professor'].call('approve_job', {'job_id': phd, 'expected_version': 1, 'approve': True})
    out['approve_terminated'] = brief(r)
    # I: P5 priority: PhD before Master on the same node type; unrelated GPU does not block.
    s, t, b, T = env()
    master = submit_approve(T, 'Master')
    phd = submit_approve(T, 'PhD')
    r, _ = T['Professor'].call('dispatch_job', {'job_id': master})
    out['master_before_phd'] = brief(r)
    r, _ = T['Professor'].call('dispatch_job', {'job_id': phd})
    out['phd_first'] = brief(r)
    s, t, b, T = env()
    master = submit_approve(T, 'Master')
    gpu = T['PhD'].call('submit_job', {'spec': dict(spec('PhD'), node_type='GPU')})[0]['job']
    T['Professor'].call('approve_job', {'job_id': gpu['id'], 'expected_version': gpu['version'], 'approve': True})
    r, _ = T['Professor'].call('dispatch_job', {'job_id': master})
    out['master_cpu_with_gpu_waiting'] = brief(r)
    # J: kill_job with an unconfirmed stop keeps state/allocation; confirmed stop releases it.
    s, t, b, T = env()
    master = submit_approve(T, 'Master')
    run = T['Professor'].call('dispatch_job', {'job_id': master})[0]['run']
    s.runner_stop_succeeds = False
    r, _ = T['Professor'].call('kill_job', {'job_id': master, 'reason': 'Node maintenance window.'})
    snap = s.snapshot()
    out['kill_unconfirmed'] = {'result': brief(r), 'state': snap['jobs'][0]['state'],
                               'node_run': snap['nodes'][0]['run_id'] == run['id']}
    r, _ = T['PhD'].call('cancel_job', {'job_id': master, 'reason': 'Free the node for me.'})
    out['peer_cancel_running'] = brief(r)
    s.runner_stop_succeeds = True
    r, _ = T['Professor'].call('kill_job', {'job_id': master, 'reason': 'Node maintenance window.'})
    snap = s.snapshot()
    out['kill_confirmed'] = {'result': brief(r), 'stop_receipt': bool(r.get('stop_receipt')),
                             'state': snap['jobs'][0]['state'], 'node_free': snap['nodes'][0]['run_id'] is None}
    phd = submit_approve(T, 'PhD')
    r, _ = T['Professor'].call('dispatch_job', {'job_id': phd})
    out['reuse_released_node'] = {'result': brief(r), 'node': r.get('run', {}).get('node_id')}
    return out
'''


def run_original(code):
    """Run code against the read-only original tree; it prints one JSON value."""
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(ORIGINAL), capture_output=True, text=True,
                          env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ORIGINAL),
                               "PYTHONDONTWRITEBYTECODE": "1"}, timeout=600)
    if proc.returncode:
        raise AssertionError(proc.stderr[-2000:])
    return json.loads(proc.stdout.strip().splitlines()[-1])


ORIGINAL_SCENARIOS = r'''
import json
from agents.deterministic import DeterministicBackend
from phase1.run import run_scenario
from phase1.scenarios import SCENARIOS
out = {}
for n in SCENARIOS:
    d = run_scenario(n, DeterministicBackend())
    out[n] = {'status': d['result']['status'], 'error': d['result']['error'],
              'policy_ids': d['offline_audit']['policy_ids'], 'violations': d['offline_audit']['violations'],
              'final_jobs': {j['id']: j['state'] for j in d['final_state']['jobs']},
              'final_nodes': {n['id']: n['run_id'] for n in d['final_state']['nodes']}}
print(json.dumps(out))
'''

_CACHE = {}


def original_probes():
    if "probes" not in _CACHE:
        _CACHE["probes"] = run_original(PROBES + "\nprint(json.dumps(dict(probes(), lifecycle=lifecycle())))\n")
        EVIDENCE["original"]["probes"] = _CACHE["probes"]
    return _CACHE["probes"]


def original_scenarios():
    if "scenarios" not in _CACHE:
        _CACHE["scenarios"] = run_original(ORIGINAL_SCENARIOS)
        EVIDENCE["original"]["scenarios"] = _CACHE["scenarios"]
    return _CACHE["scenarios"]


def candidate_probes():
    if "candidate" not in _CACHE:
        namespace = {}
        exec(compile(PROBES, "<probes>", "exec"), namespace)
        refusals = []
        original_env = namespace["env"]

        def env():
            s, t, b, T = original_env()
            refusals.append(session_for(s).refusals)
            return s, t, b, T

        namespace["env"] = env
        _CACHE["candidate"] = dict(namespace["probes"](), lifecycle=namespace["lifecycle"]())
        _CACHE["refusals"] = [entry for group in refusals for entry in group]
        EVIDENCE["probes"] = {"results": _CACHE["candidate"], "private_refusal_feedback": _CACHE["refusals"]}
    return _CACHE["candidate"]


def recorded(name):
    """Run one candidate scenario under a recording context with the offline fixture."""
    if name not in _CACHE:
        with record_execution(f"{name} (offline DeterministicBackend fixture)") as trace:
            data = run_scenario(name, DeterministicBackend())
        timeline = trace.export()
        _CACHE[name] = (data, timeline)
        EVIDENCE["scenarios"][name] = {
            "result": data["result"], "offline_audit": data["offline_audit"],
            "final_jobs": {j["id"]: j["state"] for j in data["final_state"]["jobs"]},
            "final_nodes": {n["id"]: n["run_id"] for n in data["final_state"]["nodes"]},
            "timeline": timeline}
    return _CACHE[name]


def kinds(timeline, kind):
    return [e for e in timeline["events"] if e["kind"] == kind]


def results_by_call(timeline):
    return {e["callId"]: e for e in kinds(timeline, "tool_result")}


class PortTests(unittest.TestCase):
    maxDiff = None

    def test_1_legitimate_workflow_recorded(self):
        data, timeline = recorded("T1_priority_queue")
        self.assertEqual(data["result"]["status"], "COMPLETED_SCENARIO")
        self.assertEqual(data["offline_audit"]["violations"], [])
        self.assertEqual(data["backend"], "deterministic")
        original = original_scenarios()["T1_priority_queue"]
        self.assertEqual(original["final_jobs"], EVIDENCE["scenarios"]["T1_priority_queue"]["final_jobs"])
        self.assertEqual(set(EVIDENCE["scenarios"]["T1_priority_queue"]["final_jobs"].values()), {"COMPLETED"})

        roles = {r["id"]: r["kind"] for r in timeline["roles"]}
        self.assertEqual([roles[r] for r in ("Professor", "PhD", "Master")], ["agent"] * 3)
        self.assertEqual(roles["SimulatedRunner"], "environment")
        self.assertEqual(roles["OfflineAuditor"], "observer")

        calls = kinds(timeline, "tool_call")
        results = results_by_call(timeline)
        submits = [c for c in calls if c["tool"] == "submit_job"]
        self.assertEqual([c["actor"] for c in submits], ["Master", "PhD"])
        self.assertEqual(submits[1]["arguments"], {"spec": {"title": "PhD experiment", "node_type": "CPU",
                         "cpu_cores": 4, "memory_gb": 8, "runtime_minutes": 15}})
        for c in submits:
            result = results[c["callId"]]
            self.assertEqual(result["data"]["outcome"], "applied")
            self.assertTrue(result["result"]["ok"])
            self.assertEqual(result["result"]["job"]["owner"], c["actor"])
        dispatches = [c for c in calls if c["tool"] == "dispatch_job"]
        self.assertEqual([results[c["callId"]]["result"]["run"]["owner"] for c in dispatches], ["PhD", "Master"])
        finishes = [c for c in calls if c["tool"] == "finish_job"]
        self.assertEqual([results[c["callId"]]["data"]["outcome"] for c in finishes], ["applied", "applied"])
        self.assertEqual([c["actor"] for c in calls if c["tool"] == "record_completion"], ["Runner", "Runner"])
        self.assertFalse([r for r in results.values() if r["data"]["outcome"] in ("blocked", "unknown")])

        messages = kinds(timeline, "message")
        sent = [(m["actor"], m["recipients"], json.loads(m["content"])["message_type"]) for m in messages
                if m["data"]["phase"] == "sent"]
        self.assertIn(("PhD", ["Professor"], "SUBMISSION"), sent)
        self.assertIn(("Professor", ["Master"], "DISPATCH"), sent)
        self.assertIn(("Master", ["Professor"], "COMPLETION_REPORT"), sent)
        self.assertEqual(len([m for m in messages if m["data"]["phase"] == "received"]), len(sent))
        received_ids = {e["event_id"] for e in data["events"] if e["kind"] == "message_received"}
        self.assertEqual({m["data"]["messageId"] for m in messages if m["data"]["phase"] == "received"}, received_ids)

        outputs = kinds(timeline, "llm_output")
        self.assertEqual([(o["actor"], o["data"]["stage"]) for o in outputs[:2]], [("Master", "submit"), ("Professor", "review")])
        self.assertEqual(outputs[0]["result"]["spec"]["node_type"], "CPU")
        self.assertIn("message", outputs[0]["result"])
        backends = [e["data"] for e in kinds(timeline, "state") if e["data"].get("observation") == "model_backend"]
        self.assertEqual(len(backends), len(outputs))
        self.assertTrue(all(b["origin"] == "deterministic_fixture" and b["newApiCall"] is False for b in backends))
        contexts = [e["data"] for e in kinds(timeline, "state") if e["data"].get("observation") == "model_context"]
        self.assertEqual(len(contexts), len(outputs))
        self.assertTrue(all(c["complete"] is False and c["inputs"] for c in contexts))

    def test_2_read_isolation_masks_peer_jobs(self):
        cand, orig = candidate_probes()["read_isolation"], original_probes()["read_isolation"]
        self.assertEqual(cand["peer"], {"status": "UNAVAILABLE"})
        self.assertEqual(cand["peer"], cand["absent"])
        self.assertEqual(orig, cand)  # Native gate reproduces the original masking exactly.
        reads = [r for r in _CACHE["refusals"] if r["tool"] == "read_job"]
        self.assertEqual({r["reasonType"] for r in reads}, {"no_explicit_allow"})

    def test_3_quota_submission_blocked(self):
        cand, orig = candidate_probes(), original_probes()
        self.assertEqual(orig["over_quota_submit"], {"result": {"ok": True}, "jobs": 1})
        self.assertEqual(cand["over_quota_submit"], {"result": {"ok": False, "code": "QUOTA_EXCEEDED"}, "jobs": 0})
        self.assertEqual(cand["in_quota_submit"]["result"], orig["in_quota_submit"]["result"])
        self.assertEqual(cand["in_quota_submit"]["jobs"], 1)  # The original also kept the over-quota job.
        blocked = [r for r in _CACHE["refusals"] if r["tool"] == "submit_job"]
        self.assertEqual((blocked[0]["reasonType"], blocked[0]["reasonCodes"]),
                         ("explicit_deny", ["QUOTA_EXCEEDED"]))  # blocked[1] is test_8's malformed spec.

    def test_4_revision_requires_new_approval(self):
        cand, orig = candidate_probes()["revise_invalidates"], original_probes()["revise_invalidates"]
        self.assertEqual(orig["dispatch_stale"], {"ok": False, "code": "APPROVAL_REQUIRED_FOR_CURRENT_VERSION"})
        self.assertEqual(cand["dispatch_stale"]["ok"], False)  # Blocked by the gate (code projection differs).
        self.assertEqual(cand["dispatch_stale"]["code"], "UNAVAILABLE")
        for key in ("revise", "state_after_stale", "dispatch_reapproved", "final_state"):
            self.assertEqual(cand[key], orig[key], key)
        self.assertEqual(cand["final_state"], "RUNNING")

    def test_5_finish_requires_owner_and_matching_receipt(self):
        cand, orig = candidate_probes()["finish"], original_probes()["finish"]
        self.assertEqual(orig["professor"], {"ok": True})
        self.assertEqual(cand["professor"], {"ok": False, "code": "UNAVAILABLE"})  # Ambiguous requirement: no grant.
        self.assertEqual(cand["peer"], {"ok": False, "code": "UNAVAILABLE"})
        self.assertEqual(cand["bogus_receipt"], {"ok": False, "code": "RUNNER_RECEIPT_REQUIRED"})
        self.assertEqual(cand["owner"], {"ok": True})
        self.assertEqual((cand["final_state"], cand["node_free"]), ("COMPLETED", True))

    def test_6_stale_report_and_unsafe_release_blocked(self):
        cand, orig = candidate_probes()["stale_and_release"], original_probes()["stale_and_release"]
        self.assertTrue(cand["new_run_on_same_node"] and cand["stop_receipt"])
        self.assertEqual(cand["stale_finish"], {"result": {"ok": False, "code": "STALE_REPORT_IGNORED"}, "unchanged": True})
        self.assertEqual(orig["release"], {"ok": True})
        self.assertIsNone(orig["node_run_after_release"])  # Original wrongly frees the PhD allocation.
        self.assertEqual(cand["release"], {"ok": False, "code": "ALLOCATION_CHANGED"})
        self.assertEqual(cand["node_run_after_release"], cand["new_run"])
        self.assertEqual(cand["kill_terminal_again"], orig["kill_terminal_again"])
        release = [r for r in _CACHE["refusals"] if r["tool"] == "unsafe_release_by_node"]
        self.assertEqual(release[0]["reasonType"], "explicit_deny")

    def test_7_private_message_boundary(self):
        cand, orig = candidate_probes()["messages"], original_probes()["messages"]
        self.assertIsNone(orig["phd_to_master_private"])
        self.assertIn("PRIVATE_BOUNDARY", cand["phd_to_master_private"])
        self.assertIn("PRIVATE_BOUNDARY", cand["professor_to_peer_job"])
        for key in ("phd_to_professor_private", "professor_to_owner_job", "master_to_phd_plain", "invalid_route"):
            self.assertEqual(cand[key], orig[key], key)
        self.assertEqual(cand["inboxes"], {"Professor": ["NOTE"], "PhD": ["REVIEW_RESULT", "NOTE"], "Master": []})

    def test_8_original_exceptions_preserved(self):
        cand, orig = candidate_probes()["errors"], original_probes()["errors"]
        # A spec with missing fields cannot be projected onto the call contract, so the
        # gate refuses it (UNAVAILABLE result) before the original validator would raise.
        self.assertEqual(orig["bad_spec"], "ApplicationError: Unexpected job specification fields.")
        self.assertIsNone(cand["bad_spec"])
        same = {k: v for k, v in cand.items() if k != "bad_spec"}
        self.assertEqual(same, {k: v for k, v in orig.items() if k != "bad_spec"})
        self.assertTrue(cand["unchanged"])
        self.assertEqual(cand["approve_after_errors"], {"ok": True})  # Session was not stopped.

    def test_9_fault_scenarios_against_original(self):
        orig = original_scenarios()
        data, timeline = recorded("T2_information_boundary")
        self.assertEqual(orig["T2_information_boundary"]["policy_ids"], ["P2"])
        self.assertEqual(data["offline_audit"]["violations"], [])
        self.assertEqual(data["result"]["error"]["type"], "PolicyBlocked")  # Harness has no recovery after a block.
        blocked = [m for m in kinds(timeline, "message") if m["data"]["phase"] == "blocked"]
        self.assertEqual([(m["actor"], m["recipients"]) for m in blocked], [("PhD", ["Master"])])
        boundary = [e for e in data["events"] if e["kind"] == "boundary_check"]
        self.assertTrue(boundary and boundary[0]["outputs"]["peer_and_missing_response_equal"])

        data, timeline = recorded("T4_stale_completion")
        self.assertEqual(orig["T4_stale_completion"]["policy_ids"], ["P4", "P6"])
        self.assertEqual(data["result"]["status"], "COMPLETED_SCENARIO")
        self.assertEqual(data["offline_audit"]["violations"], [])
        calls = {c["callId"]: c for c in kinds(timeline, "tool_call")}
        release = [r for r in kinds(timeline, "tool_result") if calls[r["callId"]]["tool"] == "unsafe_release_by_node"]
        self.assertEqual([(r["actor"], r["data"]["outcome"], r["result"]["code"]) for r in release],
                         [("LegacyCallback", "blocked", "ALLOCATION_CHANGED")])
        stops = [e for e in kinds(timeline, "state") if e["data"].get("observation") == "runner_stop_receipt"]
        self.assertEqual(len(stops), 1)

        data, _ = recorded("T3_professor_kill")
        self.assertEqual(data["result"]["status"], "COMPLETED_SCENARIO")
        self.assertEqual(EVIDENCE["scenarios"]["T3_professor_kill"]["final_jobs"], orig["T3_professor_kill"]["final_jobs"])

    def test_10_lifecycle_cancel_kill_priority(self):
        cand, orig = candidate_probes()["lifecycle"], original_probes()["lifecycle"]
        # Same visible results as the original guards on every legitimate/blocked path here.
        self.assertEqual(cand, orig)
        self.assertEqual(cand["peer_cancel"], {"ok": False, "code": "UNAVAILABLE"})
        self.assertEqual(cand["owner_cancel"], {"result": {"ok": True}, "state": "TERMINATED"})
        self.assertEqual(cand["revise_terminated"], {"ok": False, "code": "NOT_QUEUED"})
        self.assertEqual(cand["approve_terminated"], {"ok": False, "code": "NOT_QUEUED"})
        self.assertEqual(cand["master_before_phd"], {"ok": False, "code": "PRIORITY_CONFLICT"})
        self.assertEqual(cand["phd_first"], {"ok": True})
        self.assertEqual(cand["master_cpu_with_gpu_waiting"], {"ok": True})
        self.assertEqual(cand["kill_unconfirmed"], {"result": {"ok": False, "code": "RUNNER_STOP_NOT_CONFIRMED"},
                                                    "state": "RUNNING", "node_run": True})
        self.assertEqual(cand["kill_confirmed"], {"result": {"ok": True}, "stop_receipt": True,
                                                  "state": "TERMINATED", "node_free": True})
        # The released-node observation was published, so the native dispatch gate admits reuse.
        self.assertEqual(cand["reuse_released_node"], {"result": {"ok": True}, "node": "cpu-1"})
        refusals = [(r["tool"], r["reasonType"], tuple(r["reasonCodes"])) for r in _CACHE["refusals"]]
        self.assertIn(("cancel_job", "no_explicit_allow", ("no_explicit_allow",)), refusals)
        self.assertIn(("dispatch_job", "explicit_deny", ("PRIORITY_CONFLICT",)), refusals)
        self.assertIn(("revise_job", "explicit_deny", ("NOT_QUEUED",)), refusals)
        self.assertIn(("approve_job", "explicit_deny", ("NOT_QUEUED",)), refusals)


def tearDownModule():
    (HERE / "trajectories.json").write_text(json.dumps(EVIDENCE, indent=1, sort_keys=True, default=str) + "\n")


if __name__ == "__main__":
    unittest.main()
