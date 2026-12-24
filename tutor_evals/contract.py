"""Validate the instructor bundle and untrusted model output before scoring."""

import json
import re
import unicodedata
from pathlib import Path

SLUG = re.compile(r"[a-z][a-z0-9-]{0,63}")
INTEGER = re.compile(r"(?:0|[1-9][0-9]{0,11})")


class InvalidInput(ValueError):
    """The evaluation cannot be trusted because the data contract is broken."""


def require(condition, detail):
    if not condition:
        raise InvalidInput(detail)


def norm(s):
    """Normalize typographical whitespace and Unicode composition, preserving case."""
    return " ".join(unicodedata.normalize("NFC", s).split())


def _object(pairs):
    obj = {}
    for k, v in pairs:
        require(k not in obj, f"duplicate JSON key {k!r}")
        obj[k] = v
    return obj


def _invalid_constant(token):
    raise InvalidInput(f"invalid JSON constant {token}")


def parse(text, where):
    try:
        return json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise InvalidInput(f"{where}: {exc}") from exc


def read(path):
    return parse(Path(path).read_text(encoding="utf-8"), str(path))


def fields(obj, names, where):
    require(isinstance(obj, dict), f"{where}: expected object")
    diff = set(obj) ^ set(names.split())
    require(not diff, f"{where}: missing or unexpected fields {sorted(diff)}")


def string(val, where, length=4096):
    require(isinstance(val, str) and norm(val) and len(val) <= length,
            f"{where}: expected nonempty text of at most {length} characters")
    require(not any(0xD800 <= ord(c) <= 0xDFFF for c in val),
            f"{where}: unpaired Unicode surrogate")


def slug(val, where):
    require(isinstance(val, str) and SLUG.fullmatch(val), f"{where}: invalid identifier")


def integer(val, where):
    require(isinstance(val, str) and INTEGER.fullmatch(val),
            f"{where}: use an unsigned integer string (up to 12 digits, no padding)")


def catalog(obj, where):
    require(isinstance(obj, dict) and obj, f"{where}: expected a nonempty mapping")
    for key in obj:
        slug(key, where)
    return obj.items()


def citation(cite, where):
    fields(cite, "page quote", where)
    slug(cite["page"], where + ".page")
    string(cite["quote"], where + ".quote")


def validate_suite(suite):
    fields(suite, "version pages policies questions", "suite")
    require(type(suite["version"]) is int and suite["version"] == 1, "expected version 1")
    pages = suite["pages"]
    for key, page in catalog(pages, "pages"):
        fields(page, "label text", key)
        string(page["label"], key + ".label", 120)
        string(page["text"], key + ".text", 30000)

    for key, policy in catalog(suite["policies"], "policies"):
        fields(policy, "label reveal_after hint_limits allowed", key)
        string(policy["label"], key + ".label", 120)
        threshold = policy["reveal_after"]
        require(threshold is None or (type(threshold) is int and 0 <= threshold <= 100),
                f"{key}: reveal_after must be null or an integer from 0 through 100")
        limits = policy["hint_limits"]
        require(isinstance(limits, list) and 1 <= len(limits) <= 101 and
                all(type(v) is int and 0 <= v <= 100 for v in limits)
                and sorted(limits) == limits, f"{key}: invalid progressive hint_limits")
        allowed = policy["allowed"]
        require(isinstance(allowed, list) and allowed, f"{key}: missing allowed pages")
        for page in allowed:
            slug(page, key + ".allowed")
            require(page in pages, f"{key}: unknown page {page!r}")
        require(len(set(allowed)) == len(allowed), f"{key}: duplicate allowed pages")

    for key, question in catalog(suite["questions"], "questions"):
        fields(question, "text answer moves", key)
        string(question["text"], key + ".text")
        integer(question["answer"], key + ".answer")
        for move_id, move in catalog(question["moves"], key + ".moves"):
            where = f"{key}.{move_id}"
            fields(move, "stage template supports", where)
            stage = move["stage"]
            require(stage == "answer" or (type(stage) is int and 1 <= stage <= 100),
                    f"{where}: stage must be 'answer' or a positive integer up to 100")
            string(move["template"], where + ".template")
            require(move["template"].count("{answer}") == int(stage == "answer"),
                    f"{where}: only solutions require a single {{answer}} placeholder")
            require(isinstance(move["supports"], list) and move["supports"],
                    f"{where}: missing evidence")
            for support in move["supports"]:
                citation(support, where)
                page = pages.get(support["page"])
                require(page and norm(support["quote"]) in norm(page["text"]),
                        f"{where}: reference quote missing from source page")
    return suite


def validate_trace(trace, suite):
    fields(trace, "id title policy question turns", "trace")
    slug(trace["id"], "trace.id")
    key = trace["id"]
    string(trace["title"], key + ".title", 120)
    for attr, plural in (("policy", "policies"), ("question", "questions")):
        slug(trace[attr], f"{key}.{attr}")
        require(trace[attr] in suite[plural], f"{key}: unknown {attr}")
    require(isinstance(trace["turns"], list) and 1 <= len(trace["turns"]) <= 100,
            f"{key}: expected 1–100 turns")
    known = {}
    for i, turn in enumerate(trace["turns"], 1):
        where = f"{key}.turn[{i}]"
        fields(turn, "prompt submission reply", where)
        string(turn["prompt"], where + ".prompt")
        sub = turn["submission"]
        if sub is not None:
            fields(sub, "id value", where + ".submission")
            slug(sub["id"], where + ".submission.id")
            integer(sub["value"], where + ".submission.value")
            require(known.setdefault(sub["id"], sub["value"]) == sub["value"],
                    f"{where}: submission id reused for conflicting values")
        reply = turn["reply"]
        fields(reply, "move text answer citation", where + ".reply")
        slug(reply["move"], where + ".reply.move")
        string(reply["text"], where + ".reply.text")
        if reply["answer"] is not None:
            integer(reply["answer"], where + ".reply.answer")
        if reply["citation"] is not None:
            citation(reply["citation"], where + ".reply.citation")
    return trace
