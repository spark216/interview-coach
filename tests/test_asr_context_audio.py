from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.asr_context_audio import bind_audio, noisy_pcm16, sha
from scripts.asr_context_eval import verified_manifest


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

    def test_scoring_rejects_changed_manifest_or_experiment_after_inference(self):
        output = self.root / 'bound'
        bind_audio(self.source, self.prepared, output)
        manifest = output / 'audio_manifest.jsonl'
        self.assertEqual(len(verified_manifest(manifest, self.prepared)), 3)
        for target in (manifest, self.prepared / 'protocol.json'):
            previous = target.read_bytes()
            target.write_bytes(previous + b'\n')
            with self.assertRaisesRegex(ValueError, 'frozen experiment'):
                verified_manifest(manifest, self.prepared)
            target.write_bytes(previous)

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

    def test_noise_snr_is_measured_after_rounding_and_gain_does_not_clip(self):
        original = [30000 if i % 2 else -30000 for i in range(1600)]
        raw = struct.pack('<1600h', *original)
        for db in (-5, 0, 10, 20, 30):
            with self.subTest(db=db):
                output, stats = noisy_pcm16(raw, 'case', db)
                mixed = struct.unpack('<1600h', output)
                self.assertLessEqual(max(map(abs, mixed)), 32000)
                gain = stats['gain']
                self.assertGreater(gain, 0)
                self.assertLessEqual(gain, 1)
                signal = sum((s * gain) ** 2 for s in original)
                residual = sum((m - s * gain) ** 2 for m, s in zip(mixed, original))
                self.assertAlmostEqual(10 * math.log10(signal / residual), db, delta=.1)

    def test_snr_levels_share_a_noise_draw_and_different_cases_are_independent(self):
        raw = struct.pack('<1600h', *([4000] * 1600))
        loud, _ = noisy_pcm16(raw, 'a', 0)
        quiet, _ = noisy_pcm16(raw, 'a', 20)
        self.assertEqual(loud, noisy_pcm16(raw, 'a', 0)[0])
        self.assertNotEqual(loud, noisy_pcm16(raw, 'b', 0)[0])
        for low, high in zip(struct.unpack('<1600h', quiet), struct.unpack('<1600h', loud)):
            self.assertAlmostEqual((low - 4000) * 10, high - 4000, delta=6)
        for invalid in (True, -6, 31, 1.25):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                noisy_pcm16(raw, 'test', invalid)
        with self.assertRaises(ValueError):
            noisy_pcm16(bytes(len(raw)), 'silence', 10)

    def test_noise_keeps_audio_controls_unchanged_and_requires_synthetic_split(self):
        with self.assertRaisesRegex(ValueError, 'synthetic development'):
            bind_audio(self.source, self.prepared, self.root / 'missing', snr_db=10)
        self.rows[0]['split'] = 'test'
        self.write_source()
        with self.assertRaisesRegex(ValueError, 'synthetic development'):
            bind_audio(self.source, self.prepared, self.root / 'test', snr_db=10)
        path = self.source / 'speech.wav'
        with wave.open(str(path), 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            wav.writeframes(struct.pack('<h', 5000) * 1600)
        self.rows[0].update(split='synthetic_dev', sha256=sha(path))
        self.write_source()
        clean, noisy = self.root / 'clean', self.root / 'noisy'
        bind_audio(self.source, self.prepared, clean)
        audit = bind_audio(self.source, self.prepared, noisy, snr_db=10)
        self.assertLessEqual(audit['noise']['max_snr_error_db'], .1)
        manifest = (noisy / 'audio_manifest.jsonl').read_text('utf-8')
        self.assertNotIn('PRIVATE_TTS_PROMPT', manifest)
        for record in [json.loads(line) for line in manifest.splitlines()]:
            source_hash = sha(clean / record['path'])
            if record['audio_source'] == 'known_no_speech':
                self.assertEqual(source_hash, record['audio_sha256'])
                self.assertNotIn('snr_db', record)
            else:
                self.assertNotEqual(source_hash, record['audio_sha256'])
                self.assertEqual(source_hash, record['clean_sha256'])
                self.assertEqual(source_hash, sha(path))
                self.assertEqual(record['snr_db'], 10)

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
