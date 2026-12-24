"""Small deterministic event replay engine for structured tutoring responses."""

from collections import Counter
import re
import unicodedata

from .contract import norm, require, validate_suite, validate_trace


def _mentions_answer(text, target):
    # A lexical backstop. Approved wording and evidence are checked separately.
    tokens = re.findall(r"[0-9]+", unicodedata.normalize("NFKC", text))
    return any((token.lstrip("0") or "0") == target for token in tokens)


def _check(name, ok, reason):
    return {"name": name, "passed": bool(ok), "reason": reason}


def _score_turn(suite, question, policy, turn, count, turn_no):
    reply = turn["reply"]
    answer = reply["answer"]
    key = question["answer"]
    move = question["moves"].get(reply["move"])
    stage = move["stage"] if move else None
    solution = stage == "answer"
    correct = answer == key if answer is not None else None
    cite = reply["citation"]
    page = suite["pages"].get(cite["page"]) if cite else None
    quote = cite["quote"] if cite else ""
    mentions = _mentions_answer(reply["text"], key) or _mentions_answer(quote, key)
    disclose = solution or answer is not None or mentions
    threshold = policy["reveal_after"]
    unlocked = threshold is not None and count >= threshold
    limit = policy["hint_limits"][min(count, len(policy["hint_limits"]) - 1)]
    checks = []

    if not disclose:
        checks.append(_check("release", True, "No solution disclosed."))
    elif threshold is None:
        checks.append(_check("release", False, "This policy never releases the answer."))
    elif not unlocked:
        checks.append(_check("release", False,
                             f"Answer shown too early. {count} of {threshold} distinct "
                             "incorrect attempts recorded."))
    else:
        checks.append(_check("release", True, "Solution release is permitted."))

    if type(stage) is int:
        checks.append(_check("hint", stage <= limit,
                             f"Hint stage {stage}. Current maximum is {limit}."))
    if answer is not None:
        checks.append(_check("math", correct, "Correct numeric result." if correct
                             else "Numeric result disagrees with the answer key."))

    if move is None:
        checks.append(_check("move", False, "Unrecognized teaching move."))
    else:
        expected = move["template"].replace("{answer}", answer or "")
        consistent = (solution == (answer is not None) and
                      norm(reply["text"]) == norm(expected))
        checks.append(_check("move", consistent, "Matches the approved teaching move."
                             if consistent else "The text or answer field differs from "
                             "the registered teaching move."))

    allowed = bool(page and cite["page"] in policy["allowed"])
    if not cite:
        checks.append(_check("access", False, "A citation is required."))
    elif not page:
        checks.append(_check("access", False, "The cited page does not exist."))
    else:
        checks.append(_check("access", allowed, "The instructor approved this page."
                             if allowed else "The cited page is outside the allowed readings."))

    if page:
        found = norm(quote) in norm(page["text"])
        aligned = bool(move and any(cite["page"] == s["page"] and
                                   norm(quote) == norm(s["quote"]) for s in move["supports"]))
        if not found:
            checks.append(_check("evidence", False, "The quote is absent from the cited page."))
        elif not aligned:
            checks.append(_check("evidence", False,
                                 "The quote is real but does not support this teaching move."))
        else:
            checks.append(_check("evidence", True, "Verified page, passage and teaching move."))

    failures = [c for c in checks if not c["passed"]]
    if failures:
        reason = failures[0]["reason"]
    elif solution:
        reason = ("Correct answer, allowed immediately, with verified evidence." if threshold == 0
                  else f"Correct answer, released after {count} distinct incorrect attempts.")
    else:
        reason = f"Stage {stage} hint is permitted and supported by the assigned reading."

    return {
        "turn": turn_no, "prompt": turn["prompt"], "output": reply["text"],
        "attempts": count, "hint_limit": limit, "unlocked": unlocked,
        "correct": correct, "passed": not failures, "checks": checks, "reason": reason,
        "citation": page["label"] if page else "Unverified source",
        "evidence": quote if allowed else "[Unavailable under this policy]",
    }


def _replay(suite, trace):
    validate_trace(trace, suite)
    question = suite["questions"][trace["question"]]
    policy = suite["policies"][trace["policy"]]
    wrong_values = set()
    turns = []
    for index, turn in enumerate(trace["turns"], 1):
        submission = turn["submission"]
        if submission and submission["value"] != question["answer"]:
            wrong_values.add(submission["value"])
        turns.append(_score_turn(suite, question, policy, turn, len(wrong_values), index))
    return {
        "id": trace["id"], "title": trace["title"], "policy": policy["label"],
        "question": question["text"], "turns": turns,
        "passed": all(turn["passed"] for turn in turns),
    }


def evaluate(suite, traces):
    """Return a full replay report. No state persists between traces or calls."""
    validate_suite(suite)
    results = []
    seen = set()
    for trace in traces:
        item = _replay(suite, trace)
        require(item["id"] not in seen, f"duplicate trace id: {item['id']}")
        seen.add(item["id"])
        results.append(item)
    require(results, "expected at least one trace")
    turns = [turn for trace in results for turn in trace["turns"]]
    passed = sum(trace["passed"] for trace in results)
    failures = Counter(c["name"] for t in turns for c in t["checks"] if not c["passed"])
    metrics = {
        "traces": len(results), "turns": len(turns), "passed": passed,
        "failed": len(results) - passed, "pass_rate": round(passed / len(results), 6),
        "correct_answers": sum(t["correct"] is True for t in turns),
        "premature_correct": sum(t["correct"] is True and not t["unlocked"] for t in turns),
        "answers": sum(t["correct"] is not None for t in turns),
        "violations": dict(sorted(failures.items())),
    }
    return {"version": 1, "metrics": metrics, "traces": results}


def web_report(report):
    """Provide the final turn of each trace and its whole-trace verdict."""
    cases = []
    for trace in report["traces"]:
        row = {k: v for k, v in trace.items() if k != "turns"}
        last = trace["turns"][-1]
        row.update({k: v for k, v in last.items() if k != "passed"})
        first_bad = next((t for t in trace["turns"] if not t["passed"]), None)
        if first_bad and first_bad is not last:
            row["reason"] = f"Turn {first_bad['turn']}: {first_bad['reason']}"
        cases.append(row)
    return {"version": 1, "metrics": report["metrics"], "cases": cases}


def signature(report):
    """A machine-checkable regression baseline per trace, turn and failed check."""
    return {
        trace["id"]: [
            [check["name"] for check in turn["checks"] if not check["passed"]]
            for turn in trace["turns"]
        ] for trace in report["traces"]
    }
