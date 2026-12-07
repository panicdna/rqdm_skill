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
import check_decision
import rqgm


def trace_docs(adr):
    return {
        "requirements.md": "AC-001 one.\nAC-002 two.\nAC-003 three.\nAC-010 ten.",
        "adr.md": adr,
        "design_spec.md": "ADR-001 ADR-001.1 ADR-002 apply.",
    }


def trace(adr, links):
    rqgm.docs_ok({"documents": trace_docs(adr), "links": links})


def check_sees(adr_text, adr, ac):
    """Whether check_decision.check finds the AC in the body of the given ADR."""
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        for name, text in trace_docs(adr_text).items():
            (folder / name).write_text(text, encoding="utf-8")
        issues = check_decision.check(folder, adr, [ac])
    assert not any("expected one heading" in issue for issue in issues), issues
    return not any("does not reference" in issue for issue in issues)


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


class DecisionSectionTest(unittest.TestCase):
    def test_trace_error_names_missing_criteria(self):
        answer = design(0)
        answer["documents"]["adr.md"] += "\nRejected alternative would break AC-999."
        with self.assertRaisesRegex(ValueError, r"missing AC in links for ADR-001: AC-999"):
            rqgm.docs_ok(answer)

    def test_trace_error_sorts_ids_and_explains_how_to_fix_links(self):
        # Eleven shuffled IDs: set iteration order cannot match the sorted order by chance.
        cited = "AC-007 AC-012 AC-004 AC-009 AC-001 AC-011 AC-006 AC-003 AC-010 AC-005 AC-008 AC-002"
        adr = f"## ADR-001 a\n{cited} AC-003 again.\n"
        with self.assertRaises(ValueError) as caught:
            trace(adr, {"ADR-001": ["AC-001"]})
        missing = ", ".join(f"AC-{n:03d}" for n in range(2, 13))
        self.assertEqual(
            str(caught.exception),
            f"missing AC in links for ADR-001: {missing} "
            "(every AC ID cited in the ADR-001 section must be listed in links['ADR-001'])",
        )

    def test_ids_in_alternatives_and_consequences_must_be_linked(self):
        adr = (
            "## ADR-001 a\n- AC: AC-001\n"
            "### Alternatives\nOption X breaks AC-002.\n"
            "### Consequences\n- Slower for AC-003.\n"
        )
        with self.assertRaisesRegex(ValueError, "ADR-001: AC-002, AC-003 "):
            trace(adr, {"ADR-001": ["AC-001"]})
        trace(adr, {"ADR-001": ["AC-001", "AC-002", "AC-003"]})

    def test_non_adr_heading_ends_decision_section(self):
        answer = design(0)
        answer["documents"]["adr.md"] += "\n## Traceability\n| AC-999 | ADR-001 |"
        rqgm.docs_ok(answer)
        self.assertNotIn("AC-999", rqgm.decision_sections(answer["documents"])["ADR-001"])

    def test_same_or_higher_level_heading_ends_section_and_deeper_one_does_not(self):
        for heading, ends in (
            ("# Appendix", True),
            ("## Appendix", True),
            ("### Appendix", False),
            ("#### Appendix", False),
        ):
            with self.subTest(heading=heading):
                adr = f"## ADR-001 a\nAC-001\n{heading}\nAC-002\n## ADR-002 b\nAC-003\n"
                sections = rqgm.decision_sections({"adr.md": adr})
                self.assertEqual(("AC-002" not in sections["ADR-001"]), ends)
                self.assertEqual("AC-002" in sections["ADR-001"], not ends)
                self.assertNotIn("AC-002", sections["ADR-002"])

    def test_heading_lines_belong_to_enclosing_sections_but_not_to_the_one_they_close_or_open(self):
        adr = (
            "## ADR-001 a\nAC-001\n### Notes AC-002\nbody\n"
            "## ADR-002 Retry policy (AC-003)\nAC-010\n# Traceability AC-001\n"
        )
        sections = rqgm.decision_sections({"adr.md": adr})
        self.assertEqual(set(rqgm.AC_ID.findall(sections["ADR-001"])), {"AC-001", "AC-002"})
        self.assertEqual(set(rqgm.AC_ID.findall(sections["ADR-002"])), {"AC-010"})
        trace(adr, {"ADR-001": ["AC-001", "AC-002"], "ADR-002": ["AC-010"]})

    def test_deeper_headings_belong_to_the_decision_even_after_a_level_jump(self):
        adr = "## ADR-001 a\nAC-001\n#### Deep\nAC-002\n### Mid\nAC-003\n## Next\nAC-010\n"
        body = rqgm.decision_sections({"adr.md": adr})["ADR-001"]
        self.assertEqual(set(rqgm.AC_ID.findall(body)), {"AC-001", "AC-002", "AC-003"})
        self.assertIn("#### Deep", body)

    def test_nested_decision_belongs_to_enclosing_decision_and_keeps_its_own_section(self):
        adr = (
            "# Decisions\n## ADR-001 Parent\n- AC: AC-001\n"
            "### ADR-001.1 Child\n- AC: AC-002\n"
            "#### Detail\nMore about the child.\n"
            "## ADR-002 Other\n- AC: AC-003\n# Appendix\nAC-010\n"
        )
        sections = rqgm.decision_sections({"adr.md": adr})
        self.assertEqual(list(sections), ["ADR-001", "ADR-001.1", "ADR-002"])
        ids = {key: set(rqgm.AC_ID.findall(body)) for key, body in sections.items()}
        self.assertEqual(ids["ADR-001"], {"AC-001", "AC-002"})
        self.assertIn("### ADR-001.1 Child", sections["ADR-001"])
        self.assertIn("More about the child.", sections["ADR-001"])
        self.assertEqual(ids["ADR-001.1"], {"AC-002"})
        self.assertNotIn("ADR-001.1 Child", sections["ADR-001.1"])
        self.assertEqual(ids["ADR-002"], {"AC-003"})
        links = {"ADR-001.1": ["AC-002"], "ADR-002": ["AC-003"]}
        with self.assertRaisesRegex(ValueError, "missing AC in links for ADR-001: AC-002 "):
            trace(adr, {"ADR-001": ["AC-001"], **links})
        trace(adr, {"ADR-001": ["AC-001", "AC-002"], **links})

    def test_fenced_lines_and_bare_hashes_are_not_headings(self):
        adr = (
            "## ADR-001 a\nAC-001\n```bash\n# AC-003 in a comment\n## ADR-009 x\n```\n"
            "~~~\n# AC-010\n~~~\n##\n## \nAC-002\n    # indented code\n"
        )
        sections = rqgm.decision_sections({"adr.md": adr})
        self.assertEqual(list(sections), ["ADR-001"])
        self.assertEqual(set(rqgm.AC_ID.findall(sections["ADR-001"])), {"AC-001", "AC-002"})

    def test_sections_match_check_decision(self):
        layouts = {
            "trailing traceability": "## ADR-001 a\nAC-001\n## ADR-002 b\nAC-002\n"
            "## 추적표\n| AC-001 | ADR-001 |\n| AC-003 | ADR-001 |\n",
            "nested": "## ADR-001 a\nAC-001\n### ADR-001.1 b\nAC-002\n## ADR-002 c\nAC-003\n",
            "nested then return": "# Decisions\n## ADR-001 a\nAC-001\n### ADR-001.1 b\nAC-002\n"
            "### Notes\nAC-003\n## ADR-002 c\nAC-010\n# Appendix\nAC-001\n",
            "higher level": "## ADR-001 a\nAC-001\n# Part\nAC-002\n## ADR-002: c\nAC-003\n",
            "same level": "### ADR-001 a\nAC-001\n### Notes\nAC-002\n#### Deep\nAC-003\n",
            "level jump": "## ADR-001 a\nAC-001\n#### Deep\nAC-002\n### Mid\nAC-003\n## Z\nAC-010\n",
            "fences": "## ADR-001 a\nAC-001\n```\n# AC-002\n```\n~~~sh\n# AC-003\n~~~\nAC-010\n",
            "bare hashes": "## ADR-001 a\nAC-001\n##\n## \nAC-002\n    # code\nAC-003\n",
            "indented heading": "## ADR-001 a\nAC-001\n   ## Notes\nAC-002\n",
            "siblings": "# Decisions\n## ADR-001 a\nAC-001\n## ADR-002 b\nAC-002\n# More\nAC-003\n",
            "ids in headings": "## ADR-001 a\nAC-001\n### Notes AC-002\nx\n## ADR-002 b (AC-003)\n"
            "AC-010\n# End AC-001\n",
        }
        for name, adr in layouts.items():
            sections = rqgm.decision_sections({"adr.md": adr})
            self.assertTrue(sections, name)
            for key, body in sections.items():
                for ac in ("AC-001", "AC-002", "AC-003", "AC-010"):
                    with self.subTest(layout=name, adr=key, ac=ac):
                        self.assertEqual(ac in rqgm.AC_ID.findall(body), check_sees(adr, key, ac))

    def test_duplicate_decisions_are_rejected(self):
        for adr in (
            "## ADR-001 a\nAC-001\n## ADR-001 again\nAC-001\n",
            "## ADR-001 a\nAC-001\n### ADR-001 nested again\nAC-001\n",
            "## ADR-001 a\nAC-001\n## Notes\n### ADR-001: later\nAC-001\n",
        ):
            with self.subTest(adr=adr):
                with self.assertRaisesRegex(ValueError, "duplicate decision ADR-001"):
                    rqgm.decision_sections({"adr.md": adr})
                with self.assertRaisesRegex(ValueError, "duplicate decision ADR-001"):
                    trace(adr, {"ADR-001": ["AC-001"]})

    def test_traceability_stays_strict(self):
        with self.assertRaisesRegex(ValueError, "missing decision link for ADR-002"):
            trace("## ADR-001 a\nAC-001\n## ADR-002 b\nAC-002\n", {"ADR-001": ["AC-001"]})
        with self.assertRaisesRegex(ValueError, "invalid decision links"):
            trace("## ADR-001 a\nAC-001\n", {"ADR-001": ["AC-001"], "ADR-404": ["AC-001"]})
        with self.assertRaisesRegex(ValueError, "does not reference AC-002"):
            trace("## ADR-001 a\nAC-001\n", {"ADR-001": ["AC-001", "AC-002"]})

    def test_superseded_decision_may_omit_links_but_not_through_a_nested_one(self):
        archived = "## ADR-001 a\nAC-001\n## ADR-002 old\n- Status: superseded\nAC-002\n"
        trace(archived, {"ADR-001": ["AC-001"]})
        nested = "## ADR-001 a\nAC-001\n### ADR-001.1 old\n- Status: superseded\nAC-002\n"
        self.assertEqual(rqgm.archived_decisions({"adr.md": nested}), {"ADR-001.1"})
        with self.assertRaisesRegex(ValueError, "missing decision link for ADR-001"):
            trace(nested, {"ADR-001.1": ["AC-002"]})
        trace(nested, {"ADR-001": ["AC-001", "AC-002"]})


