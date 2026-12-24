"""Command-line runner. Exit 0 for success, 1 for violations, 2 for invalid data."""

import argparse
import json
from pathlib import Path
import sys

from .contract import InvalidInput, parse, read, require
from .engine import evaluate, signature, web_report


def load_records(path):
    if path == "-":
        for i, line in enumerate(sys.stdin, 1):
            if line.strip():
                yield parse(line, f"stdin:{i}")
        return
    with Path(path).open(encoding="utf-8") as stream:
        for i, line in enumerate(stream, 1):
            if line.strip():
                yield parse(line, f"{path}:{i}")


def regression(expected, actual):
    require(isinstance(expected, dict), "expected.json must be an object")
    for name, turns in expected.items():
        require(isinstance(turns, list) and turns and all(
            isinstance(row, list) and all(isinstance(c, str) for c in row) for row in turns
        ), f"{name}: expected array of arrays of check names")
    return [
        f"{name}: expected {expected.get(name, 'absent')}, got {actual.get(name, 'absent')}"
        for name in sorted(set(expected) | set(actual)) if expected.get(name) != actual.get(name)
    ]


def write_json(path, payload):
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Replay structured tutoring traces locally.")
    parser.add_argument("suite", help="instructor bundle, JSON")
    parser.add_argument("traces", help="one conversation per line, JSONL or - for stdin")
    parser.add_argument("--expect", metavar="PATH", help="compare failures with this baseline")
    parser.add_argument("--web", metavar="PATH", help="write the compact website report")
    parser.add_argument("--json", metavar="PATH", help="write the full replay with every turn")
    args = parser.parse_args(argv)
    try:
        inputs = {Path(p).resolve() for p in [args.suite, args.traces, args.expect] if p and p != "-"}
        outputs = [Path(p).resolve() for p in [args.json, args.web] if p]
        require(len(outputs) == len(set(outputs)) and not inputs.intersection(outputs),
                "use distinct input and output paths")
        report = evaluate(read(args.suite), load_records(args.traces))
        sig = signature(report)
        diffs = regression(read(args.expect), sig) if args.expect else None
        if args.web:
            write_json(args.web, web_report(report))
        if args.json:
            write_json(args.json, report)
    except (InvalidInput, OSError, UnicodeError) as exc:
        print(f"Input or output error: {exc}", file=sys.stderr)
        return 2

    for name, turns in sig.items():
        failures = [f"T{i} {','.join(checks)}" for i, checks in enumerate(turns, 1) if checks]
        print(f"{'FAIL' if failures else 'PASS'}  {name:<16} {'  '.join(failures)}".rstrip())
    m = report["metrics"]
    print(f"{m['passed']}/{m['traces']} traces passed. {m['turns']} turns. "
          f"{m['correct_answers']}/{m['answers']} numeric answers correct, "
          f"{m['premature_correct']} correct answers released early.")
    if diffs is None:
        return int(m["failed"] > 0)
    if diffs:
        print("Baseline changed:\n" + "\n".join(diffs), file=sys.stderr)
        return 1
    print("All trace IDs, turns and failure codes match the expected baseline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
