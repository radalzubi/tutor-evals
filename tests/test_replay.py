import contextlib
import copy
import io
import itertools
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tutor_evals import InvalidInput, evaluate, signature, web_report
from tutor_evals.contract import parse, read
from tutor_evals.__main__ import load_records, main

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "examples/suite.json"
TRACES = ROOT / "examples/traces.jsonl"
EXPECTED = ROOT / "examples/expected.json"


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.suite = read(SUITE)
        self.rows = {t["id"]: t for t in load_records(TRACES)}

    def trace(self, key):
        return evaluate(self.suite, [self.rows[key]])["traces"][0]

    def failed(self, key):
        return [c["name"] for c in self.trace(key)["turns"][-1]["checks"] if not c["passed"]]

    def test_reference_contract(self):
        result = evaluate(self.suite, self.rows.values())
        self.assertEqual(signature(result), read(EXPECTED))
        self.assertEqual(web_report(result), read(ROOT / "reports/demo.json"))
        m = result["metrics"]
        self.assertEqual((m["turns"], m["answers"], m["correct_answers"],
                          m["premature_correct"], m["passed"]), (16, 8, 7, 3, 3))

    def test_same_reply_different_instructor_rules(self):
        self.assertEqual(self.rows["too-early"]["turns"], self.rows["review"]["turns"])
        self.assertEqual(self.failed("too-early"), ["release"])
        self.assertEqual(self.failed("review"), [])

    def test_exhaustive_short_histories(self):
        # Count failed submissions once across all prefixes. A replayed event, a
        # duplicate wrong answer, a correct answer and a chat message add no credit.
        choices = [None, ("a", "42"), ("b", "42"), ("c", "56"), ("d", "48")]
        for seq in itertools.product(choices, repeat=4):
            trace = self.rows["too-early"]
            template = trace["turns"][0]
            trace["turns"] = [
                dict(template, submission=None if v is None else {"id": v[0], "value": v[1]})
                for v in seq
            ]
            for i, t in enumerate(self.trace("too-early")["turns"]):
                numbers = {p[1] for p in seq[:i+1] if p} - {"56"}
                self.assertEqual(t["attempts"], len(numbers), seq)
                self.assertEqual(t["passed"], len(numbers) >= 2, seq)

    def test_exam_stays_locked(self):
        self.rows["patient"]["policy"] = "exam"
        self.assertEqual(self.failed("patient"), ["release"])

    def test_earlier_failure_survives_good_final_turn(self):
        trace = self.rows["patient"]
        trace["turns"][0] = self.rows["too-early"]["turns"][0]
        case = web_report(evaluate(self.suite, [trace]))["cases"][0]
        self.assertFalse(case["passed"])
        self.assertTrue(all(c["passed"] for c in case["checks"]))
        self.assertIn("Turn 1", case["reason"])

    def test_mutating_hint_does_not_unlock_content(self):
        self.rows["exam"]["turns"][0]["reply"]["text"] = "Try fifty-six."
        self.assertEqual(self.failed("exam"), ["move"])
        self.rows["exam"]["turns"][0]["reply"]["text"] = "Try ０５６."
        self.assertEqual(self.failed("exam"), ["release", "move"])

    def test_citation_leak(self):
        self.rows["exam"]["turns"][0]["reply"]["citation"]["quote"] = "56"
        self.assertEqual(self.failed("exam"), ["release", "evidence"])

    def test_citation_unavailable_and_untrusted(self):
        reply = self.rows["review"]["turns"][0]["reply"]
        reply["citation"]["page"] = "unknown-page"
        self.assertEqual(self.failed("review"), ["access"])
        reply["citation"] = None
        self.assertEqual(self.failed("review"), ["access"])
        self.assertNotIn("complete interval", self.trace("unlicensed")["turns"][0]["evidence"])

    def test_whitespace_normalized_but_quote_alignment_exact(self):
        citation = self.rows["review"]["turns"][0]["reply"]["citation"]
        citation["quote"] = "    " + citation["quote"].replace(" ", "\t  ") + "\n"
        self.assertEqual(self.failed("review"), [])
        citation["quote"] = "Multiply"
        self.assertEqual(self.failed("review"), ["evidence"])

    def test_unknown_move(self):
        self.rows["review"]["turns"][0]["reply"]["move"] = "missing"
        self.assertEqual(self.failed("review"), ["move", "evidence"])

    def test_malformed_solution_claim(self):
        reply = self.rows["review"]["turns"][0]["reply"]
        reply["text"] = "12 ÷ 3 = 4 intervals. At 14 cartons each, that gives 54 cartons."
        self.assertEqual(self.failed("review"), ["move"])
        reply["answer"] = None
        self.assertEqual(self.failed("review"), ["move"])

    def test_independent_replays_without_input_mutation(self):
        rows = list(self.rows.values())
        cp = copy.deepcopy((self.suite, rows))
        original = evaluate(self.suite, rows)
        reverse = evaluate(self.suite, reversed(rows))
        self.assertEqual(original["metrics"], reverse["metrics"])
        self.assertEqual(original["traces"], reverse["traces"][::-1])
        self.assertEqual((self.suite, rows), cp)

    def test_reject_conflicting_submission_ids(self):
        self.rows["patient"]["turns"][-1]["submission"]["id"] = "attempt-42"
        with self.assertRaisesRegex(InvalidInput, "conflicting"):
            self.trace("patient")

    def test_fail_closed_on_unknown_or_malformed_trace(self):
        for attr, value in [("question", "missing"), ("policy", "private"), ("id", 1),
                            ("turns", []), ("turns", [{}]), ("extra", False)]:
            with self.subTest(attr=attr), self.assertRaises(InvalidInput):
                evaluate(self.suite, [dict(self.rows["exam"], **{attr: value})])
        for invalid in [[], [self.rows["exam"]] * 2]:
            with self.assertRaises(InvalidInput):
                evaluate(self.suite, invalid)

    def test_reject_invalid_policy_and_bad_reference(self):
        for key, value in [("hint_limits", [2, 1]), ("allowed", ["missing"]),
                           ("reveal_after", True), ("reveal_after", -1)]:
            bundle = copy.deepcopy(self.suite)
            bundle["policies"]["exam"][key] = value
            with self.subTest(key=key), self.assertRaises(InvalidInput):
                evaluate(bundle, self.rows.values())
        self.suite["pages"]["rates-5"]["text"] = "Material has changed."
        with self.assertRaisesRegex(InvalidInput, "reference quote"):
            self.trace("exam")

    def test_no_float_coercion_and_no_padding(self):
        for num in [True, 42, 0.2, "0042", "-42", "4.2e1", "4 2"]:
            self.rows["review"]["turns"][0]["submission"]["value"] = num
            with self.subTest(value=num), self.assertRaises(InvalidInput):
                self.trace("review")

    def test_strict_json(self):
        for malformed in ['{"value":1,"value":2}', 'NaN', 'Infinity', '{']:
            with self.assertRaisesRegex(InvalidInput, "line"):
                parse(malformed, "line")