class ReplyParserTest(unittest.TestCase):
    def test_raw_json_is_parsed_before_looking_for_fences(self):
        self.assertEqual(rqgm.parse_reply('{"a":"```json\\n"}'), {"a": "```json\n"})
        raw = '{"documents":{"adr.md":"## ADR-001 a\\n```bash\\n# x\\n```\\n"}}'
        self.assertEqual(rqgm.parse_reply(raw), json.loads(raw))
        self.assertEqual(rqgm.parse_reply('  {"results": []}\n'), {"results": []})

    def test_first_fenced_block_is_used_even_with_surrounding_prose(self):
        reply = '```json\n{"results":[]}\n```\n\nSummary: all cases pass.\nRisk: none.'
        self.assertEqual(rqgm.parse_reply(reply), {"results": []})
        self.assertEqual(rqgm.parse_reply("Here:\n```\n{\"a\": 1}\n```\nDone."), {"a": 1})
        self.assertEqual(rqgm.parse_reply('~~~JSON\n{"a": 2}\n~~~\nDone.'), {"a": 2})
        self.assertEqual(rqgm.parse_reply('```json\n{\n  "a": [1,\n 2]\n}\n```'), {"a": [1, 2]})

    def test_only_the_first_json_or_unlabelled_block_counts(self):
        reply = '```json\n{"n": 1}\n```\ntext\n```json\n{"n": 2}\n```'
        self.assertEqual(rqgm.parse_reply(reply), {"n": 1})
        later = '```python\nprint(1)\n```\nprose\n```json\n{"n": 3}\n```\ntail'
        self.assertEqual(rqgm.parse_reply(later), {"n": 3})
        with self.assertRaises(ValueError):
            rqgm.parse_reply('```\nnot json\n```\n```json\n{"n": 4}\n```')

    def test_fence_rules(self):
        accepted = {
            "label padding": '```json  \n{"a": 1}\n```\nx',
            "longer outer fence is skipped whole": '````text\n```json\n{"x": 0}\n```\n````\n'
            '```json\n{"a": 1}\n```',
            "inline code is not a fence": '`ADR-001` is linked.\n```json\n{"a": 1}\n```',
            "crlf": '```json\r\n{"a": 1}\r\n```\r\nDone.',
            "longer closing fence": '```json\n{"a": 1}\n````\nDone.',
        }
        for name, reply in accepted.items():
            with self.subTest(name):
                self.assertEqual(rqgm.parse_reply(reply), {"a": 1})
        rejected = {
            "text after the closing fence": '```json\n{"a": 1}\n``` done',
            "tilde block closed by backticks": '~~~json\n{"a": 1}\n```',
            "indented four spaces": '    ```json\n{"a": 1}\n    ```',
            "shorter closing fence": '````json\n{"a": 1}\n```',
        }
        for name, reply in rejected.items():
            with self.subTest(name), self.assertRaises(ValueError):
                rqgm.parse_reply(reply)

    def test_unicode_line_separators_inside_json_strings_survive_a_fence(self):
        for char in (" ", " ", "\x85"):
            with self.subTest(char=char):
                body = json.dumps({"a": f"x{char}y"}, ensure_ascii=False)
                self.assertEqual(rqgm.parse_reply(body), {"a": f"x{char}y"})
                reply = f"```json\n{body}\n```\nNote."
                self.assertEqual(rqgm.parse_reply(reply), {"a": f"x{char}y"})

    def test_fence_with_embedded_fences_in_json_strings_is_kept_whole(self):
        inner = {"documents": {"adr.md": "## ADR-001 a\n```bash\n# x\n```\nAC-001"}}
        reply = "```json\n" + json.dumps(inner) + "\n```\n\nNote: done."
        self.assertEqual(rqgm.parse_reply(reply), inner)

    def test_replies_without_a_complete_json_or_unlabelled_block_are_rejected(self):
        for reply in (
            "Summary only.",
            "",
            '```json\n{"a": 1}\nno closing fence',
            '```text\n{"a": 1}\n```',
            '```json\n{"a": 1,}\n```\nsummary',
            "```json\n```",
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

    def test_fence_followed_by_prose_is_accepted_without_a_retry(self):
        reply = '```json\n{"diagnosis":"d"}\n```\n\nOmitted: nothing. Risk: low.'
        answer, prompts = self.ask([reply], rqgm.text_field("diagnosis"))
        self.assertEqual(answer, {"diagnosis": "d"})
        self.assertEqual(len(prompts), 1)
        saved = json.loads((self.worker.directory / "stage.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["answer"], {"diagnosis": "d"})

    def test_invalid_reply_still_retries_once_then_fails(self):
        answer, prompts = self.ask(["No JSON here.", "Still none."], rqgm.text_field("diagnosis"))
        self.assertIsInstance(answer, ValueError)
        self.assertRegex(str(answer), r"^stage: invalid reply: Expecting value")
        self.assertEqual(len(prompts), 2)
        self.assertEqual(len(list(self.worker.directory.iterdir())), 0)
        answer, prompts = self.ask(
            ["No JSON here.", '{"diagnosis":"fixed"}'], rqgm.text_field("diagnosis"), "other"
        )
        self.assertEqual(answer, {"diagnosis": "fixed"})
        self.assertEqual(len(prompts), 2)

    def test_semantic_validation_still_applies_to_fenced_replies(self):
        replies = ['```json\n{"diagnosis":""}\n```\nok', '```json\n{"diagnosis":" "}\n```\nok']
        answer, prompts = self.ask(replies, rqgm.text_field("diagnosis"))
        self.assertRegex(str(answer), "stage: invalid reply: empty diagnosis")
        self.assertEqual(len(prompts), 2)

    def test_retry_prompt_asks_for_a_fix_and_names_the_missing_links(self):
        bad = design(0)
        bad["documents"]["requirements.md"] = "AC-001 one.\nAC-002 two."
        bad["documents"]["adr.md"] += "\n- Alternative X would break AC-002."
        good = {**bad, "links": {"ADR-001": ["AC-001", "AC-002"]}}
        answer, prompts = self.ask([json.dumps(bad), json.dumps(good)], rqgm.docs_ok)
        self.assertEqual(answer, good)
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("Validation error", prompts[0])
        self.assertIn(
            "\nFix the response and return only the JSON object. Validation error: "
            "missing AC in links for ADR-001: AC-002 (every AC ID cited in the ADR-001 "
            "section must be listed in links['ADR-001'])",
            prompts[1],
        )
        self.assertNotIn("response format", prompts[1])

    def test_retry_prompt_names_the_result_with_the_bad_quote(self):
        docs = design(0)["documents"]
        joined = f"Event identity … {docs['design_spec.md']}"
        rows = [
            {"pass": False, "reason": "gap", "evidence": ""},
            {"pass": True, "reason": "OK", "evidence": joined},
        ]
        fixed = [rows[0], {**rows[1], "evidence": docs["design_spec.md"]}]
        replies = [json.dumps({"results": rows}), json.dumps({"results": fixed})]
        with patch.object(rqgm.Worker, "invoke", side_effect=replies) as invoke:
            with contextlib.redirect_stdout(io.StringIO()):
                results = rqgm.assess(self.worker, "dev", "brief", docs, ["a", "b"])
        self.assertEqual(results, fixed)
        first, second = (call.args[0] for call in invoke.call_args_list)
        self.assertIn(rqgm.EVALUATE, first)
        self.assertIn("Validation error: result 2: pass requires one contiguous excerpt", second)


class VerdictEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.docs = design(0)["documents"]

    def verdicts(self, *rows):
        return {"results": [{"reason": "r", **row} for row in rows]}

    def test_error_names_the_one_based_result_and_the_required_form(self):
        answer = self.verdicts(
            {"pass": False, "evidence": ""},
            {"pass": True, "evidence": "first … second"},
        )
        with self.assertRaisesRegex(ValueError, "^result 2: .*one contiguous excerpt.*verbatim"):
            rqgm.verdicts_ok(answer, 2, self.docs)
        answer = self.verdicts({"pass": True, "evidence": "made up"})
        with self.assertRaisesRegex(ValueError, "^result 1: "):
            rqgm.verdicts_ok(answer, 1, self.docs)

    def test_joined_or_shortened_excerpts_are_rejected_even_if_each_part_is_verbatim(self):
        adr, spec = self.docs["adr.md"], self.docs["design_spec.md"]
        for evidence in (
            f"Event identity … {spec}",
            "ADR-001 applies / AC-001 uses",
            f"{adr[:12]} {adr[-8:]}",
            adr[:-1] + " ",
            "",
            None,
            "   ",
        ):
            with self.subTest(evidence=evidence):
                row = {"pass": True} if evidence is None else {"pass": True, "evidence": evidence}
                with self.assertRaisesRegex(ValueError, "result 1: .*contiguous"):
                    rqgm.verdicts_ok(self.verdicts(row), 1, self.docs)

    def test_one_contiguous_verbatim_excerpt_is_accepted(self):
        spec, adr = self.docs["design_spec.md"], self.docs["adr.md"]
        answer = self.verdicts(
            {"pass": True, "evidence": spec},
            {"pass": True, "evidence": "Event identity\nAC-001 uses"},
            {"pass": False, "evidence": ""},
            {"pass": False},
        )
        rqgm.verdicts_ok(answer, 4, self.docs)
        self.assertIn("Event identity\nAC-001 uses", adr)

    def test_requirements_are_not_accepted_as_evidence(self):
        answer = self.verdicts({"pass": True, "evidence": self.docs["requirements.md"]})
        with self.assertRaisesRegex(ValueError, "^result 1: "):
            rqgm.verdicts_ok(answer, 1, self.docs)

    def test_calibration_verdicts_need_no_evidence(self):
        rqgm.verdicts_ok(self.verdicts({"pass": True}, {"pass": False}), 2)


class PromptTest(unittest.TestCase):
    def test_architect_schema_states_the_link_rule(self):
        schema = " ".join(rqgm.DOC_SCHEMA.split())
        self.assertIn("Every AC ID that appears anywhere in an ADR section", schema)
        self.assertIn("including alternatives and consequences", schema)
        self.assertIn("must also be listed under that ADR in links", schema)
        self.assertIn("next heading of the same or a higher level", schema)

    def test_assessment_prompt_requires_one_verbatim_excerpt(self):
        text = " ".join(rqgm.EVALUATE.split())
        self.assertIn('"evidence":"one contiguous excerpt copied verbatim from the ADR or spec"', text)
        self.assertIn("do not join passages with … or /, shorten, or paraphrase", text)
        self.assertNotIn("an exact excerpt", text)


if __name__ == "__main__":
    unittest.main()
