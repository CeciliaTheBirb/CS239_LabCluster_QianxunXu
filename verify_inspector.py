"""Render the saved QA answers through the UI, recomputing the native evidence.

The model adapter replays the exact accepted responses for the selected immutable
call. This is a presentation test, not an additional live provider evaluation.
"""
import argparse
import json
from pathlib import Path
import threading
from playwright.sync_api import expect, sync_playwright
from policyweave.analysis.call_analysis import call_questions
from policyweave.analysis.timeline import decode_trajectory
from policyweave.workbench.analysis import AnalysisServer

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--arm", choices=("baseline", "candidate"), default="baseline")
args = parser.parse_args()
selection = json.loads((root / "queries/selection.json").read_text())
choices = []
for allowed in (True, False):
    index, selected = next((index, row) for index, row in enumerate(selection) if row["allowed"] is allowed
                          and all((root / "queries" / args.arm / f"{index:02d}-{row['case']}-{template}.json").exists()
                                  for template in ("decision", "conditions", "flow", "effect")))
    choices.append((index, selected))
records = []
for index, selected in choices:
    base_file = root / "queries" / args.arm / f"{index:02d}-{selected['case']}"
    cached = {}
    for template in ("decision", "conditions", "flow", "effect"):
        output = Path(str(base_file) + "-" + template + ".json")
        value = json.loads(output.read_text())
        assert value.get("result", {}).get("status") == "answered"
        cached[template] = value, json.loads(output.with_suffix(".attempts.json").read_text())
    questions = call_questions(selected["allowed"])

    def generate(stage, prompt):
        payload = json.loads(prompt)
        template = payload.get("templateId") or next(q["id"] for q in questions if q["question"] == payload["question"])
        value, attempts = cached[template]
        if stage == "call-analysis-answer":
            assert payload["selectedEventId"] == selected["eventId"]
            return next(row["output"] for row in reversed(attempts) if row["stage"] == stage)
        return next(row["response"] for row in reversed(attempts) if row["stage"] == stage and not row.get("error"))

    trajectory = decode_trajectory((root / selected["path"]).read_text())
    server = AnalysisServer(("127.0.0.1", 0), trajectory, generate,
                            root / "queries" / ("ui-" + args.arm + "-" + str(index)))
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    screens = root / "screenshots" / ("inspector-reverified-" + args.arm); screens.mkdir(exist_ok=True)
    state = "checked" if selected["allowed"] else "blocked"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport=dict(width=1580, height=1100), color_scheme="light")
            errors = []; page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto("http://127.0.0.1:" + str(server.server_port), wait_until="networkidle")
            button = page.locator('[data-event-id="' + selected["eventId"] + '"]')
            if button.count() == 0: page.locator("#all-events").check()
            button.click()
            expect(page.locator("#detail")).not_to_have_attribute("aria-busy", "true")
            page.screenshot(path=str(screens / (state + "-details.png")), full_page=True)
            page.get_by_role("tab", name="Evidence", exact=True).click()
            expect(page.locator("#facts details").first).to_be_visible()
            before = page.locator("#facts").inner_text()
            page.screenshot(path=str(screens / (state + "-before.png")), full_page=True)
            page.get_by_role("button", name="After", exact=True).click()
            expect(page.locator('[data-phase="after"]')).to_have_attribute("aria-pressed", "true")
            expect(page.locator("#fact-status")).to_have_text("")
            after = page.locator("#facts").inner_text()
            page.screenshot(path=str(screens / (state + "-after.png")), full_page=True)
            page.get_by_role("tab", name="QA", exact=True).click()
            answers = []
            for question in questions:
                page.get_by_role("button", name=question["label"], exact=True).click()
                page.get_by_role("button", name="Analysis", exact=True).click()
                expect(page.locator(".analysis-answer")).to_be_visible(timeout=60000)
                assert page.locator(".analysis-answer").inner_text() == cached[question["id"]][0]["result"]["answer"]
                answers.append(dict(template=question["id"], answer=page.locator(".analysis-answer").inner_text()))
                page.screenshot(path=str(screens / (state + "-" + question["id"] + ".png")), full_page=True)
            assert not errors, errors
            records.append(dict(selection=selected, port=server.server_port, before=before, after=after,
                                answers=answers, browserErrors=errors))
            browser.close()
    finally:
        server.shutdown(); server.server_close(); thread.join()
(root / "evidence" / ("inspector-ui-" + args.arm + ".json")).write_text(json.dumps(dict(passed=True,
    modelResponses="Saved QA answers; native queries recomputed by the backend.", calls=records), indent=2))
print(args.arm, "checked and blocked Details, Before/After and all eight QA screens verified.", flush=True)
