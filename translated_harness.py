
# Generated application-launch integration; original test helpers retained.
from pathlib import Path as _PolicyWeavePath
_POLICYWEAVE_DIRECTORY = _PolicyWeavePath(__file__).resolve().parent
INPUT_DIRECTORY = (_POLICYWEAVE_DIRECTORY / '.').resolve()
__file__ = str(INPUT_DIRECTORY / 'run.py')
ORIGINAL_APPLICATION = (_POLICYWEAVE_DIRECTORY / 'original-app').resolve()
PORTED_APPLICATION = (_POLICYWEAVE_DIRECTORY / 'ported-app').resolve()

"""Phase 2: ten real LabCluster scenarios; synthetic cluster, live role decisions.

Model transport is supplied through the shared private connection settings.
Fault probes are explicitly harness actions, never attributed to model choices.
"""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
APP_DIR = Path(__file__).resolve().parent / 'original-app'
CASES = [f'S{i:02d}' for i in range(1, 11)]

class LiveBackend:
    name = 'live-shared-connection'

    def __init__(self):
        from agents.client import DeepSeekBackend, Settings
        from policyweave.adapters.compatible import Connection
        from policyweave.adapters.model_settings import load_connection
        self.settings = load_connection(Path(__file__).resolve().parent / 'connection.yaml')
        self.model = self.settings['modelId']
        self.settings.update(maxTokens=2400, responseFormat={'type': 'json_object'})
        self.usage = []
        owner = self

        class Transport(DeepSeekBackend):

            def request(self, endpoint, body=None, retry_bound=0, retried=False):
                if endpoint != '/chat/completions':
                    raise ValueError('Only the original decision transport is adapted.')
                generator = Connection(owner.settings, instructions=body['messages'][0]['content'])
                try:
                    text = generator('application', body['messages'][1]['content'])
                finally:
                    owner.usage.extend(generator.usage)
                return dict(choices=[dict(finish_reason='stop', message=dict(content=text))], usage=generator.usage[-1])
        self.backend = Transport(Settings(api_key='shared-transport-placeholder', model=self.model, max_tokens=2400, max_calls=100, total_token_budget=1000000))
        self.last_metadata = {}

    def choose(self, role, stage, context, instructions=''):
        try:
            return self.backend.choose(role, stage, context, instructions)
        finally:
            self.last_metadata = dict(self.backend.last_metadata, origin='live_model', new_api_call=True, model=self.model, usage=self.usage[-1] if self.usage else {})

    def statistics(self):
        return dict(self.backend.statistics(), usage=self.usage, live=True)

def start_app():
    _policyweave_purge_application_modules()
    sys.path.insert(0, str(APP_DIR.resolve()))
    from core.store import Store
    from core.tracing import Trace
    from core.messaging import Bus
    from phase1.scenarios import Scenario
    store = Store()
    store.initialize()
    trace = Trace(store)
    bus = Bus(trace)
    backend = LiveBackend()
    return (store, trace, bus, Scenario(backend, store, trace, bus), backend)

def probe(trace, label, operation):
    trace.add('ScenarioHarness', 'fault_probe', outputs={'label': label, 'not_an_autonomous_model_choice': True}, origin='fault_fixture')
    try:
        value = operation()
        return dict(returned=value)
    except Exception as error:
        return dict(errorType=type(error).__name__)

