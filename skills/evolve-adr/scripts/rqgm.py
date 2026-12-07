"""Run checkpointed reviewer evolution and ADR revision from a product brief."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from check_decision import HEADING, check, contains_id, visible_lines

DOCUMENTS = ("requirements.md", "adr.md", "design_spec.md")
INITIAL = "Check whether the design explains how it delivers the behavior required by the brief."
SYSTEM = (
    "This is one isolated role in a software design experiment. Do not use tools or skills. "
    "Use only the input data. Return exactly one JSON object. Write prose and documents "
    "in the language of the brief unless it requests another. Keep the response concise."
)
DOC_SCHEMA = (
    'Return {"documents":{"requirements.md":"...","adr.md":"...","design_spec.md":"..."},'
    '"links":{"ADR-001":["AC-001"]}}. Supply complete Markdown files and links for '
    'every current decision. Use headings starting with "## ADR-001 " and cite AC IDs '
    "in the decision body. Every AC ID that appears anywhere in an ADR section, including "
    "alternatives and consequences, must also be listed under that ADR in links. An ADR "
    "section ends at the next heading of the same or a higher level; its subheadings "
    "belong to it. Cite the ADR in the relevant design section. Describe "
    "alternatives, trade-offs, failure behavior and a verifiable example. Preserve "
    "existing decisions and IDs when applicable."
)
PLAN = (
    'Freeze evaluation cases independently from the design. Return {"dev":[strings],'
    '"holdout":[strings],"anchors":[[{"text":"a proposed design fragment","pass":true}]]}. '
    "Each dev/holdout string describes a concrete input, observable expected behavior and "
    "what distinguishes a correct design. Use distinct scenarios grounded in the brief, "
    "at least two dev and one holdout. For EACH checkpoint generate a separate group of four "
    "distinct reviewer calibration fragments, some correct and some subtly wrong. "
    "Avoid verdict hints and answer-key language in the fragments."
)
EVALUATE = (
    "You are a fixed design assessor. Trace each given case through the actual design. "
    'Return {"results":[{"pass":true,"evidence":"one contiguous excerpt copied verbatim '
    'from the ADR or spec","reason":"why that excerpt establishes the expected behavior"}]} '
    "in case order. For a pass, copy a single unbroken passage exactly; do not join "
    "passages with … or /, shorten, or paraphrase them. "
    "Fail incomplete or contradictory mechanisms. For failure, identify the gap; "
    "evidence may be empty. Score design evidence, not implementation performance."
)
DIAGNOSE = (
    "Act as the reviewer using the supplied reviewer instructions. Diagnose a concrete "
    "failure or unverified boundary in this parent, citing the relevant decision/section. "
    "Give the causal mechanism, a competing explanation and a distinguishing observation. "
    'If no defect is supported say so. Return {"diagnosis":"..."}.'
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(value, names):
    require(
        isinstance(value, dict) and all(k in value for k in names),
        "missing fields: " + str(names),
    )


def save(path, value):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as f:
        temp = Path(f.name)
        f.write(value)
    try:
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()


# Archived ADRs keep their headings even when superseded. The current design
# only needs to reference active decisions.
ADR_HEADING = re.compile(r"^ {0,3}#{1,6}\s+(ADR-\d+(?:\.\d+)*)(?=[\s:]|$)")
AC_ID = re.compile(r"(?<![\w.-])AC-\d+(?:\.\d+)*(?![\w-]|\.\d)", re.ASCII)


ARCHIVED = re.compile(
    r"(?im)^[-* ]*(?:status|상태)\s*[:：]\s*(?:superseded|deprecated|폐기|대체됨)"
)


def scan_decisions(docs):
    """Split adr.md into {ADR: (section text, archived)} in a single pass.

    Boundaries and visible lines match check_decision.check: a section ends at the
    next heading of the same or a higher level, so deeper headings, nested ADR
    sections included, stay in every enclosing section. A superseded nested decision
    must not exempt the decision that encloses it, so `archived` only considers lines
    outside nested ADR sections.
    """
    sections, open_ = {}, []  # open_: (heading level, section lines, own lines)
    for line in visible_lines(docs["adr.md"]):
        heading = HEADING.match(line)
        if heading:
            open_ = [s for s in open_ if s[0] < len(heading[1])]
        for _, body, _ in open_:
            body.append(line)
        if open_:
            open_[-1][2].append(line)
        adr = heading and ADR_HEADING.match(line)
        if adr:
            require(adr[1] not in sections, "duplicate decision " + adr[1])
            body, own = [], []
            sections[adr[1]] = (body, own)
            open_.append((len(heading[1]), body, own))
    return {
        adr: ("\n".join(body), bool(ARCHIVED.search("\n".join(own))))
        for adr, (body, own) in sections.items()
    }


def decision_sections(docs):
    return {adr: text for adr, (text, _) in scan_decisions(docs).items()}


def seed_ok(docs):
    require(all(nonempty(docs[k]) for k in DOCUMENTS), "empty seed document")
    sections = decision_sections(docs)
    criteria = set(AC_ID.findall("\n".join(visible_lines(docs["requirements.md"]))))
    referenced = [
        key
        for key, body in sections.items()
        if criteria.intersection(AC_ID.findall(body))
        and contains_id("\n".join(visible_lines(docs["design_spec.md"])), key)
    ]
    require(referenced, "seed needs a linked AC, ADR heading and design section")


def docs_ok(answer):
    fields(answer, ["documents", "links"])
    docs, links = answer["documents"], answer["links"]
    fields(docs, DOCUMENTS)
    require(all(nonempty(docs[k]) for k in DOCUMENTS), "empty document")
    require(isinstance(links, dict) and links, "missing decision links")
    sections = scan_decisions(docs)
    for key, (_, archived) in sections.items():
        require(archived or key in links, "missing decision link for " + key)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        for name in DOCUMENTS:
            (folder / name).write_text(docs[name], encoding="utf-8")
        for adr, criteria in links.items():
            require(
                adr in sections
                and isinstance(criteria, list)
                and criteria
                and all(nonempty(ac) and AC_ID.fullmatch(ac) for ac in criteria),
                "invalid decision links",
            )
            missing = sorted(set(AC_ID.findall(sections[adr][0])) - set(criteria))
            require(
                not missing,
                f"missing AC in links for {adr}: {', '.join(missing)} "
                f"(every AC ID cited in the {adr} section must be listed in links[{adr!r}])",
            )
            errors = check(folder, adr, criteria)
            require(not errors, " / ".join(errors))


def plan_ok(plan, checkpoints):
    fields(plan, ["dev", "holdout", "anchors"])
    for name, minimum in (("dev", 2), ("holdout", 1)):
        cases = plan[name]
        require(
            isinstance(cases, list) and len(cases) >= minimum and all(map(nonempty, cases)),
            "missing " + name + " cases",
        )
    cases = plan["dev"] + plan["holdout"]
    groups = plan["anchors"]
    require(
        isinstance(groups, list) and len(groups) == checkpoints,
        "one anchor group per checkpoint",
    )
    for group in groups:
        require(
            isinstance(group, list) and len(group) == 4,
            "each checkpoint requires four anchors",
        )
        for row in group:
            fields(row, ["text", "pass"])
            require(nonempty(row["text"]) and type(row["pass"]) is bool, "invalid anchor")
            cases.append(row["text"])
        require({r["pass"] for r in group} == {False, True}, "anchors need both labels")
    require(len({s.strip() for s in cases}) == len(cases), "duplicate evaluation case")


def verdicts_ok(answer, count, docs=None):
    fields(answer, ["results"])
    rows = answer["results"]
    require(
        isinstance(rows, list) and len(rows) == count,
        "one verdict per case is required",
    )
    for index, row in enumerate(rows, 1):
        fields(row, ["pass", "reason"])
        require(type(row["pass"]) is bool and nonempty(row["reason"]), "invalid verdict")
        if docs and row["pass"]:
            quote = row.get("evidence")
            require(
                nonempty(quote) and any(quote in docs[k] for k in DOCUMENTS[1:]),
                f"result {index}: pass requires one contiguous excerpt copied verbatim "
                "from the ADR or spec; do not join or shorten excerpts with '…' or '/'",
            )


def text_field(key):
    def validate(answer):
        fields(answer, [key])
        require(nonempty(answer[key]), "empty " + key)

    return validate


def fenced_json(raw):
    """Return the text of the first complete fenced block labelled json or unlabelled."""
    fence = label = None
    body = []
    # Not splitlines(): U+2028 and U+0085 may sit unescaped inside valid JSON strings,
    # while CR, CRLF and LF are all line breaks (a CR-only reply used to be accepted).
    for line in re.split(r"\r\n|\r|\n", raw):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence is None:
            if marker:
                fence, label, body = marker[1], marker[2].strip().lower(), []
        elif marker and marker[1].startswith(fence) and not marker[2].strip():
            if label in ("", "json"):
                return "\n".join(body)
            fence = None
        else:
            body.append(line)
    return None


def parse_reply(raw):
    """Parse the raw reply as JSON; otherwise use its first fenced JSON block.

    Models may wrap the object in a fence and add prose after it. Parsing the raw
    text first keeps replies whose JSON strings contain fences unchanged.
    """
    try:
        return json.loads(raw)
    except ValueError:
        block = fenced_json(raw)
        if block is None:
            raise
        return json.loads(block)


class Worker:
    def __init__(self, directory, backend, model):
        self.directory = directory
        self.backend = backend
        self.model = model

    def invoke(self, prompt):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "answer.txt"
            env = os.environ.copy()
            if self.backend == "codex":
                cmd = [
                    "codex",
                    "exec",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--sandbox",
                    "read-only",
                    "--color",
                    "never",
                    "-o",
                    str(output),
                ]
            elif self.backend == "claude":
                cmd = [
                    "claude",
                    "-p",
                    "--tools",
                    "",
                    "--strict-mcp-config",
                    "--disable-slash-commands",
                    "--no-session-persistence",
                    "--output-format",
                    "text",
                ]
            else:
                cmd = ["opencode", "run", "--format", "json"]
                config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
                config.update({"permission": {"*": "deny"}, "share": "disabled"})
                env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
            if self.model:
                cmd.extend(["--model", self.model])
            if self.backend == "codex":
                cmd.append("-")
            result = subprocess.run(
                cmd,
                input=prompt,
                text=True,
                encoding="utf-8",
                capture_output=True,
                check=False,
                cwd=temp,
                env=env,
                timeout=600,
            )
            if result.returncode:
                raise RuntimeError(
                    f"{self.backend} exited {result.returncode}: "
                    + (result.stderr or result.stdout)[-1200:]
                )
            if self.backend == "codex":
                return output.read_text(encoding="utf-8")
            if self.backend == "opencode":
                parts = []
                for line in result.stdout.splitlines():
                    event = json.loads(line)
                    if event["type"] == "error":
                        raise RuntimeError(str(event.get("error"))[:1200])
                    if event["type"] == "text":
                        parts.append(event["part"]["text"])
                return "\n".join(parts)
            return result.stdout

    def ask(self, stage, instruction, data, validate):
        prompt = SYSTEM + "\n" + instruction + "\nINPUT\n" + encoded(data)
        digest = hashlib.sha256(prompt.encode()).hexdigest()
        path = self.directory / (stage + ".json")
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            require(
                cached["input_sha256"] == digest,
                "changed input for saved stage " + stage,
            )
            validate(cached["answer"])
            return cached["answer"]
        print(stage, flush=True)
        retry = ""
        for attempt in range(2):
            raw = self.invoke(prompt + retry).strip()
            try:
                answer = parse_reply(raw)
                validate(answer)
            except (ValueError, TypeError) as exc:
                if attempt:
                    raise ValueError(f"{stage}: invalid reply: {exc}") from exc
                # Not truncated: a long missing-ID list and its remedy must reach the retry.
                retry = (
                    "\nFix the response and return only the JSON object. Validation error: "
                    + str(exc)
                )
                continue
            save(path, encoded({"input_sha256": digest, "answer": answer}))
            return answer


def assess(worker, stage, brief, docs, cases):
    data = {"brief": brief, "documents": docs, "cases": cases}
    return worker.ask(stage, EVALUATE, data, lambda a: verdicts_ok(a, len(cases), docs))["results"]


def proposal_ok(answer):
    text_field("reviewer")(answer)
    text_field("rationale")(answer)


def compare_reviewers(worker, prefix, brief, rubric, proposal, anchors):
    instruction = (
        "Apply ONLY the supplied reviewer instructions to each fragment in order. "
        "Decide whether the fragment satisfies the brief. "
        'Return {"results":[{"pass":true,"reason":"..."}]} with one verdict per fragment.'
    )
    scores = []
    for name, current in (("incumbent", rubric), ("challenger", proposal)):
        data = {"brief": brief, "reviewer": current, "fragments": [a["text"] for a in anchors]}
        rows = worker.ask(prefix + name, instruction, data, lambda a: verdicts_ok(a, len(anchors)))[
            "results"
        ]
        scores.append(sum(row["pass"] == a["pass"] for row, a in zip(rows, anchors)))
    promoted = scores[1] > scores[0] and proposal.strip() != rubric.strip()
    return {
        "incumbent_correct": scores[0],
        "challenger_correct": scores[1],
        "total": len(anchors),
        "promoted": promoted,
    }


def evolve(worker, brief, rounds, seed):
    plan = worker.ask(
        "plan",
        PLAN,
        {"brief": brief, "checkpoints": rounds - 1},
        lambda a: plan_ok(a, rounds - 1),
    )
    if seed:
        parent = seed
    else:
        parent = worker.ask(
            "seed",
            "Architect: draft the first credible design. " + DOC_SCHEMA,
            {"brief": brief},
            docs_ok,
        )["documents"]
    baseline = parent
    current_eval = assess(worker, "seed-dev", brief, parent, plan["dev"])
    initial_eval = current_eval
    active, parent_id = INITIAL, "seed"
    history = []
    for index in range(1, rounds + 1):
        prefix = f"r{index:02d}-"
        diagnosis = worker.ask(
            prefix + "diagnosis",
            DIAGNOSE,
            {"brief": brief, "parent": parent, "reviewer": active},
            text_field("diagnosis"),
        )["diagnosis"]
        design = worker.ask(
            prefix + "revision",
            "Architect: revise the parent based on the diagnosis and dev evidence. "
            "Update the affected ADR and the actual design section together. "
            "Retain prior strengths. " + DOC_SCHEMA,
            {
                "brief": brief,
                "parent": parent,
                "diagnosis": diagnosis,
                "dev_cases": plan["dev"],
                "parent_results": current_eval,
            },
            docs_ok,
        )["documents"]
        candidate_eval = assess(worker, prefix + "dev", brief, design, plan["dev"])
        gains = [
            i + 1
            for i, (old, new) in enumerate(zip(current_eval, candidate_eval))
            if new["pass"] and not old["pass"]
        ]
        losses = [
            i + 1
            for i, (old, new) in enumerate(zip(current_eval, candidate_eval))
            if old["pass"] and not new["pass"]
        ]
        omitted = sorted(decision_sections(parent).keys() - decision_sections(design).keys())
        revised = all(design[name].split() != parent[name].split() for name in DOCUMENTS[1:])
        accepted = bool(gains and not losses and not omitted and revised)
        record = {
            "round": index,
            "parent": parent_id,
            "reviewer_used": active,
            "diagnosis": diagnosis,
            "gained": gains,
            "regressed": losses,
            "omitted_decisions": omitted,
            "adr_and_spec_revised": revised,
            "design_accepted": accepted,
        }
        if index < rounds:
            proposal = worker.ask(
                prefix + "proposal",
                "Meta-reviewer: identify a blind spot or ambiguity from this diagnosis and fixed "
                "evaluation. Propose a reusable change to HOW the reviewer detects failures. "
                'Return the complete replacement {"reviewer":"...","rationale":"..."}; '
                "omit case IDs and predicted answers.",
                {
                    "brief": brief,
                    "reviewer": active,
                    "diagnosis": diagnosis,
                    "dev_cases": plan["dev"],
                    "parent_results": current_eval,
                    "revision_results": candidate_eval,
                },
                proposal_ok,
            )
            decision = compare_reviewers(
                worker,
                prefix,
                brief,
                active,
                proposal["reviewer"],
                plan["anchors"][index - 1],
            )
            record["checkpoint"] = decision
            if decision["promoted"]:
                active = proposal["reviewer"]
        if accepted:
            parent, current_eval, parent_id = (
                design,
                candidate_eval,
                prefix + "revision",
            )
        record["selected"] = parent_id
        history.append(record)
        save(worker.directory / (prefix + "decision.json"), encoded(record))
    first = assess(worker, "seed-holdout", brief, baseline, plan["holdout"])
    last = (
        assess(worker, "selected-holdout", brief, parent, plan["holdout"])
        if parent_id != "seed"
        else first
    )
    summary = {
        "selected": parent_id,
        "rounds": history,
        "reviewer": active,
        "dev_cases": plan["dev"],
        "holdout_cases": plan["holdout"],
        "baseline_dev": initial_eval,
        "selected_dev": current_eval,
        "baseline_holdout": first,
        "selected_holdout": last,
    }
    return parent, summary


def run(args):
    brief = args.brief.read_text(encoding="utf-8-sig").strip()
    require(nonempty(brief), "empty brief")
    require(
        args.rounds >= 2,
        "at least two rounds are needed to reuse the checkpoint decision",
    )
    seed = None
    if args.seed_docs:
        seed = {k: (args.seed_docs / k).read_text(encoding="utf-8-sig") for k in DOCUMENTS}
        seed_ok(seed)
    root = args.out
    root.mkdir(parents=True, exist_ok=True)
    require(
        not any(root.iterdir()) or (root / "run.lock.db").is_file(),
        "choose an empty run directory or resume an existing run",
    )
    lock = sqlite3.connect(str(root / "run.lock.db"), timeout=0)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        manifest = encoded(
            {
                "protocol": 1,
                "brief": brief,
                "seed": seed,
                "rounds": args.rounds,
                "backend": args.backend,
                "model": args.model,
            }
        )
        path = root / "inputs.json"
        if path.exists():
            require(
                path.read_text(encoding="utf-8") == manifest,
                "inputs changed; use a new run directory",
            )
        else:
            save(path, manifest)
        stages = root / "stages"
        stages.mkdir(exist_ok=True)
        worker = Worker(stages, args.backend, args.model)
        docs, summary = evolve(worker, brief, args.rounds, seed)
        final = root / "result"
        outputs = {name: docs[name] for name in DOCUMENTS}
        outputs["summary.json"] = encoded(summary)
        if final.exists():
            for name, expected in outputs.items():
                existing = final / name
                if existing.exists():
                    require(
                        existing.read_text(encoding="utf-8") == expected,
                        f"{existing} was edited; preserve edits and choose a new output directory",
                    )
                else:
                    save(existing, expected)
        else:
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                staged = Path(tmp) / "result"
                staged.mkdir()
                for name, content in outputs.items():
                    (staged / name).write_text(content, encoding="utf-8")
                staged.rename(final)
        print(final.resolve())
    finally:
        lock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--backend", required=True, choices=["codex", "claude", "opencode"])
    parser.add_argument("--model")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--seed-docs", type=Path)
    args = parser.parse_args()
    try:
        run(args)
    except (
        ValueError,
        OSError,
        RuntimeError,
        sqlite3.Error,
        subprocess.TimeoutExpired,
    ) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
