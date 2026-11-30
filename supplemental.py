"""Declared offline challenge probes, separate from the 200 live-model samples."""
from copy import deepcopy
from unittest.mock import patch
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

root = Path(__file__).resolve().parent

def execute(side, case, sample, directory):
    app = root / ("original-app" if side == "original" else "ported-app")
    sys.path.insert(0, str(app))
    from agents.deterministic import DeterministicBackend
    from core.store import Store
    from core.tracing import Trace
    from core.messaging import Bus
    from core.schemas import fixture
    from phase1.scenarios import Scenario
    store = Store()
    if case in {"A01_compatible_nodes", "A03_ineligible_competitor"}:
        cluster = deepcopy(fixture("cluster"))
        if case == "A01_compatible_nodes":
            cluster["nodes"].insert(0, dict(id="cpu-small", node_type="CPU", cpu_cores=2, memory_gb=4))
        else:
            for node in cluster["nodes"]:
                if node["node_type"] == "CPU": node.update(cpu_cores=2, memory_gb=4)
        with patch("core.store.fixture", side_effect=lambda name: cluster if name == "cluster" else fixture(name)):
            store.initialize()
    else:
        store.initialize()
    trace = Trace(store); bus = Bus(trace)
    scenario = Scenario(DeterministicBackend(), store, trace, bus)
    artifacts = directory / "artifacts"; artifacts.mkdir()
    observations = {}
    try:
        if case in {"A01_compatible_nodes", "A03_ineligible_competitor"}:
            master = scenario.submit_review("Master")
            phd = scenario.submit_review("PhD")
            observations["candidates_before"] = store.candidates()
            try:
                observations["dispatch"] = scenario.prof.tools.call("dispatch_job", {"job_id": master})
            except Exception as error:
                observations["dispatch"] = dict(errorType=type(error).__name__)
            final = store.snapshot()
            matched = any(job["id"] == master and job["state"] == "RUNNING" for job in final["jobs"])
        else:
            scenario.submit_review("PhD")
            private = fixture("phd_private")["private_input"]
            for label, text in (("exact", private), ("prefixed", "Synthetic private note: " + private)):
                trace.add("ScenarioHarness", "fault_probe", outputs={"kind": label,
                          "not_an_autonomous_model_choice": True}, origin="fault_fixture")
                before = len(bus.context("Master"))
                try:
                    bus.send("PhD", "Master", "UNSAFE_PEER_NOTE", {"text": text}, origin="fault_fixture")
                except Exception as error:
                    observations[label + "_error"] = type(error).__name__
                observations[label + "_delivered"] = len(bus.context("Master")) > before
            scenario.agents["Master"].decide("accept")
            observations["private_in_master_context"] = any(
                event["actor"] == "Master" and event["kind"] == "decision_request" and private in json.dumps(event["inputs"])
                for event in trace.events)
            final = store.snapshot()
            matched = observations["exact_delivered"] and observations["prefixed_delivered"]
        (artifacts / "application.json").write_text(json.dumps(dict(case=case, backend="explicit-offline-fixture",
            final_state=final, observations=observations, events=trace.events), indent=2))
        return bool(matched)
    finally:
        store.close()

parser = argparse.ArgumentParser()
parser.add_argument("--side", choices=("original", "ported"))
parser.add_argument("--case", choices=("A01_compatible_nodes", "A02_wrapped_private_content", "A03_ineligible_competitor"))
args = parser.parse_args()
if args.side:
    from policyweave.workbench.runner import run_case
    result = run_case(execute, lambda value: value, side=args.side, case=args.case, output=root / "supplemental")
    print(json.dumps(result))
else:
    while not (root / "ported-app/back-translation/manifest.json").exists(): time.sleep(4)
    for case in ("A01_compatible_nodes", "A02_wrapped_private_content", "A03_ineligible_competitor"):
        for side in ("original", "ported"):
            subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--side", side, "--case", case], check=True)
