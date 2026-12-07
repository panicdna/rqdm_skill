"""Check references from an acceptance criterion to one ADR and its design spec."""
import argparse
from pathlib import Path
import re

# A section ends at the next heading of the same or a higher level; rqgm shares this.
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+)")


def visible_lines(text):
    fence = None
    for line in text.splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence is not None:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
        else:
            yield line


def contains_id(text, identifier):
    return bool(re.search(r"(?<![\w.-])" + re.escape(identifier) + r"(?![\w-]|\.\d)", text, re.ASCII))


def check(folder, adr, criteria):
    def lines(name):
        return list(visible_lines((folder / name).read_text(encoding="utf-8-sig")))

    decisions = lines("adr.md")
    requirements = "\n".join(lines("requirements.md"))
    spec = "\n".join(lines("design_spec.md"))
    headings = [(i, len(m[1]), m[2]) for i, line in enumerate(decisions)
                if (m := HEADING.match(line))]
    entries = [(i, level) for i, level, title in headings if title.split(maxsplit=1)[0].rstrip(":") == adr]
    issues = []
    if len(entries) != 1:
        issues.append(f"adr.md: expected one heading starting with {adr}, found {len(entries)}")
    else:
        start, depth = entries[0]
        end = next((i for i, level, _ in headings if i > start and level <= depth), len(decisions))
        body = "\n".join(decisions[start + 1:end])
        for ac in criteria:
            if not contains_id(body, ac):
                issues.append(f"adr.md: {adr} does not reference {ac}")
    for ac in criteria:
        if not contains_id(requirements, ac):
            issues.append(f"requirements.md: missing {ac}")
    if not contains_id(spec, adr):
        issues.append(f"design_spec.md: missing {adr}")
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--adr", required=True)
    parser.add_argument("--ac", required=True, action="append")
    args = parser.parse_args()
    try:
        problems = check(args.folder, args.adr, args.ac)
    except (OSError, UnicodeError) as exc:
        parser.exit(2, f"{exc}\n")
    if problems:
        parser.exit(1, "\n".join(problems) + "\n")
    print(f"{', '.join(args.ac)} -> {args.adr} -> design_spec.md")


if __name__ == "__main__":
    main()
