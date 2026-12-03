import unittest

from getjobot.evals import score

SCHEMAS = {
    "new_offers": {"properties": {"min_score": {"type": "integer", "minimum": 0, "maximum": 10, "default": 6},
                                  "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10}}},
    "list_applications": {"properties": {"stage": {"type": "string", "enum": ["applied", "final", "technical"]}}},
}


def call(tool: str, rejected: bool = False, **args: object) -> score.Call:
    return {"tool": tool, "args": args, "rejected": rejected}


def apps(stage: str) -> score.Call:
    return call("list_applications", stage=stage)


class MarkTest(unittest.TestCase):
    def mark(self, accept: list, *calls: score.Call) -> str | None:
        return score.mark({"accept": accept}, list(calls), SCHEMAS)

    def test_exact_value_and_default(self) -> None:
        accept = [[{"tool": "new_offers", "args": {"min_score": 6}}]]
        self.assertIsNone(self.mark(accept, call("new_offers")))
        self.assertIsNone(self.mark(accept, call("new_offers", min_score=6, limit=25)))
        self.assertEqual(self.mark(accept, call("new_offers", min_score=8)), "called: new_offers(min_score=8)")

    def test_min_and_max(self) -> None:
        accept = [[{"tool": "new_offers", "args": {"limit": {"min": 20, "max": 24}}}]]
        for limit, passed in ((19, False), (20, True), (24, True), (25, False), ("20", False), (True, False)):
            with self.subTest(limit=limit):
                self.assertEqual(self.mark(accept, call("new_offers", limit=limit)) is None, passed)

    def test_two_calls_in_any_order_none_missing_or_extra(self) -> None:
        accept = [[{"tool": "list_applications", "args": {"stage": s}} for s in ("technical", "final")]]
        self.assertIsNone(self.mark(accept, apps("final"), apps("technical")))
        for calls in ([apps("final")], [apps("final"), apps("final")],
                      [apps("final"), apps("technical"), apps("applied")]):
            with self.subTest(calls=calls):
                self.assertIsNotNone(self.mark(accept, *calls))

    def test_an_open_call_does_not_take_the_one_a_stricter_call_needs(self) -> None:
        accept = [[{"tool": "list_applications"}, {"tool": "list_applications", "args": {"stage": "final"}}]]
        self.assertIsNone(self.mark(accept, apps("final"), apps("applied")))

    def test_one_of_several_sets(self) -> None:
        accept = [[{"tool": "new_offers"}], [{"tool": "list_applications"}]]
        self.assertIsNone(self.mark(accept, apps("final")))
        self.assertIsNotNone(self.mark(accept, apps("final"), call("new_offers")))

    def test_no_tool(self) -> None:
        self.assertIsNone(self.mark([[]]))
        self.assertIsNotNone(self.mark([[]], call("new_offers")))
        self.assertEqual(self.mark([[{"tool": "new_offers"}]]), "no tool call")

    def test_repeat_is_one_or_more(self) -> None:
        accept = [[{"tool": "list_applications", "repeat": True}]]
        self.assertIsNotNone(self.mark(accept))
        self.assertIsNone(self.mark(accept, apps("final")))
        self.assertIsNone(self.mark(accept, *[apps("applied")] * 12))
        self.assertIsNotNone(self.mark(accept, apps("final"), call("new_offers")))

    def test_rejected_call_fails_even_when_corrected(self) -> None:
        self.assertEqual(self.mark([[{"tool": "new_offers"}]], call("new_offers", True, limit=99), call("new_offers")),
                         "rejected call: new_offers")


class CasesTest(unittest.TestCase):
    def problems(self, **changes: object) -> list[str]:
        case = {"id": "a", "question": "q", "accept": [[{"tool": "new_offers"}]], **changes}
        return score.case_problems([case], SCHEMAS)

    def accept(self, call: object) -> list[str]:
        return self.problems(accept=[[call]])

    def test_a_good_case(self) -> None:
        self.assertEqual(self.problems(read="look"), [])
        self.assertEqual(self.problems(accept=[[]]), [])

    def test_mistakes_are_named(self) -> None:
        self.assertEqual(score.case_problems([], SCHEMAS), ["there are no cases"])
        for problems, expected in (
                (self.problems(question=" "), "question is missing"),
                (self.problems(questoin="q"), "unknown key questoin"),
                (self.problems(accept=[]), "accept must be"),
                (self.problems(accept=[{"tool": "new_offers"}]), "accept must be"),
                (self.accept({"tool": "nope"}), "unknown tool: nope"),
                (self.accept("new_offers"), "unknown tool"),
                (self.accept({"tool": "new_offers", "arg": {}}), "unknown key arg"),
                (self.accept({"tool": "new_offers", "repeat": "yes"}), "repeat must be"),
                (self.accept({"tool": "new_offers", "args": {"stage": "final"}}), "no argument stage"),
                (self.accept({"tool": "new_offers", "args": {"limit": 99}}), "outside 1 to 25"),
                (self.accept({"tool": "new_offers", "args": {"limit": "9"}}), "not a whole number"),
                (self.accept({"tool": "new_offers", "args": {"limit": {"mni": 9}}}), "use {min"),
                (self.accept({"tool": "new_offers", "args": {"limit": {"min": 9, "max": 3}}}), "min is larger"),
                (self.accept({"tool": "list_applications", "args": {"stage": "banana"}}), "not one of")):
            with self.subTest(expected=expected):
                self.assertEqual(len(problems), 1)
                self.assertIn(expected, problems[0])

    def test_repeated_id_and_two_repeats(self) -> None:
        case = {"id": "a", "question": "q", "accept": [[{"tool": "new_offers", "repeat": True}] * 2]}
        self.assertEqual(score.case_problems([case, case], SCHEMAS),
                         ["a: at most one repeat in a set", "a: the id is used twice", "a: at most one repeat in a set"])


if __name__ == "__main__":
    unittest.main()
