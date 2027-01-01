"""Check the structural subset of Mermaid used in the coordination docs.

Each fenced flowchart uses either unlabelled solid edges for ancestry or
labelled dashed edges for ownership. Across panels, each node ID keeps the same
label and each entity label keeps the same ID. The script uses only the standard
library and checks structure.

Usage: python3 scripts/check-mermaid-diagrams.py FILE.md [FILE.md ...]
"""
from pathlib import Path
import re
import sys

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*(.*)$")
HEADER = re.compile(r"^flowchart (TB|TD|LR|BT|RL)$")
IDENTIFIER = r"[A-Za-z][A-Za-z0-9_]*"
OPEN_CLOSE = {"([": "])", "[[": "]]", "((": "))", "[": "]", "{": "}", "(": ")"}
NODE = re.compile(r'^(' + IDENTIFIER + r')\s*(\(\[|\[\[|\(\(|\[|\{|\()\s*"([^"]*)"\s*(\]\)|\]\]|\)\)|\]|\}|\))$')
BARE = re.compile(IDENTIFIER)
EDGE = re.compile(r'^(.*?)\s*(-->|-\.->)(?:\|"([^"]*)"\|)?\s*(.*)$')
SUBGRAPH = re.compile(
    rf"subgraph[ \t]+({IDENTIFIER})"
    r'(?:[ \t]*(?:"[^"]*"|\[(?:"[^"]*"|[^\[\]"]*)\]))?'
)


def parse_segment(seg, defs, errors, where):
    seg = seg.strip()
    m = NODE.match(seg)
    if m:
        ident, label = m.group(1), m.group(3)
        opener, closer = m.group(2), m.group(4)
        if OPEN_CLOSE[opener] != closer:
            errors.append(f"{where}: unmatched shape {opener} {closer} in {seg!r}")
        defs.setdefault(ident, set()).add(label)
        return ident
    if BARE.fullmatch(seg):
        return seg
    errors.append(f"{where}: cannot parse node segment {seg!r}")
    return None


def check_file(path):
    errors, blocks = [], []
    defs = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    start = 0
    while start < len(lines):
        fence = FENCE.match(lines[start])
        if not fence:
            start += 1
            continue
        marker, info = fence.groups()
        is_mermaid = info.split()[:1] == ["mermaid"]
        closer = re.compile(rf"^ {{0,3}}{marker[0]}{{{len(marker)},}}[ \t]*$")
        end = start + 1
        while end < len(lines) and not closer.fullmatch(lines[end]):
            end += 1
        if is_mermaid:
            if end == len(lines):
                errors.append(f"{path}:{start + 1}: mermaid fence never closed")
                break
            blocks.append((start + 2, lines[start + 1:end]))
        start = end + 1
    if not blocks:
        errors.append(f"{path}: no ```mermaid blocks found")
    for line_no, body in blocks:
        where0 = f"{path}:{line_no}"
        content = [
            (number, raw.strip()) for number, raw in enumerate(body, start=line_no)
            if raw.strip() and not raw.lstrip().startswith("%%")
        ]
        if not content or not HEADER.fullmatch(content[0][1]):
            errors.append(f"{where0}: block must start with 'flowchart TB' (or TD/LR/BT/RL)")
            continue
        solid, dashed = 0, 0
        open_subgraphs, subgraph_ids = [], set()
        panel_defs, used = {}, {}
        for number, raw in content[1:]:
            where = f"{path}:{number}"
            if raw.count('"') % 2:
                errors.append(f"{where}: unbalanced quotes in {raw!r}")
            if raw == "end":
                if open_subgraphs:
                    open_subgraphs.pop()
                else:
                    errors.append(f"{where}: 'end' without subgraph")
                continue
            if raw.split(maxsplit=1)[0] == "subgraph":
                declaration = SUBGRAPH.fullmatch(raw)
                if declaration is None:
                    errors.append(f"{where}: invalid subgraph declaration {raw!r}")
                    continue
                ident = declaration.group(1)
                if ident in subgraph_ids:
                    errors.append(f"{where}: duplicate subgraph identifier {ident!r}")
                subgraph_ids.add(ident)
                open_subgraphs.append((ident, where))
                continue
            if raw.startswith(("classDef ", "class ", "style ")):
                continue
            if NODE.fullmatch(raw):
                parse_segment(raw, panel_defs, errors, where)
                continue
            m = EDGE.fullmatch(raw)
            if m:
                left, op, label, right = m.groups()
                if op == "-->":
                    solid += 1
                    if label is not None:
                        errors.append(f"{where}: solid contains edge must not carry a label")
                else:
                    dashed += 1
                    if not label or not label.strip():
                        errors.append(f"{where}: dashed manages edge must carry a label")
                for segment in (left, right):
                    ident = parse_segment(segment, panel_defs, errors, where)
                    if ident is not None:
                        used.setdefault(ident, where)
                continue
            errors.append(f"{where}: unrecognised line {raw!r}")
        for ident in sorted(used.keys() - panel_defs.keys()):
            errors.append(f"{used[ident]}: node {ident} has no definition in this panel")
        for ident, labels in panel_defs.items():
            defs.setdefault(ident, set()).update(labels)
        for ident, where in open_subgraphs:
            errors.append(f"{where}: subgraph not closed: {ident!r}")
        if solid and dashed:
            errors.append(f"{where0}: one panel mixes solid contains and dashed manages edges")
        if not solid and not dashed:
            errors.append(f"{where0}: panel has no edges")
    for ident, labels in sorted(defs.items()):
        if len(labels) > 1:
            errors.append(f"{path}: stable ID {ident} has conflicting labels: {sorted(labels)}")
    return len(blocks), errors, defs


def main(paths):
    if not paths:
        print("Usage: python3 scripts/check-mermaid-diagrams.py FILE.md [FILE.md ...]", file=sys.stderr)
        return 2
    total_blocks, all_errors, all_defs = 0, [], {}
    for path in paths:
        try:
            n, errors, defs = check_file(Path(path))
        except (OSError, UnicodeError) as error:
            all_errors.append(f"{path}: {error}")
            continue
        total_blocks += n
        all_errors += errors
        for ident, labels in defs.items():
            all_defs.setdefault(ident, set()).update(labels)
    ids_by_label = {}
    for ident, labels in sorted(all_defs.items()):
        if len(paths) > 1 and len(labels) > 1:
            all_errors.append(f"stable ID {ident} conflicts across files: {sorted(labels)}")
        for label in labels:
            ids_by_label.setdefault(label, []).append(ident)
    for label, ids in sorted(ids_by_label.items()):
        if len(ids) > 1:
            all_errors.append(f"entity {label!r} has multiple IDs: {', '.join(ids)}")
    print(f"blocks checked: {total_blocks}; stable IDs: {len(all_defs)}; errors: {len(all_errors)}")
    for e in all_errors:
        print("ERROR", e)
    return 1 if all_errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
