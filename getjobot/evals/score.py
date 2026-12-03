"""Pass or fail for one question: were the tool calls the expected ones? Standard library only.

The rules are written in cases.toml. Code decides, no model: the same calls always give the same mark.
"""

import tomllib
from pathlib import Path
from typing import Any, TypedDict

CASES_FILE = Path(__file__).parent / "cases.toml"
CASE_KEYS = {"id", "question", "accept", "read"}
CALL_KEYS = {"tool", "args", "repeat"}
BOUNDS = {"min", "max"}


class Call(TypedDict):
    """One tool call the model made. `rejected`: the server answered it with an error."""
    tool: str
    args: dict[str, Any]
    rejected: bool


def load_cases(path: Path = CASES_FILE) -> list[dict[str, Any]]:
    with path.open("rb") as f:
        return tomllib.load(f).get("case", [])


def with_defaults(args: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """The arguments as the server uses them: the model's own, and the schema's defaults for the rest."""
    defaults = {name: rule["default"] for name, rule in schema.get("properties", {}).items() if "default" in rule}
    return {**defaults, **args}


def value_fits(expected: Any, value: Any) -> bool:
    """An exact value, or one within {min = ..., max = ...}."""
    if not isinstance(expected, dict):
        return value == expected
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return expected.get("min", value) <= value <= expected.get("max", value)


def call_fits(expected: dict[str, Any], call: Call, schemas: dict[str, dict[str, Any]]) -> bool:
    if call["tool"] != expected["tool"]:
        return False
    args = with_defaults(call["args"], schemas.get(call["tool"], {}))
    return all(name in args and value_fits(rule, args[name]) for name, rule in expected.get("args", {}).items())


def set_fits(expected: list[dict[str, Any]], calls: list[Call], schemas: dict[str, dict[str, Any]]) -> bool:
    """True when each call is used up by one expected call, in any order, and none is missing or left over."""
    single = [e for e in expected if not e.get("repeat")]
    repeated = [e for e in expected if e.get("repeat")]
    if single:
        first, rest = single[0], single[1:] + repeated
        return any(call_fits(first, call, schemas) and set_fits(rest, calls[:i] + calls[i + 1:], schemas)
                   for i, call in enumerate(calls))
    if repeated:
        return bool(calls) and all(call_fits(repeated[0], call, schemas) for call in calls)
    return not calls


def mark(case: dict[str, Any], calls: list[Call], schemas: dict[str, dict[str, Any]]) -> str | None:
    """None when the calls pass, else why they do not. `schemas`: each tool's input schema, by name."""
    rejected = [call["tool"] for call in calls if call["rejected"]]
    if rejected:
        return f"rejected call: {', '.join(rejected)}"
    if any(set_fits(expected, calls, schemas) for expected in case["accept"]):
        return None
    if not calls:
        return "no tool call"
    return "called: " + "; ".join(describe(call) for call in calls)


def describe(call: Call) -> str:
    return f"{call['tool']}({', '.join(f'{name}={value!r}' for name, value in call['args'].items())})"


def case_problems(cases: list[dict[str, Any]], schemas: dict[str, dict[str, Any]]) -> list[str]:
    """What is wrong with the cases file, one line each; empty when it is fine."""
    problems = [] if cases else ["there are no cases"]
    seen = set()
    for number, case in enumerate(cases, 1):
        name = case.get("id") or f"case {number}"
        problems += [f"{name}: the id is used twice"] if name in seen else []
        seen.add(name)
        problems += [f"{name}: {text}" for text in _one_case(case, schemas)]
    return problems


def _one_case(case: dict[str, Any], schemas: dict[str, dict[str, Any]]) -> list[str]:
    problems = [f"unknown key {key}" for key in sorted(case.keys() - CASE_KEYS)]
    for key in ("id", "question"):
        if not isinstance(case.get(key), str) or not case[key].strip():
            problems.append(f"{key} is missing")
    accept = case.get("accept")
    if not isinstance(accept, list) or not accept or not all(isinstance(expected, list) for expected in accept):
        return [*problems, "accept must be a list of sets, such as [[{tool = \"new_offers\"}]]"]
    for expected in accept:
        if sum(bool(call.get("repeat")) for call in expected if isinstance(call, dict)) > 1:
            problems.append("at most one repeat in a set")
        for call in expected:
            problems += _one_call(call, schemas)
    return problems


def _one_call(call: Any, schemas: dict[str, dict[str, Any]]) -> list[str]:
    if not isinstance(call, dict) or call.get("tool") not in schemas:
        return [f"unknown tool: {call.get('tool') if isinstance(call, dict) else call}"]
    problems = [f"unknown key {key} in a call" for key in sorted(call.keys() - CALL_KEYS)]
    if not isinstance(call.get("repeat", False), bool):
        problems.append("repeat must be true or false")
    args = call.get("args", {})
    if not isinstance(args, dict):
        return [*problems, "args must be a table, such as {min_score = 8}"]
    rules = schemas[call["tool"]].get("properties", {})
    for name, expected in args.items():
        if name not in rules:
            problems.append(f"{call['tool']} has no argument {name}")
        else:
            problems += [f"{name}: {text}" for text in _one_value(expected, rules[name])]
    return problems


def _one_value(expected: Any, rule: dict[str, Any]) -> list[str]:
    """Whether the server could ever accept such a value."""
    if isinstance(expected, dict):
        if rule.get("type") != "integer" or not expected or expected.keys() - BOUNDS:
            return ["use {min = ..., max = ...} with a number"]
        values = list(expected.values())
    else:
        values = [expected]
    if "enum" in rule and expected not in rule["enum"]:
        return [f"{expected!r} is not one of {', '.join(rule['enum'])}"]
    if rule.get("type") == "integer":
        for value in values:
            if isinstance(value, bool) or not isinstance(value, int):
                return [f"{value!r} is not a whole number"]
            if not rule.get("minimum", value) <= value <= rule.get("maximum", value):
                return [f"{value} is outside {rule['minimum']} to {rule['maximum']}"]
    if isinstance(expected, dict) and len(expected) == 2 and expected["min"] > expected["max"]:
        return ["min is larger than max"]
    return []
