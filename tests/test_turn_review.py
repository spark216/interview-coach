"""Turn routing and deferred feedback with synthetic tokens only."""
import unittest

from services.api.turn_review import TurnReviews


def issue(quote):
    return {"quote": quote, "why": "gamma", "fix": "delta"}


def facts(*quotes):
    return {"verdict": "fact", "issues": [issue(q) for q in quotes]}


class TurnReviewTests(unittest.TestCase):
    def test_routing(self):
        cases = [
            ({}, False),
            ({"stop": True}, True),
            ({"failed": True}, True),
            ({"result": {"verdict": "clear", "issues": []}}, False),
            ({"result": {"verdict": "check", "issues": []}}, True),
            ({"result": {"verdict": "unknown", "issues": []}}, True),
            ({"result": facts("alpha")}, True),
        ]
        for kwargs, expected in cases:
            with self.subTest(kwargs=kwargs):
                book = TurnReviews(total=1)
                self.assertIs(book.record(1, original="alpha", screened="alpha", **kwargs), expected)

    def test_only_reviewed_turns_appear_after_completion(self):
        book = TurnReviews(total=3)
        book.record(1, original="alpha", screened="alpha", result=facts("alpha"))
        book.record(2, stop=True)
        with self.assertRaises(RuntimeError):
            book.report()
        book.record(3, original="beta", screened="beta", result={"verdict": "clear", "issues": []})
        report = book.report()
        self.assertEqual(set(report), {1, 3})
        self.assertEqual(report[1]["issues"], [issue("alpha")])
        self.assertEqual(report[3]["verdict"], "clear")

    def test_unverified_quotes_cannot_create_findings(self):
        for quote in ("alpha", "omega", "missing", "BETA", "beta  gamma", "", " "):
            with self.subTest(quote=quote):
                book = TurnReviews(total=1)
                self.assertTrue(book.record(
                    1, original="alpha beta gamma", screened="omega beta gamma", result=facts(quote)
                ))
                self.assertEqual(book.report(), {})

    def test_keep_all_and_only_supported_findings(self):
        book = TurnReviews(total=1)
        book.record(
            1, original="alpha beta gamma", screened="omega beta gamma",
            result=facts("beta", "alpha", "missing", "gamma", "omega"),
        )
        self.assertCountEqual(book.report()[1]["issues"], [issue("beta"), issue("gamma")])

    def test_reject_gaps_and_replays_without_advancing(self):
        book = TurnReviews(total=2)
        with self.assertRaises(ValueError):
            book.record(2)
        book.record(1, original="alpha", screened="alpha", result=facts("alpha"))
        with self.assertRaises(ValueError):
            book.record(1)
        with self.assertRaises(RuntimeError):
            book.report()
        book.record(2)
        self.assertEqual(book.report()[1]["issues"], [issue("alpha")])

    def test_sessions_are_independent(self):
        first = TurnReviews(total=1)
        second = TurnReviews(total=1)
        first.record(1, original="alpha", screened="alpha", result=facts("alpha"))
        with self.assertRaises(RuntimeError):
            second.report()
        second.record(1)
        self.assertEqual(second.report(), {})
        self.assertEqual(first.report()[1]["verdict"], "fact")
