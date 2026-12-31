"""Reference-free selection between unbiased and context-biased ASR candidates.

This conservative lexical gate is a review aid, not a calibrated acoustic score.
It selects an existing candidate verbatim; it never rewrites the user's answer.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Iterable

from .evaluation import mixed_tokens


VERSION = 'context-counterfactual-guard-v3'
# Keep digits embedded in technical names, signs, exponents and common units.
# The alignment tokenizer deliberately drops punctuation, so check these first.
_NUMBERS = re.compile(
    r'(?:[+-]\s*)?\d+(?:[.,]\d+)*(?:e[+-]?\d+)?'
    r'(?:\s*(?:%|‰|毫秒|微秒|纳秒|秒|分钟|小时|帧|赫兹|分贝|'
    r'(?:[numμ]?s|[kmgt]?i?b(?:ps)?|[kmgt]?hz|db|fps|qps|tops|[km]?w)(?![a-z0-9_])))?'
)
_NUMBER_WORDS = re.compile(r'\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|first|second|third|fourth|fifth|half|double|twice)\b|[零〇一二两三四五六七八九十百千万亿半]+', re.I)
_NEGATION = re.compile(r"(?<![a-z0-9_])(?:no|not|never|neither|nor|without|cannot|[a-z]+n't)(?![a-z0-9_])"
                       r"|没有|沒有|没|沒|不能|不等于|不等於|不是|未能|尚未|并非|並非|无法|無法|不|未|无|無|非|勿|别|別", re.I)


def protected_facts(text: str) -> dict[str, list[str]]:
    value = unicodedata.normalize('NFKC', text).casefold().replace('\u2019', "'").replace('\u2018', "'")
    # Chinese numerals need semantic parsing; preserving all such characters is
    # intentionally conservative rather than pretending numeral equivalence.
    numbers = [''.join(n.split()) for n in _NUMBERS.findall(value.replace('−', '-'))]
    return {'numbers': numbers, 'number_words': _NUMBER_WORDS.findall(value),
            'negations': _NEGATION.findall(value)}


def _coverage(tokens: list[str], hotwords: Iterable[str]) -> set[int]:
    covered: set[int] = set()
    for term in hotwords:
        target = mixed_tokens(term)
        if not target:
            continue
        # Require the complete term. A token from a long phrase does not license
        # arbitrary replacements elsewhere in the answer.
        width = len(target)
        for start in range(len(tokens) - width + 1):
            if tokens[start:start + width] == target:
                covered.update(range(start, start + width))
    return covered


def select_context_candidate(baseline: str, candidate: str, hotwords: Iterable[str], *,
                             max_changed_fraction: float = .35,
                             max_added_tokens: int = 4) -> dict[str, Any]:
    if not isinstance(baseline, str) or not isinstance(candidate, str):
        raise ValueError('ASR candidates must be strings')
    terms = list(hotwords)
    if any(not isinstance(item, str) for item in terms):
        raise ValueError('Hotwords must be strings')
    if not 0 < max_changed_fraction <= 1 or not 0 <= max_added_tokens <= 32:
        raise ValueError('Invalid context guard budget')
    a, b = mixed_tokens(baseline), mixed_tokens(candidate)
    result: dict[str, Any] = {'guard_version': VERSION, 'text': baseline,
        'selected': 'baseline', 'reason': 'not_evaluated', 'needs_review': True,
        'baseline_tokens': len(a), 'candidate_tokens': len(b),
        'changed_fraction': 0.0, 'protected_fact_change': False}
    if not b:
        return {**result, 'reason': 'empty_context_candidate'}
    if not a:
        return {**result, 'reason': 'empty_unbiased_candidate'}
    if protected_facts(baseline) != protected_facts(candidate):
        return {**result, 'reason': 'number_or_negation_changed', 'protected_fact_change': True}
    if a == b:
        return {**result, 'reason': 'token_equivalent_keep_unbiased'}
    if len(b) - len(a) > max_added_tokens:
        return {**result, 'reason': 'candidate_length_growth'}
    coverage = _coverage(b, terms)
    changed = 0
    edits = []
    for op, left, right, start, end in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == 'equal':
            continue
        changed += max(right - left, end - start)
        edits.append((op, left, right, start, end))
    fraction = changed / max(1, len(a), len(b))
    result['changed_fraction'] = fraction
    if fraction > max_changed_fraction:
        return {**result, 'reason': 'too_many_changes'}
    # A deletion cannot be justified by a newly recognized context term. Retain
    # the unbiased result for human review rather than silently dropping words.
    if any(op == 'delete' or start == end or any(i not in coverage for i in range(start, end))
           for op, _, _, start, end in edits):
        return {**result, 'reason': 'change_outside_complete_context_term'}
    # A list of relevant technologies cannot by itself establish that an
    # ordinary English word or a person's name was a spoken acronym. Require
    # another matched term for an isolated one-word substitution. A purely
    # inserted term has no counterpart in the first pass even with an anchor.
    if any(op == 'insert' for op, *_ in edits):
        return {**result, 'reason': 'unsupported_term_insertion'}
    if len(edits) == 1:
        _, left, right, start, end = edits[0]
        if (right - left == end - start == 1 and coverage == {start}
                and a[left].isascii() and a[left].isalpha() and b[start].isascii()):
            return {**result, 'reason': 'unanchored_single_word_change'}
    return {**result, 'text': candidate, 'selected': 'context', 'reason': 'bounded_term_local_change'}
