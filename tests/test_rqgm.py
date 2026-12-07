"""Regression checks for reviewer inheritance, run recovery, ADR traceability and reply
handling without an agent account."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/evolve-adr/scripts"))
import rqgm

CRITERIA = ["AC-001", "AC-002", "AC-003", "AC-010"]


def design(version):
    return {
        "documents": {
            "requirements.md": "AC-001 Record an event once.",
            "adr.md": f"## ADR-001 Event identity\nAC-001 uses rule {version}.",
            "design_spec.md": f"ADR-001 applies transaction rule {version}.",
        },
        "links": {"ADR-001": ["AC-001"]},
    }


def trace_answer(adr, links, criteria=CRITERIA):
    documents = {
        "requirements.md": "\n".join(f"{ac} text." for ac in criteria),
        "adr.md": adr,
        "design_spec.md": "ADR-001 ADR-001.1 ADR-002 apply.",
    }
    return {"documents": documents, "links": links}


def trace(adr, links, criteria=CRITERIA):
    rqgm.docs_ok(trace_answer(adr, links, criteria))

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


# (layout, links, an AC that ADR-001 must list because its section contains it)
BOUNDARIES = {
    "same level ends the section": (
        "## ADR-001 a\nAC-001\n## Notes\nAC-002\n",
        {"ADR-001": ["AC-001"]},
        None,
    ),
    "higher level ends the section": (
        "## ADR-001 a\nAC-001\n# Part\nAC-002\n",
        {"ADR-001": ["AC-001"]},
        None,
    ),
    "deeper headings stay": (
        "## ADR-001 a\nAC-001\n### Alternatives\nAC-002\n#### Deep\nAC-003\n## Next\nAC-010\n",
        {"ADR-001": ["AC-001", "AC-002", "AC-003"]},
        "AC-003",
    ),
    "level jump stays": (
        "## ADR-001 a\nAC-001\n#### Deep\nAC-002\n### Mid\nAC-003\n## Next\nAC-010\n",
        {"ADR-001": ["AC-001", "AC-002", "AC-003"]},
        "AC-003",
    ),
    "heading text": (
        "## ADR-001 a\nAC-001\n### Notes AC-002\nx\n## ADR-002 b (AC-003)\nAC-010\n# End AC-001\n",
        {"ADR-001": ["AC-001", "AC-002"], "ADR-002": ["AC-010"]},
        "AC-002",
    ),
    "nested decision": (
        "# Decisions\n## ADR-001 Parent\nAC-001\n### ADR-001.1 Child\nAC-002\n#### Detail\nAC-003\n"
        "## ADR-002 Other\nAC-010\n# Appendix\nAC-001\n",
        {
            "ADR-001": ["AC-001", "AC-002", "AC-003"],
            "ADR-001.1": ["AC-002", "AC-003"],
            "ADR-002": ["AC-010"],
        },
        "AC-003",
    ),
}


class DecisionTraceTest(unittest.TestCase):
    def test_section_boundaries(self):
        for name, (adr, links, required) in BOUNDARIES.items():
            with self.subTest(name):
                trace(adr, links)
                if required:
                    short = {**links, "ADR-001": [a for a in links["ADR-001"] if a != required]}
                    with self.assertRaisesRegex(
                        ValueError, f"missing AC in links for ADR-001: {required} "
                    ):
                        trace(adr, short)

    def test_superseded_decision_may_omit_links_but_not_through_a_nested_one(self):
        trace("## ADR-001 a\nAC-001\n## ADR-002 old\n- Status: superseded\nAC-002\n",
              {"ADR-001": ["AC-001"]})
        nested = "## ADR-001 a\nAC-001\n### ADR-001.1 old\n- Status: superseded\nAC-002\n"
        with self.assertRaisesRegex(ValueError, "missing decision link for ADR-001$"):
            trace(nested, {"ADR-001.1": ["AC-002"]})
        trace(nested, {"ADR-001": ["AC-001", "AC-002"]})

    def test_duplicate_decisions_are_rejected(self):
        for adr in (
            "## ADR-001 a\nAC-001\n## ADR-001 again\nAC-001\n",
            "## ADR-001 a\nAC-001\n### ADR-001 nested again\nAC-001\n",
            "## ADR-001 a\nAC-001\n## Notes\n### ADR-001: later\nAC-001\n",
        ):
            with self.subTest(adr=adr), self.assertRaisesRegex(ValueError, "duplicate decision"):
                trace(adr, {"ADR-001": ["AC-001"]})

    def test_missing_ids_are_sorted_unique_and_come_with_the_remedy(self):
        criteria = [f"AC-{n:03d}" for n in range(1, 13)]
        cited = "AC-007 AC-012 AC-004 AC-009 AC-001 AC-011 AC-006 AC-003 AC-010 AC-005 AC-008 AC-002"
        with self.assertRaises(ValueError) as caught:
            trace(f"## ADR-001 a\n{cited} AC-003 again.\n", {"ADR-001": ["AC-001"]}, criteria)
        self.assertEqual(
            str(caught.exception),
            f"missing AC in links for ADR-001: {', '.join(criteria[1:])} "
            "(every AC ID cited in the ADR-001 section must be listed in links['ADR-001'])",
        )


class ReplyParserTest(unittest.TestCase):
    def test_raw_and_fenced_replies(self):
        accepted = {
            "raw": '  {"a": 1}\n',
            "fenced with prose after": '```json\n{"a": 1}\n```\n\nSummary: ok.\nRisk: none.',
            "unlabelled after prose": 'Here:\n```\n{"a": 1}\n```\nDone.',
            "tilde, upper-case label": '~~~JSON\n{"a": 1}\n~~~\nDone.',
            "multi-line body": '```json\n{\n  "a":\n 1\n}\n```',
            "label padding": '```json  \n{"a": 1}\n```\nx',
            "CRLF": '```json\r\n{"a": 1}\r\n```\r\nDone.',
            "CR only": '```json\r{\r  "a": 1\r}\r```\rDone.',
            "CR only, unlabelled": '```\r{"a": 1}\r```',
            "longer outer fence is skipped whole": '````text\n```json\n{"x": 0}\n```\n````\n'
            '```json\n{"a": 1}\n```',
            "longer closing fence": '```json\n{"a": 1}\n````\nDone.',
            "inline code is not a fence": '`ADR-001` is linked.\n```json\n{"a": 1}\n```',
            "skips a non-JSON block": '```python\nprint(1)\n```\n```json\n{"a": 1}\n```\n',
            "first JSON block wins": '```json\n{"a": 1}\n```\n```json\n{"a": 2}\n```',
        }
        for name, reply in accepted.items():
            with self.subTest(name):
                self.assertEqual(rqgm.parse_reply(reply), {"a": 1})

    def test_fences_inside_json_strings_are_left_alone(self):
        inner = {"documents": {"adr.md": "## ADR-001 a\n```bash\n# x\n```\nAC-001"}}
        raw = json.dumps(inner)
        self.assertEqual(rqgm.parse_reply(raw), inner)
        self.assertEqual(rqgm.parse_reply(f"```json\n{raw}\n```\n\nNote: done."), inner)

    def test_unicode_in_json_strings_survives_every_line_ending(self):
        for char in ("\u2028", "\u2029", "\x85", "한글"):
            body = json.dumps({"a": f"x{char}y"}, ensure_ascii=False)
            for eol in ("\n", "\r\n", "\r"):
                with self.subTest(char=char, eol=eol):
                    reply = f"```json{eol}{body}{eol}```{eol}Note."
                    self.assertEqual(rqgm.parse_reply(reply), {"a": f"x{char}y"})
                    self.assertEqual(rqgm.parse_reply(body), {"a": f"x{char}y"})

    def test_incomplete_or_unusable_replies_are_rejected(self):
        for reply in (
            "Summary only.",
            "",
            '```json\n{"a": 1}\nno closing fence',
            '```text\n{"a": 1}\n```',
            '```json\n{"a": 1,}\n```\nsummary',
            "```json\n```",
            "```\nnot json\n```\n```json\n{\"a\": 1}\n```",
            '```json\n{"a": 1}\n``` done',
            '~~~json\n{"a": 1}\n```',
            '    ```json\n{"a": 1}\n    ```',
            '````json\n{"a": 1}\n```',
        ):
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                rqgm.parse_reply(reply)


class AskTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.worker = rqgm.Worker(Path(tmp.name), "codex", None)

    def ask(self, replies, validate, stage="stage"):
        with (
            patch.object(rqgm.Worker, "invoke", side_effect=replies) as invoke,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            try:
                answer = self.worker.ask(stage, "Instruction.", {"k": 1}, validate)
            except ValueError as exc:
                answer = exc
        return answer, [call.args[0] for call in invoke.call_args_list]

    def test_fenced_reply_with_prose_is_accepted_without_a_retry(self):
        body = json.dumps({"diagnosis": "d\u2028é"}, ensure_ascii=False)
        for stage, eol in enumerate(("\n", "\r\n", "\r")):
            with self.subTest(eol=eol):
                reply = f"```json{eol}{body}{eol}```{eol}{eol}Omitted: nothing."
                answer, prompts = self.ask([reply], rqgm.text_field("diagnosis"), f"s{stage}")
                self.assertEqual(answer, {"diagnosis": "d\u2028é"})
                self.assertEqual(len(prompts), 1)

    def test_invalid_reply_retries_once_then_fails_without_saving(self):
        answer, prompts = self.ask(["No JSON here.", "Still none."], rqgm.text_field("diagnosis"))
        self.assertRegex(str(answer), r"^stage: invalid reply: Expecting value")
        self.assertEqual(len(prompts), 2)
        self.assertEqual(list(self.worker.directory.iterdir()), [])
        fixed = ["No JSON here.", '```json\n{"diagnosis":"fixed"}\n```']
        answer, prompts = self.ask(fixed, rqgm.text_field("diagnosis"), "other")
        self.assertEqual(answer, {"diagnosis": "fixed"})
        self.assertEqual(len(prompts), 2)

    def test_long_missing_list_and_remedy_reach_the_retry(self):
        criteria = [f"AC-{n:03d}" for n in range(1, 61)]
        bad = trace_answer("## ADR-001 a\n" + " ".join(criteria), {"ADR-001": ["AC-001"]}, criteria)
        good = {**bad, "links": {"ADR-001": criteria}}
        answer, prompts = self.ask([json.dumps(bad), json.dumps(good)], rqgm.docs_ok)
        self.assertEqual(answer, good)
        missing = ", ".join(criteria[1:])
        self.assertGreater(len(missing), 400)
        self.assertIn(
            f"missing AC in links for ADR-001: {missing} "
            "(every AC ID cited in the ADR-001 section must be listed in links['ADR-001'])",
            prompts[1],
        )

    def test_retry_names_the_result_with_the_bad_quote(self):
        docs = design(0)["documents"]
        rows = [
            {"pass": False, "reason": "gap", "evidence": ""},
            {"pass": True, "reason": "OK", "evidence": f"Event identity … {docs['design_spec.md']}"},
        ]
        fixed = [rows[0], {**rows[1], "evidence": docs["design_spec.md"]}]
        replies = [json.dumps({"results": rows}), json.dumps({"results": fixed})]
        with patch.object(rqgm.Worker, "invoke", side_effect=replies) as invoke:
            with contextlib.redirect_stdout(io.StringIO()):
                results = rqgm.assess(self.worker, "dev", "brief", docs, ["a", "b"])
        self.assertEqual(results, fixed)
        self.assertIn("result 2: pass requires one contiguous excerpt", invoke.call_args_list[1].args[0])


class VerdictEvidenceTest(unittest.TestCase):
    def test_pass_needs_one_contiguous_verbatim_excerpt_and_names_its_index(self):
        docs = design(0)["documents"]
        adr, spec = docs["adr.md"], docs["design_spec.md"]
        for evidence in (
            f"Event identity … {spec}",
            "ADR-001 applies / AC-001 uses",
            f"{adr[:12]} {adr[-8:]}",
            docs["requirements.md"],
            "   ",
            None,
        ):
            with self.subTest(evidence=evidence):
                row = {"pass": True, "reason": "r", **({} if evidence is None else {"evidence": evidence})}
                rows = [{"pass": False, "reason": "r"}, row]
                with self.assertRaisesRegex(
                    ValueError, "^result 2: pass requires one contiguous excerpt copied verbatim"
                ):
                    rqgm.verdicts_ok({"results": rows}, 2, docs)
        accepted = [
            {"pass": True, "reason": "r", "evidence": "Event identity\nAC-001 uses"},
            {"pass": False, "reason": "r"},
        ]
        rqgm.verdicts_ok({"results": accepted}, 2, docs)
        rqgm.verdicts_ok({"results": [{"pass": True, "reason": "r"}]}, 1)


if __name__ == "__main__":
    unittest.main()