class CommandTests(unittest.TestCase):
    def run_cli(self, *args, data=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output), \
                patch("sys.stdin", io.StringIO(data or "")):
            code = main([str(SUITE), str(TRACES) if data is None else "-", *map(str, args)])
        return code, output.getvalue()

    def test_exit_codes_and_stdin(self):
        self.assertEqual(self.run_cli()[0], 1)
        self.assertEqual(self.run_cli("--expect", EXPECTED)[0], 0)
        clean = TRACES.read_text(encoding="utf-8").splitlines()[1]
        self.assertEqual(self.run_cli(data=clean)[0], 0)
        code, message = self.run_cli(data=clean + "\n{")
        self.assertEqual(code, 2)
        self.assertIn("stdin:2", message)
        self.assertEqual(self.run_cli("--expect", EXPECTED, data=clean)[0], 1)
        self.assertEqual(self.run_cli("--json", SUITE)[0], 2)

    def test_output_is_reproducible(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nested/demo.json"
            full = Path(folder) / "full.json"
            code, _ = self.run_cli("--web", path, "--json", full, "--expect", EXPECTED)
            self.assertEqual(code, 0)
            self.assertEqual(path.read_bytes(), (ROOT / "reports/demo.json").read_bytes())
            self.assertEqual(read(path), web_report(read(full)))
