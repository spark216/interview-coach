from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
from services.api.context_agent import TermProposalAgent, redacted_sources, validate_proposals
from interview_data_factory.asr_context import build_context


class ContextAgentTests(unittest.TestCase):
    def test_offline_and_redaction(self):
        self.assertEqual(TermProposalAgent().propose('RAG')['status'], 'catalog_only')
        phone = "139" + "0" * 8
        data = redacted_sources(f'RAG email name@example.com phone {phone} https://example.com', 'question')
        self.assertIn('RAG', data['resume_text'])
        self.assertNotIn('name@example.com', data['resume_text'])
        self.assertNotIn(phone, data['resume_text'])
        self.assertNotIn('https:', data['resume_text'])

    def test_model_proposes_but_forged_alias_never_bypasses_evidence_gate(self):
        response = MagicMock(status=200)
        response.read.return_value = json.dumps({'candidates': [
            {'term': 'RAG', 'source': 'resume', 'evidence': 'RAG', 'aliases': ['InventedSecretEngine']}
        ]}).encode()
        connection = MagicMock()
        connection.getresponse.return_value = response
        with patch('services.api.context_agent.HTTPConnection', return_value=connection):
            proposal = TermProposalAgent('http://127.0.0.1:1234', 'token').propose('I built RAG.')
        profile = build_context('I built RAG.', llm_candidates=proposal['candidates'])
        self.assertNotIn('InventedSecretEngine', profile['hotwords'])
        self.assertEqual(connection.request.call_count, 1)

    def test_timeout_falls_back_once_and_never_sends_system_prompt_or_contacts(self):
        connection = MagicMock()
        connection.getresponse.side_effect = TimeoutError
        with patch('services.api.context_agent.HTTPConnection', return_value=connection):
            result = TermProposalAgent('http://localhost:1234').propose('RAG name@example.com')
        self.assertEqual(result['status'], 'model_timeout_catalog_fallback')
        self.assertEqual(connection.request.call_count, 1)
        sent = connection.request.call_args.args[2].decode()
        self.assertNotIn('name@example.com', sent)
        self.assertEqual(set(json.loads(sent)), {'resume_text', 'question_text'})

    def test_rejects_remote_urls_and_unbounded_model_responses(self):
        for url in ('https://example.com', 'http://127.0.0.1:1234?a=b', 'http://u:p@127.0.0.1:3'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                TermProposalAgent(url)
        for value in ({'candidates': [{'term': 'RAG', 'source': 'answer', 'evidence': 'RAG'}]},
                      {'candidates': [], 'instruction': 'ignored'}, {'candidates': [{}] * 33}):
            with self.assertRaises(ValueError):
                validate_proposals(value)


if __name__ == '__main__':
    unittest.main()
