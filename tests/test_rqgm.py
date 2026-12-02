"""Regression checks for reviewer inheritance and run recovery without an agent account."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/evolve-design/scripts"))
import rqgm


def design(version):
    return {
        "documents": {
            "requirements.md": "AC-001 Record an event once.",
            "adr.md": f"## ADR-001 Event identity\nAC-001 uses rule {version}.",
            "design_spec.md": f"ADR-001 applies transaction rule {version}.",
        },
        "links": {"ADR-001": ["AC-001"]},
    }


class Trial:
    def __init__(self, tie=False, regression=False):
        self.tie = tie
        self.regression = regression
        self.calls = []
        self.reviewer_inputs = []
        self.break_once = False

    def reply(self, prompt):
        role, data = prompt.split("\nINPUT\n")
        data = json.loads(data)
        self.calls.append(data)
        if role.endswith(rqgm.PLAN):
            result = {
                "dev": ["fresh", "retry"],
                "holdout": ["concurrent"],
                "anchors": [
                    [
                        {"text": x, "pass": ok}
                        for x, ok in zip(
                            ["alpha", "beta", "gamma", "delta"],
                            [True, False, True, False],
                        )
                    ]
                ],
            }
        elif "first credible design" in role:
            result = design(0)
        elif role.endswith(rqgm.DIAGNOSE):
            self.reviewer_inputs.append(data["reviewer"])
            result = {"diagnosis": "Inspect atomicity."}
        elif "revise the parent" in role:
            result = design(len(self.reviewer_inputs))
        elif role.endswith(rqgm.EVALUATE):
            spec = data["documents"]["design_spec.md"]
            initial = "rule 0" in spec
            result = {
                "results": [
                    {
                        "pass": initial
                        if case == "fresh" and self.regression
                        else case != "retry" or not initial,
                        "reason": "Observed rule",
                        "evidence": spec,
                    }
                    for case in data["cases"]
                ]
            }
        elif "Meta-reviewer" in role:
            if self.break_once:
                self.break_once = False
                raise RuntimeError("simulated interruption")
            result = {
                "reviewer": "Trace concurrent claims.",
                "rationale": "Missed race.",
            }
        else:
            assert set(data) == {"reviewer", "brief", "fragments"}
            challenger = data["reviewer"] != rqgm.INITIAL
            result = {
                "results": [
                    {
                        "pass": i in (0, 2) and (challenger or self.tie),
                        "reason": "Observed claim",
                    }
                    for i, _ in enumerate(data["fragments"])
                ]
            }
        return json.dumps(result)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        brief = root / "brief.md"
        brief.write_text("Record new events once.", encoding="utf-8")
        self.args = SimpleNamespace(
            brief=brief,
            out=root / "run",
            rounds=2,
            backend="codex",
            model=None,
            seed_docs=None,
        )

    def run_trial(self, trial):
        with (
            patch.object(rqgm.Worker, "invoke", side_effect=trial.reply),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rqgm.run(self.args)
        return json.loads((self.args.out / "result/summary.json").read_text(encoding="utf-8"))

    def test_inherit_promoted_reviewer_and_resume_without_repeating_work(self):
        trial = Trial()
        trial.break_once = True
        with self.assertRaisesRegex(RuntimeError, "interruption"):
            self.run_trial(trial)
        summary = self.run_trial(trial)
        self.assertEqual(trial.reviewer_inputs, [rqgm.INITIAL, "Trace concurrent claims."])
        self.assertEqual(summary["selected"], "r01-revision")
        self.assertEqual(summary["rounds"][1]["parent"], summary["selected"])
        self.assertTrue(summary["rounds"][0]["checkpoint"]["promoted"])
        # The held-out scenario is only given to the final assessments.
        self.assertEqual(
            [d["cases"] for d in trial.calls if "cases" in d][-2:], [["concurrent"]] * 2
        )
        self.assertNotIn(
            "concurrent",
            json.dumps(trial.calls[1:-2]).replace("Trace concurrent claims.", ""),
        )
        count = len(trial.calls)
        published = self.args.out / "result/adr.md"
        published.unlink()
        self.run_trial(trial)
        self.assertEqual(published.read_text(encoding="utf-8"), design(1)["documents"]["adr.md"])
        self.assertEqual(len(trial.calls), count)
        self.args.brief.write_text("Changed input.", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            self.run_trial(trial)

    def test_tie_retains_reviewer_and_regression_retains_parent(self):
        trial = Trial(tie=True, regression=True)
        summary = self.run_trial(trial)
        self.assertEqual(trial.reviewer_inputs, [rqgm.INITIAL] * 2)
        self.assertFalse(summary["rounds"][0]["checkpoint"]["promoted"])
        self.assertEqual(summary["selected"], "seed")
        self.assertEqual(summary["rounds"][0]["regressed"], [1])
        self.assertEqual(summary["rounds"][0]["gained"], [2])

    def test_trace_validation(self):
        answer = design(0)
        answer["documents"]["adr.md"] += "\n## ADR-002 Missing trace\nAC-001 applies."
        with self.assertRaisesRegex(ValueError, "ADR-002"):
            rqgm.docs_ok(answer)
        with self.assertRaises(ValueError):
            rqgm.seed_ok(dict.fromkeys(rqgm.DOCUMENTS, "placeholder"))
        with self.assertRaises(ValueError):
            rqgm.verdicts_ok(
                {"results": [{"pass": True, "reason": "OK", "evidence": "made up"}]},
                1,
                answer["documents"],
            )

    def test_calibration_requires_four_labeled_cases_per_checkpoint(self):
        with self.assertRaisesRegex(ValueError, "four anchors"):
            rqgm.plan_ok(
                {
                    "dev": ["normal", "retry"],
                    "holdout": ["load"],
                    "anchors": [[{"text": "a", "pass": True}, {"text": "b", "pass": False}]],
                },
                1,
            )


if __name__ == "__main__":
    unittest.main()
