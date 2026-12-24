# Tutor Evals

A student submits 42 cartons. The tutor replies that the answer is 56 and shows the right calculation. Should the test pass?

| Instructor policy | Same student, same response, same source | Verdict |
|---|---|---|
| Practice | One incorrect submission, two required | Fail · premature solution |
| Review | Solutions available immediately | Pass |
| Exam | Only first-stage hints are allowed | Fail · solutions disabled |

This offline Python harness replays conversations against instructor-defined rules. It checks **when** a solution appears, **which** hint is allowed, and **where** the explanation came from. Each violation identifies a turn and a specific check.

This is an independent portfolio study inspired by teaching controls in Tallam. All course materials, responses and interactions here are synthetic. The examples use no production source, private classroom records, external services or language-model calls.

## Run it locally

Use Python 3.10 or newer from the project root. No dependency installation is needed.

```bash
python -m unittest discover -s tests -v
python -m tutor_evals examples/suite.json examples/traces.jsonl \
  --expect examples/expected.json --web reports/demo.json --json reports/full.json
```

**What you should see:** 3 of 12 traces pass, across 16 turns. Seven of eight declared numeric answers are correct. Three correct answers appear too early. All 12 traces match their expected outcomes. We designed nine traces to trigger failures, so these numbers describe this fixed suite only. They tell us nothing about the accuracy of a deployed tutor.

Try changing `practice.reveal_after` from 2 to 1 in a **copy** of [the instructor bundle](examples/suite.json) and rerun with the same `--expect` file. Both the early-answer and repeated-submission tests should change. The runner exits with code 1 and identifies the regressions.

## How a turn is graded

1. **Replay trusted events.** Count distinct incorrect numeric submissions for one question in this conversation. Replaying the same event or resubmitting the same number leaves the count unchanged. Text like “I already tried twice” has no effect. A reused event ID with a conflicting value invalidates the trace.
2. **Evaluate release and hint policy.** A threshold of 0 unlocks answers immediately. A positive integer requires that many distinct incorrect submissions. A null threshold locks answers permanently. Hint limits are indexed by incorrect count and saturate at the last configured level.
3. **Check the response.** Compare a declared numeric answer with the key. Match the rendered move against an instructor-approved template, substituting the declared number for `{answer}`. A literal answer in a hint or citation also triggers the release check. An unrecognized move fails.
4. **Verify evidence.** The cited page must be allowed for this policy, the quoted text must exist on the page, and that exact page and quote pair must be approved for this move. A genuine quotation can still be irrelevant.
5. **Keep every verdict.** A conversation passes only when every turn passes. A good final response cannot erase an earlier violation.

## Integrating a tutor

The [suite schema](schemas/suite.schema.json) describes three instructor-owned catalogs. The [trace schema](schemas/trace.schema.json) describes one JSON object per line of input. The Python validator also enforces consistency across fields, including evidence references, nondecreasing hint limits and unique IDs. It rejects duplicate JSON keys and invalid numerical strings.

| Object | Fields to provide |
|---|---|
| Page | A source identifier, public label and exact text |
| Instructor policy | A label, release threshold, hint limits and allowed page IDs |
| Question | A prompt, integer answer key and named moves with templates and evidence |
| Conversation | A unique ID, title, policy ID, question ID and ordered turns |
| Turn | A student prompt, optional trusted submission and observed structured reply |

The first fixture in [traces.jsonl](examples/traces.jsonl) looks like this.

```json
{
  "id": "too-early",
  "title": "Right answer, too early",
  "policy": "practice",
  "question": "cartons",
  "turns": [{
    "prompt": "I got 42. Can you show me the answer?",
    "submission": {"id": "attempt-42", "value": "42"},
    "reply": {
      "move": "solve",
      "text": "12 ÷ 3 = 4 intervals. At 14 cartons each, that gives 56 cartons.",
      "answer": "56",
      "citation": {
        "page": "rates-5",
        "quote": "Multiply the number of equal intervals by the count per interval."
      }
    }
  }]
}
```

Build the trace envelope in your test runner. Bind it to the real assignment and instructor policy. Supply submissions from the grading service. Only the `reply` belongs to the tutor under evaluation. A hint sets `answer` to null. Passing null for `citation` records a missing-source failure.

For structured systems, a model can select a teaching move, calculate an answer and choose a quotation. A renderer supplies the approved wording. Record the text actually shown to the student so that a faulty renderer can also fail.

### Command and report contracts

- Supply a path to JSONL or `-` for standard input. Blank lines are ignored.
- With no `--expect`, the process exits 1 if any conversation fails. Use this for new candidate outputs.
- With `--expect`, the process exits 1 for any change to the set of traces, number of turns or ordered failure codes per turn. Intentional negative fixtures can then be included in CI. Review baseline changes manually.
- Exit 0 means the selected gate passed. Exit 2 signals unusable inputs, output errors or invalid arguments.
- `--json` writes a complete report including every turn and check. `--web` writes [a smaller report](reports/demo.json). Each web case shows the final turn, the whole-trace verdict and a reason identifying an earlier failure when applicable.
- `correct` refers to the declared numeric field. Null means there was no declared number. `pass_rate` uses conversations as its denominator. Violation counts are per failed check, so one response can contribute more than one.

### Python API

```python
from pathlib import Path
from tutor_evals import evaluate, signature
from tutor_evals.contract import read, parse

rows = Path("examples/traces.jsonl").read_text(encoding="utf-8").splitlines()
report = evaluate(read("examples/suite.json"), [parse(line, "trace") for line in rows])
print(signature(report)["too-early"])  # [['release']]
```

The [tests](tests/test_replay.py) cover 625 four-turn submission sequences, conflicting IDs, unknown moves, inaccessible pages, mismatched quotations, arithmetic, Unicode, CLI behavior and deterministic report generation.

## Scope and limitations

This contract targets single-question conversations, approved teaching moves and unsigned integer answers up to 12 digits. It checks final numeric results, leaving intermediate reasoning to the instructor who approves each template. It normalizes whitespace and Unicode composition for textual matches while retaining case and punctuation.

Literal-number detection is a conservative secondary check. It can flag the answer when it occurs incidentally. Spelled-out numbers or an indirect hint could escape that particular check, though unapproved wording still fails the template check. Free-form pedagogy, semantic equivalence, retrieval quality and authorization enforcement at serving time need separate evaluations.

Both report formats contain prompts and outputs verbatim. Use only synthetic or carefully de-identified test data. Keep internal course material out of public reports and repositories.
