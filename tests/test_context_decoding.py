from __future__ import annotations

import array
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from interview_data_factory.asr_context_transport import CONTEXT_VERSION
from interview_data_factory.context_decoding import ContextASREngine, SeacoContextDecoder


class Decoder:
    model_id = 'synthetic-contract-only'
    revision = 'f' * 64

    def __init__(self):
        self.calls = []

    def decode(self, path, **options):
        self.calls.append(options)
        term = 'Kubernetes' if options.get('prompt') or options.get('hotwords') else 'cube net ease'
        return {'text': f'I used {term} to deploy the service and checked each response.'}


class ContextDecodingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / 'speech.wav'
        with wave.open(str(self.path), 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            wav.writeframes(array.array('h', [1000] * 1600).tobytes())
        self.decoder = Decoder()
        self.context = {'version': CONTEXT_VERSION, 'profile_hash': 'a' * 64, 'hotwords': ['Kubernetes'],
                        'whisper_prompt': 'Kubernetes', 'language_policy': 'auto'}

    def tearDown(self):
        self.temp.cleanup()

    def engine(self, mode='whisper_prompt', **kwargs):
        return ContextASREngine(self.root, self.decoder, mode=mode, **kwargs)

    def test_counterfactual_candidate_is_selected_and_context_does_not_leak_to_next_request(self):
        engine = self.engine()
        result = engine.transcribe(audio_path=self.path, segment_id='a', context=self.context)
        self.assertTrue(result['context_applied'])
        self.assertEqual(result['selected_candidate'], 'context')
        self.assertIn('Kubernetes', result['text'])
        self.assertEqual(len(result['context_wire_hash']), 64)
        other = engine.transcribe(audio_path=self.path, segment_id='b')
        self.assertIn('cube net ease', other['text'])
        self.assertEqual(self.decoder.calls[-1], {'language': None})
        self.assertEqual(len(self.decoder.calls), 3)

    def test_silence_gate_never_calls_a_decoder_and_does_not_claim_biasing(self):
        result = self.engine(speech_gate=lambda _: False).transcribe(audio_path=self.path, segment_id='s', context=self.context)
        self.assertEqual(result['status'], 'silence')
        self.assertFalse(result['context_applied'])
        self.assertEqual(result['context_decision'], 'silence_gate')
        self.assertEqual(self.decoder.calls, [])

    def test_seaco_skips_multiword_hints_instead_of_splitting_common_words(self):
        words = ['Kubernetes', 'retrieval augmented generation']
        context = {**self.context, 'hotwords': words, 'whisper_prompt': ', '.join(words)}
        result = self.engine('seaco_hotwords').transcribe(audio_path=self.path, segment_id='s', context=context)
        self.assertEqual(self.decoder.calls[1]['hotwords'], ('Kubernetes',))
        self.assertEqual(self.decoder.calls[1]['prompt'], '')
        self.assertEqual(result['omitted_phrase_terms'], 1)

    def test_failed_context_decode_keeps_the_completed_unbiased_output(self):
        self.decoder.decode = MagicMock(side_effect=[{'text': 'I checked the service.'}, RuntimeError('private details')])
        result = self.engine().transcribe(audio_path=self.path, segment_id='s', context=self.context)
        self.assertEqual(result['text'], 'I checked the service.')
        self.assertEqual(result['context_decision'], 'context_decode_failed_keep_unbiased')
        self.assertFalse(result['context_applied'])
        self.assertFalse(result['context_decode_performed'])
        self.assertTrue(result['context_decode_attempted'])
        self.assertNotIn('private details', str(result))
        self.assertEqual(self.decoder.decode.call_count, 2)

    def test_mock_backend_is_not_reported_as_loaded_weights_and_no_gate_claims_no_vad(self):
        engine = self.engine()
        self.assertIsNone(engine.process)
        value = engine.transcribe(audio_path=self.path, segment_id='s')
        self.assertEqual(value['speech_gate'], 'digital_zero_only')

    def test_primary_model_and_detector_errors_return_explicit_failure_without_private_details(self):
        self.decoder.decode = MagicMock(side_effect=RuntimeError('/private/model/path'))
        value = self.engine().transcribe(audio_path=self.path, segment_id='s', context=self.context)
        self.assertEqual(value['status'], 'failed')
        self.assertEqual(value['context_decision'], 'unbiased_decode_failed')
        self.assertNotIn('/private', str(value))
        gate = MagicMock(side_effect=RuntimeError('/private/vad/path'))
        value = self.engine(speech_gate=gate).transcribe(audio_path=self.path, segment_id='s')
        self.assertEqual(value['context_decision'], 'speech_gate_failed')
        self.assertNotIn('/private', str(value))

    def test_numeric_change_is_rejected_and_explicit_language_is_request_scoped(self):
        self.decoder.decode = MagicMock(side_effect=[{'text': 'I used 15 workers for each request.'},
            {'text': 'I used 50 workers for each request.'}])
        result = self.engine().transcribe(audio_path=self.path, segment_id='s', context={**self.context, 'language_policy': 'en'})
        self.assertEqual(result['selected_candidate'], 'baseline')
        self.assertIn('15', result['text'])
        self.assertEqual(self.decoder.decode.call_args_list[0].kwargs['language'], 'en')

    def test_paths_timestamps_and_wire_are_validated_before_decode(self):
        for extra in ({'start_ms': -1}, {'end_ms': 9000}, {'context': {**self.context, 'resume_text': 'private'}}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.engine().transcribe(audio_path=self.path, segment_id='s', **extra)
        self.assertEqual(self.decoder.calls, [])

    def test_seaco_adapter_uses_fresh_cache_and_plain_inline_terms(self):
        model = MagicMock()
        model.generate.return_value = [{'text': '测试'}]
        backend = SeacoContextDecoder(model, model_id='fake', revision='revision')
        backend.decode(self.path, hotwords=('RAG', '检索增强生成'))
        self.assertEqual(model.generate.call_args.kwargs['hotword'], 'RAG 检索增强生成')
        first_cache = model.generate.call_args.kwargs['cache']
        backend.decode(self.path)
        self.assertIsNot(first_cache, model.generate.call_args.kwargs['cache'])
        self.assertEqual(model.generate.call_args.kwargs['hotword'], '')
        with self.assertRaises(ValueError):
            backend.decode(self.path, language='en')
        for term in ('notes.txt', 'httpd', 'HTTPServer', 'retrieval augmented generation'):
            with self.subTest(term=term), self.assertRaises(ValueError):
                backend.decode(self.path, hotwords=(term,))
        self.assertEqual(model.generate.call_count, 2)

    def test_parser_unsafe_terms_are_omitted_before_model_specific_projection(self):
        context = {**self.context, 'hotwords': ['httpd', 'notes.txt', 'Kubernetes'],
                   'whisper_prompt': 'httpd, notes.txt, Kubernetes'}
        value = self.engine('seaco_hotwords').transcribe(audio_path=self.path, segment_id='s', context=context)
        self.assertEqual(self.decoder.calls[1]['hotwords'], ('Kubernetes',))
        self.assertEqual(value['omitted_context_terms'], 2)


if __name__ == '__main__':
    unittest.main()
