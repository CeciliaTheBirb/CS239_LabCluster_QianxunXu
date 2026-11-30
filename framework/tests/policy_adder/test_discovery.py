"""Discovery preserves exact source identity across nested names and citations."""

from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from policyweave.core.artifacts import files, save
from policyweave.policy_adder.binding import BindingError, _symbol, evidence, validate_inventory
from policyweave.policy_adder.harness import _json_stage


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.original, self.framework = self.root / "original", self.root / "framework"
        self.original.mkdir()
        self.framework.mkdir()
        self.source = (
            'def make_tools():\n'
            '    async def read(record):\n'
            '        return record["value"]\n'
            '    return read\n\n'
            'class Factory:\n'
            '    def make(self):\n'
            '        def read(record):\n'
            '            return record["value"]\n'
            '        return read\n\n'
            'raise RuntimeError("Source must never execute during discovery")\n'
        )
        (self.original / "tools.py").write_text(self.source)
        (self.original / "policy.md").write_text("Only permitted readers may read.\n")
        self.inventory = dict(boundaries=[dict(
            id="read", kind="tool", file="tools.py", symbol="make_tools.<locals>.read",
            parameters=["record"], identity="Trusted local caller", effect="Read actual value",
            outcome="Returned value or original error",
            evidence=dict(origin="application", file="tools.py", quote='return record["value"]'),
        )], gaps=[])

    def validate(self, value=None):
        return validate_inventory(value if value is not None else self.inventory,
                                  self.original, self.framework, "policy.md")

    def test_python_and_lexical_nested_names_resolve_to_the_same_source(self):
        for lexical, qualified in (("make_tools.read", "make_tools.<locals>.read"),
                                   ("Factory.make.read", "Factory.make.<locals>.read")):
            with self.subTest(qualified=qualified):
                self.assertEqual(_symbol(self.source, lexical).lineno,
                                 _symbol(self.source, qualified).lineno)
        for invalid in ("Factory.<locals>.make", "<locals>.make_tools.read", "make_tools.read_missing", "Factory"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "actual Python function"):
                _symbol(self.source, invalid)

    def test_canonical_inventory_freezes_whole_file_offsets_for_scoped_quote(self):
        self.inventory["boundaries"][0]["symbol"] = "Factory.make.<locals>.read"
        row = self.validate()["boundaries"][0]
        self.assertEqual(row["symbol"], "Factory.make.read")
        proof = row["evidence"]
        self.assertEqual(proof["start"], self.source.rindex('return record["value"]'))
        self.assertEqual(self.source[proof["start"]:proof["end"]], proof["quote"])
        # A binding citation with no named function is still file-unique.
        with self.assertRaisesRegex(ValueError, "exact, unique source span"):
            evidence(self.inventory["boundaries"][0]["evidence"],
                     self.original, self.framework, "policy.md")

    def test_quote_in_another_function_is_rejected_even_if_globally_unique(self):
        self.inventory["boundaries"][0]["evidence"]["quote"] = "def make(self):"
        with self.assertRaisesRegex(BindingError, "within the named function"):
            self.validate()

    def test_repeated_quote_inside_the_selected_function_remains_ambiguous(self):
        source = self.source.replace('        return record["value"]',
                                     '        value = record["value"]\n        return record["value"]', 1)
        (self.original / "tools.py").write_text(source)
        self.inventory["boundaries"][0]["evidence"]["quote"] = 'record["value"]'
        with self.assertRaisesRegex(BindingError, r"matches: 2"):
            self.validate()

    def test_duplicate_function_definitions_do_not_select_the_first_match(self):
        source = self.source + 'def make_tools():\n    async def read(record):\n        return 0\n'
        for name in ("make_tools.read", "make_tools.<locals>.read"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "actual Python function"):
                _symbol(source, name)

    def test_inventory_reports_multiple_source_errors_and_rejected_sections(self):
        raw = deepcopy(self.inventory)
        raw["boundaries"][0]["parameters"] = ["invented"]
        second = deepcopy(self.inventory["boundaries"][0])
        second.update(id="missing", symbol="make_tools.missing")
        raw["boundaries"].append(second)
        raw["gaps"] = [""]
        with self.assertRaises(BindingError) as caught:
            self.validate(raw)
        self.assertEqual(caught.exception.sections, ["boundaries", "gaps"])
        for expected in ("boundaries[0]", "signature", "boundaries[1]", "make_tools.missing", "gaps[0]"):
            self.assertIn(expected, str(caught.exception))

    def test_bounded_repair_retains_valid_sections_and_records_attempt_progress(self):
        candidate = self.root / "candidate"
        candidate.mkdir()
        for path in self.original.iterdir():
            (candidate / path.name).write_bytes(path.read_bytes())
        save(self.root / "source.json", dict(files=files(self.original)))
        invalid = deepcopy(self.inventory)
        invalid["boundaries"][0]["parameters"] = ["invented"]
        attempts = []

        def plan(stage, prompt, name, **kwargs):
            state = json.loads((self.root / "workflow.json").read_text())
            attempts.append(state["stages"][stage])
            self.assertEqual(attempts[-1]["status"], "running")
            if len(attempts) == 1:
                return invalid
            self.assertEqual(kwargs["repair_sections"], ["boundaries"])
            self.assertIn("signature", prompt)
            return self.inventory

        port = SimpleNamespace(output=self.root, runtime=self.framework, plan=plan)
        accepted = _json_stage(port, "inventory", "Discover", {}, self.validate, 1)
        self.assertEqual(accepted["boundaries"][0]["symbol"], "make_tools.read")
        self.assertEqual([a["attempt"] for a in attempts], [0, 1])
        failure = json.loads((self.root / "inventory-validation-0.json").read_text())
        self.assertEqual(failure["repairSections"], ["boundaries"])
        state = json.loads((self.root / "workflow.json").read_text())
        self.assertTrue(state["stages"]["inventory"]["passed"])

    def test_port_cli_rejects_missing_native_tools_before_loading_model_credentials(self):
        from policyweave.policy_adder import student

        for missing in ("souffle", "prlimit"):
            with self.subTest(missing=missing), patch.object(student, "check_base"), \
                    patch.object(student.shutil, "which", side_effect=lambda name: None if name==missing else name), \
                    patch.object(student, "load_connection") as connection, \
                    patch("sys.argv", ["policyweave port", "--input", "original", "--output", "ported",
                                       "--connection", "private.yaml"]), patch("sys.stderr", new_callable=io.StringIO) as error:
                with self.assertRaises(SystemExit) as caught:
                    student.port_main()
                self.assertEqual(caught.exception.code, 1)
                self.assertIn(missing + " on PATH", error.getvalue())
                connection.assert_not_called()

    def test_port_cli_rejects_excessive_repair_count_before_model_or_workspace_creation(self):
        from policyweave.policy_adder import student

        with patch.object(student, "check_base"), patch.object(student, "run") as run, \
                patch.object(student, "load_connection") as connection, \
                patch("sys.argv", ["policyweave port", "--input", "original", "--output", "ported",
                                   "--connection", "private.yaml", "--repairs", "4"]), \
                patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit):
                student.port_main()
            connection.assert_not_called()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
