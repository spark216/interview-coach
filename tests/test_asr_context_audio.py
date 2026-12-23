from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.asr_context_audio import bind_audio, sha


class ContextAudioBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source, self.prepared = self.root / 'source', self.root / 'prepared'
        self.source.mkdir()
        self.prepared.mkdir()
        with wave.open(str(self.source / 'speech.wav'), 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\x01\x00' * 1600)
        self.rows = [{'id': 'speech', 'file': 'speech.wav', 'sha256': sha(self.source / 'speech.wav'),
                      'reference': 'PRIVATE_TTS_PROMPT_NOT_FOR_MODEL_CONTEXT'}]
        self.write_source()
        cases = [{'case_id': 'speech', 'audio_kind': 'tts'},
                 {'case_id': 'aaa_noise', 'audio_kind': 'noise_only', 'duration_s': .1},
                 {'case_id': 'zzz_silence', 'audio_kind': 'silence', 'duration_s': .1}]
        (self.prepared / 'audio_cases.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in cases), encoding='utf-8')
        (self.prepared / 'inference.jsonl').write_text(''.join(json.dumps({'case_id': row['case_id']}) + '\n' for row in cases), encoding='utf-8')
        (self.prepared / 'tts_config.json').write_text('{}', encoding='utf-8')
        digest = hashlib.sha256(json.dumps(cases, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        (self.prepared / 'protocol.json').write_text(json.dumps({'cases': 3, 'speech_cases': 1,
            'audio_cases_sha256': digest, 'tts_config_sha256': sha(self.prepared / 'tts_config.json')}), encoding='utf-8')

    def write_source(self):
        (self.source / 'source.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in self.rows), encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def test_control_type_is_explicit_not_alphabetical_and_manifest_has_no_prompt(self):
        output = self.root / 'bound'
        report = bind_audio(self.source, self.prepared, output)
        self.assertEqual(report['control_mapping'], {'aaa_noise': 'noise_only', 'zzz_silence': 'silence'})
        self.assertNotIn('PRIVATE_TTS_PROMPT', (output / 'audio_manifest.jsonl').read_text())
        with wave.open(str(output / 'audio/zzz_silence.wav'), 'rb') as wav:
            self.assertEqual(set(wav.readframes(wav.getnframes())), {0})
        with self.assertRaises(FileExistsError):
            bind_audio(self.source, self.prepared, output)

    def test_missing_speech_replaced_with_control_is_rejected_before_output(self):
        self.rows[0]['id'] = 'aaa_noise'
        self.write_source()
        output = self.root / 'bad'
        with self.assertRaises(ValueError):
            bind_audio(self.source, self.prepared, output)
        self.assertFalse(output.exists())

    def test_modified_registry_and_audio_fail_hash_checks(self):
        (self.source / 'speech.wav').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            bind_audio(self.source, self.prepared, self.root / 'bad_audio')
        (self.prepared / 'audio_cases.jsonl').write_text('[]\n')
        with self.assertRaises(ValueError):
            bind_audio(self.source, self.prepared, self.root / 'bad_registry')

    def test_filename_swaps_and_truncated_pcm_are_rejected_even_with_matching_hash(self):
        self.rows[0]['file'] = 'other.wav'
        self.write_source()
        with self.assertRaises(ValueError):
            bind_audio(self.source, self.prepared, self.root / 'swapped')
        self.rows[0]['file'] = 'speech.wav'
        path = self.source / 'speech.wav'
        path.write_bytes(path.read_bytes()[:-10])
        self.rows[0]['sha256'] = sha(path)
        self.write_source()
        with self.assertRaises(ValueError):
            bind_audio(self.source, self.prepared, self.root / 'truncated')


if __name__ == '__main__':
    unittest.main()
