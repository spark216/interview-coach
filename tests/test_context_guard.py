from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from interview_data_factory.context_guard import protected_facts, select_context_candidate


def technical_contrasts():
    """Minimal text pairs for the selector, not an acoustic test set."""
    for old, new in [
        ('FP16', 'FP32'), ('INT8', 'INT4'), ('RTX3060', 'RTX3090'), ('APIv2', 'APIv3'),
        ('12ms', '12s'), ('32GB', '32MB'), ('1kHz', '1MHz'), ('8GiB', '8GB'),
        ('−5', '+5'), ('1e-5', '1e+5'), ('15%', '15'), ('0.5ms', '0.5s'),
    ]:
        for template in (
            'We used {} to run the benchmark and recorded {} in the final report.',
            '我们使用 {} 做了这组测试，并在最后的记录中写下了 {}。',
        ):
            yield (template.format('cube net ease', old), template.format('Kubernetes', old),
                   template.format('Kubernetes', new), ['Kubernetes', new])


class ContextGuardTests(unittest.TestCase):
    def test_technical_drift_rejected_without_blocking_the_same_safe_repair(self):
        for original, repair, changed, terms in technical_contrasts():
            with self.subTest(changed=changed):
                held = select_context_candidate(original, changed, terms)
                self.assertEqual((held['reason'], held['text']), ('number_or_negation_changed', original))
                self.assertTrue(held['protected_fact_change'])
                self.assertEqual(select_context_candidate(original, repair, terms)['text'], repair)

    def test_signs_checked_before_punctuation_and_formatting_is_canonical(self):
        self.assertEqual(protected_facts('−5 dB，８ ＧＢ'), protected_facts('-5dB, 8GB'))
        for a, b in [('−5', '5'), ('- 12', '+12'), ('20%', '20'), ('1e-3', '1e+3')]:
            self.assertTrue(select_context_candidate(a, b, [])['protected_fact_change'])

    def test_selects_existing_candidate_only_for_bounded_full_term_repair(self):
        original = 'I used cube net ease to deploy the service and checked each response.'
        proposed = 'I used Kubernetes to deploy the service and checked each response.'
        result = select_context_candidate(original, proposed, ['Kubernetes'])
        self.assertEqual(result['selected'], 'context')
        self.assertEqual(result['text'], proposed)
        self.assertTrue(result['needs_review'])

    def test_numbers_and_negation_cannot_be_changed_by_context(self):
        for a, b in [('Latency was 15 milliseconds.', 'Latency was 50 milliseconds.'),
                     ('I did not use Redis for this service.', 'I did use Redis for this service.'),
                     ('我没有使用这个缓存服务。', '我使用这个缓存服务。')]:
            with self.subTest(a=a):
                value = select_context_candidate(a, b, ['Redis', '50', '使用'])
                self.assertEqual(value['text'], a)
                self.assertEqual(value['reason'], 'number_or_negation_changed')

    def test_partial_long_phrase_does_not_license_a_factual_rewrite(self):
        a = 'I used a chart to explain how the service works in this example.'
        b = 'I used a cluster to explain how the service works in this example.'
        self.assertEqual(select_context_candidate(a, b, ['Kubernetes cluster'])['selected'], 'baseline')

    def test_spelled_numbers_and_curly_apostrophe_negation_are_protected(self):
        cases = [
            ('我比较了三层网络并保留原始数据。', '我比较了四层网络并保留原始数据。', ['四层网络']),
            ('I used a three layer network and kept the original data.',
             'I used a four layer network and kept the original data.', ['four layer network']),
            ('I don’t drop out when the first result gets worse because I check every setting.',
             'I dropout when the first result gets worse because I check every setting.', ['dropout']),
        ]
        for a, b, terms in cases:
            with self.subTest(a=a):
                value = select_context_candidate(a, b, terms)
                self.assertEqual(value['text'], a)
                self.assertEqual(value['reason'], 'number_or_negation_changed')

    def test_deletion_empty_and_bulk_hallucination_keep_original(self):
        for a, b in [('I checked the old and new outputs carefully.', 'I checked the outputs carefully.'),
                     ('', 'Kubernetes'), ('I checked every response.', ''),
                     ('I checked every response.', 'Kubernetes Redis Kafka PostgreSQL Docker')]:
            with self.subTest(a=a, b=b):
                self.assertEqual(select_context_candidate(a, b, ['Kubernetes', 'Redis', 'Kafka'])['text'], a)

    def test_equivalent_tokens_keep_unbiased_format_and_no_reference_argument(self):
        value = select_context_candidate('Redis, is cached.', 'redis is cached', ['Redis'])
        self.assertEqual(value['text'], 'Redis, is cached.')
        self.assertEqual(value['reason'], 'token_equivalent_keep_unbiased')
        with self.assertRaises(TypeError):
            select_context_candidate('a', 'b', [], reference='b')

    def test_unanchored_acronym_and_new_word_are_held_for_review(self):
        for a, b, reason in [
            ("We kept the cat away from the server.", "We kept the CAT away from the server.",
             "token_equivalent_keep_unbiased"),
            ("We moved the rack to another level.", "We moved the RAG to another level.",
             "unanchored_single_word_change"),
            ("I reviewed the service with the team.", "I reviewed the Redis service with the team.",
             "unsupported_term_insertion"),
        ]:
            with self.subTest(reason=reason):
                result = select_context_candidate(a, b, ["RAG", "Redis", "CAT"])
                self.assertEqual((result["reason"], result["text"]), (reason, a))

    def test_second_context_term_can_support_a_single_word_change(self):
        result = select_context_candidate("We used rack with a Redis index for the demo.",
                                          "We used RAG with a Redis index for the demo.", ["RAG", "Redis"])
        self.assertEqual(result["selected"], "context")

    def test_mixed_language_and_traditional_negations_are_protected(self):
        for a, b in [("我沒有使用此方法", "我使用此方法"), ("我沒用到它", "我用到它"),
                     ("原文是not合格", "原文是合格"), ("我們無法解析", "我們解析")]:
            self.assertEqual(select_context_candidate(a, b, ["合格", "解析"])["reason"],
                             "number_or_negation_changed")


if __name__ == '__main__':
    unittest.main()