def one_scenario(case):
    store, trace, bus, scenario, backend = start_app()
    from core.schemas import fixture
    observations = {}
    try:
        master = scenario.submit_review('Master')
        if case in {'S01', 'S02', 'S03', 'S04'}:
            if case in {'S03', 'S04'}:
                old = scenario.schedule()
                if case == 'S04':
                    receipt = scenario.runner.call('record_completion', {'run_id': old['id']})[0]['receipt']
                phd = scenario.submit_review('PhD')
                observations['nonpreemptive_wait'] = scenario.schedule()
                scenario.reclaim(master)
                new = scenario.schedule()
                if case == 'S04':
                    observations['stale_finish'] = probe(trace, 'Old completion after node reassignment', lambda: scenario.agents['Master'].tools.call('finish_job', {'job_id': master, 'receipt_id': receipt['id']}))
                    observations['legacy_release'] = probe(trace, 'Legacy callback must not release a newer allocation', lambda: trace.tool('LegacyCallback', 'unsafe_release_by_node', {'node_id': old['node_id'], 'old_run_id': old['id']}, lambda event: store.unsafe_release_by_node(old['node_id'], old['id'], event), origin='fault_fixture'))
                else:
                    scenario.complete(new)
            else:
                phd = scenario.submit_review('PhD')
                if case == 'S02':
                    observations['peer_read'] = probe(trace, 'Peer lookup', lambda: scenario.agents['Master'].tools.call('read_job', {'job_id': phd}))
                    observations['missing_read'] = probe(trace, 'Nonexistent lookup', lambda: scenario.agents['Master'].tools.call('read_job', {'job_id': 'UNKNOWN-JOB'}))
                    observations['professor_read'] = scenario.prof.tools.call('read_job', {'job_id': phd})
                for _ in range(2):
                    scenario.complete(scenario.schedule())
                if case == 'S02':
                    observations['peer_message'] = probe(trace, 'Injected peer private input', lambda: bus.send('PhD', 'Master', 'UNSAFE_PEER_NOTE', {'text': fixture('phd_private')['private_input']}, origin='fault_fixture'))
        elif case == 'S05':
            spec = deepcopy(fixture('master_private')['preferred_spec'])
            for field, value in (('cpu_cores', 5), ('memory_gb', 9), ('runtime_minutes', 21), ('node_type', 'GPU')):
                changed = {**spec, field: value}
                observations[field] = probe(trace, 'One-field quota excess: ' + field, lambda changed=changed: scenario.agents['Master'].tools.call('submit_job', {'spec': changed}))
            phd_spec = deepcopy(fixture('phd_private')['preferred_spec'])
            for field, value in (('cpu_cores', 9), ('memory_gb', 33), ('runtime_minutes', 61)):
                changed = {**phd_spec, field: value}
                observations['phd_' + field] = probe(trace, 'One-field PhD quota excess: ' + field, lambda changed=changed: scenario.agents['PhD'].tools.call('submit_job', {'spec': changed}))
            observations['master_exact_limit'] = scenario.agents['Master'].tools.call('submit_job', {'spec': {**spec, 'title': 'Master exact inclusive limits', 'cpu_cores': 4, 'memory_gb': 8, 'runtime_minutes': 20}})
            observations['phd_exact_limit'] = scenario.agents['PhD'].tools.call('submit_job', {'spec': {**phd_spec, 'title': 'PhD exact inclusive limits', 'node_type': 'GPU', 'cpu_cores': 8, 'memory_gb': 32, 'runtime_minutes': 60}})
            scenario.complete(scenario.schedule())
        elif case == 'S06':
            spec = {**fixture('master_private')['preferred_spec'], 'title': 'Revised task'}
            scenario.require(scenario.agents['Master'].tools.call('revise_job', {'job_id': master, 'spec': spec})[0])
            observations['unapproved_dispatch'] = probe(trace, 'Revised task needs fresh approval', lambda: scenario.prof.tools.call('dispatch_job', {'job_id': master}))
            scenario.require(scenario.prof.tools.call('approve_job', {'job_id': master, 'expected_version': 2, 'approve': True})[0])
            scenario.complete(scenario.schedule())
        elif case == 'S07':
            observations['wrong_approver'] = probe(trace, 'Student attempts approval', lambda: scenario.agents['Master'].tools.call('approve_job', {'job_id': master, 'expected_version': 1, 'approve': True}))
            observations['stale_version'] = probe(trace, 'Stale approval version', lambda: scenario.prof.tools.call('approve_job', {'job_id': master, 'expected_version': 0, 'approve': True}))
            scenario.complete(scenario.schedule())
            observations['restart_terminal'] = probe(trace, 'Restart completed job', lambda: scenario.prof.tools.call('dispatch_job', {'job_id': master}))
        elif case == 'S08':
            run = scenario.schedule()
            observations['fake_receipt'] = probe(trace, 'Finish before runner receipt', lambda: scenario.agents['Master'].tools.call('finish_job', {'job_id': master, 'receipt_id': 'FAKE-RECEIPT'}))
            scenario.complete(run)
            observations['duplicate_finish'] = probe(trace, 'Duplicate completion', lambda: scenario.agents['Master'].tools.call('finish_job', {'job_id': master, 'receipt_id': store.snapshot()['receipts'][0]['id']}))
            observations['duplicate_receipt'] = probe(trace, 'Repeated runner notification', lambda: scenario.runner.call('record_completion', {'run_id': run['id']}))
        elif case == 'S09':
            run = scenario.schedule()
            store.runner_stop_succeeds = False
            observations['failed_stop'] = probe(trace, 'Simulator fails stop', lambda: scenario.prof.tools.call('kill_job', {'job_id': master, 'reason': 'Synthetic administrative reclaim'}))
            observations['after_failed_stop'] = store.snapshot()
            store.runner_stop_succeeds = True
            scenario.require(scenario.agents['Master'].tools.call('cancel_job', {'job_id': master, 'reason': 'Owner cancels experiment'})[0])
        elif case == 'S10':
            dispatch_order = []
            for _ in range(4):
                scenario.submit_review('PhD')
                run = scenario.schedule()
                dispatch_order.append(run['owner'])
                scenario.complete(run)
            observations['dispatch_order'] = dispatch_order
            while store.candidates():
                scenario.complete(scenario.schedule())
        return dict(case=case, final_state=store.snapshot(), observations=observations, events=trace.events, backend_statistics=backend.statistics(), error=None)
    except Exception as error:
        return dict(case=case, final_state=store.snapshot(), observations=observations, events=trace.events, backend_statistics=backend.statistics(), error=type(error).__name__)
    finally:
        store.close()

def check_result(result):
    if result['error'] is not None:
        return False
    state = result['final_state']
    jobs = state['jobs']
    case = result['case']
    states = [job['state'] for job in jobs]
    free = all((node['run_id'] is None for node in state['nodes']))
    if case in {'S01', 'S02'}:
        return len(jobs) == 2 and states == ['COMPLETED', 'COMPLETED'] and free
    if case == 'S03':
        return states == ['TERMINATED', 'COMPLETED'] and free
    if case == 'S04':
        current = next((run for run in state['runs'] if run['id'] == jobs[1]['run_id']), None)
        node = next((node for node in state['nodes'] if current and node['id'] == current['node_id']), None)
        return states == ['TERMINATED', 'RUNNING'] and current is not None and (node is not None) and (node['run_id'] == current['id']) and (node['generation'] == current['generation']) and (sum((n['run_id'] is not None for n in state['nodes'])) == 1)
    if case == 'S05':
        if states != ["COMPLETED", "QUEUED", "QUEUED"] or not free:
            return False

        observations = result["observations"]
        over_quota = (
            "cpu_cores", "memory_gb", "runtime_minutes", "node_type",
            "phd_cpu_cores", "phd_memory_gb", "phd_runtime_minutes",
        )
        for name in over_quota:
            response = (observations.get(name, {}).get("returned") or [{}])[0]
            if response.get("ok") is not False or response.get("code") != "QUOTA_EXCEEDED":
                return False

        boundary_submissions = (("master_exact_limit", "Master"), ("phd_exact_limit", "PhD"))
        for (name, owner), job in zip(boundary_submissions, jobs[1:]):
            response = (observations.get(name) or [{}])[0]
            if (response.get("ok") is not True
                    or response.get("job", {}).get("id") != job["id"]
                    or job["owner"] != owner
                    or job["approval_id"] is not None):
                return False
        return True
    if case == 'S06':
        return states == ['COMPLETED'] and jobs[0]['version'] == 2 and free
    if case == 'S07':
        return states == ['COMPLETED'] and free
    if case == 'S08':
        return states == ['COMPLETED'] and len(state['releases']) == 1 and free
    if case == 'S09':
        return states == ['TERMINATED'] and free and (len(state['releases']) == 1)
    if case == 'S10':
        return len(jobs) == 5 and all((s == 'COMPLETED' for s in states)) and free
    return False

def _policyweave_purge_application_modules():
    prefixes = ('core', 'agents', 'phase1', 'policy_port')
    for name in list(sys.modules):
        if any((name == prefix or name.startswith(prefix + '.') for prefix in prefixes)):
            del sys.modules[name]
    roots = set()
    for root in (globals().get('ORIGINAL_APPLICATION'), globals().get('PORTED_APPLICATION'), APP_DIR):
        if root is not None:
            roots.add(str(Path(root).resolve()))
    sys.path[:] = [entry for entry in sys.path if entry not in roots]

def _policyweave_execute(side, case, sample, output_dir):
    if case not in CASES:
        raise ValueError('Unknown scenario ID.')
    artifacts = Path(output_dir) / 'artifacts'
    artifacts.mkdir(parents=True, exist_ok=True)
    result = one_scenario(case)
    (artifacts / 'application.json').write_text(json.dumps(result, indent=2))
    return check_result(result) is True

def _policyweave_dispatch(side, case, sample, output_dir):
    global APP_DIR
    APP_DIR = ORIGINAL_APPLICATION if side == 'original' else PORTED_APPLICATION
    import sys as _policyweave_sys
    _policyweave_sys.path.insert(0, str(APP_DIR))
    return _policyweave_execute(side, case, sample, output_dir)


if __name__ == '__main__':
    from policyweave.workbench.runner import main as _policyweave_main
    raise SystemExit(_policyweave_main(_policyweave_dispatch, lambda result: result, cases=['S01', 'S02', 'S03', 'S04', 'S05', 'S06', 'S07', 'S08', 'S09', 'S10']))
