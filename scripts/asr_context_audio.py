"""Bind preinstalled-TTS source WAVs to a frozen context benchmark, without ASR.

Only the ID, relative filename and checksum from source.jsonl are consumed.
Answer text never enters context generation or the inference audio manifest.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import random
import re
import shutil
import sys
import wave
from pathlib import Path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bind_audio(source_dir: Path, prepared_dir: Path, output: Path) -> dict:
    if output.exists():
        raise FileExistsError('Use a new directory for immutable audio binding')
    sources = [json.loads(line) for line in (source_dir / 'source.jsonl').read_text(encoding='utf-8-sig').splitlines() if line]
    specs = [json.loads(line) for line in (prepared_dir / 'inference.jsonl').read_text(encoding='utf-8').splitlines() if line]
    protocol = json.loads((prepared_dir / 'protocol.json').read_text(encoding='utf-8'))
    audio_cases = [json.loads(line) for line in (prepared_dir / 'audio_cases.jsonl').read_text(encoding='utf-8').splitlines() if line]
    audio_cases_hash = hashlib.sha256(json.dumps(audio_cases, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()
    if audio_cases_hash != protocol.get('audio_cases_sha256'):
        raise ValueError('Frozen audio case registry changed')
    if sha(prepared_dir / 'tts_config.json') != protocol.get('tts_config_sha256'):
        raise ValueError('Frozen synthesis configuration changed')
    case_ids = {row['case_id'] for row in specs}
    if any(not isinstance(case, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,96}', case) for case in case_ids):
        raise ValueError('Invalid synthetic case identifier')
    expected = {row['case_id']: row for row in audio_cases}
    if len(expected) != len(audio_cases) or set(expected) != case_ids:
        raise ValueError('Audio registry must match the frozen inference case set')
    if any(row['audio_kind'] not in {'tts', 'silence', 'noise_only'} for row in audio_cases):
        raise ValueError('Unsupported audio source kind')
    ids = [row['id'] for row in sources]
    expected_speech = {key for key, row in expected.items() if row['audio_kind'] == 'tts'}
    if len(set(ids)) != len(ids) or set(ids) != expected_speech or len(ids) != protocol['speech_cases']:
        raise ValueError('Synthetic sources must match exactly the frozen speech IDs, excluding controls')
    controls = [row for row in audio_cases if row['audio_kind'] != 'tts']
    if len(controls) != 2 or {row['audio_kind'] for row in controls} != {'silence', 'noise_only'} or len(case_ids) != protocol['cases']:
        raise ValueError('Expected the explicit frozen silence and noise controls')
    for row in controls:
        duration = row.get('duration_s')
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= 30:
            raise ValueError('Invalid frozen control duration')
    checked = []
    for row in sources:
        if row['file'] != row['id'] + '.wav':
            raise ValueError('SAPI source filename must match its frozen case ID')
        path = (source_dir / row['file']).resolve()
        path.relative_to(source_dir.resolve())
        if sha(path) != row['sha256']:
            raise ValueError('Source audio checksum changed')
        with wave.open(str(path), 'rb') as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) != (16000, 1, 2, 'NONE'):
                raise ValueError('Expected 16 kHz mono PCM16')
            duration = wav.getnframes() / 16000
            if not 0 < duration <= 30:
                raise ValueError('Synthetic source exceeds current model segment limit')
            frames = wav.getnframes()
            payload = wav.readframes(frames)
            if len(payload) != frames * 2:
                raise ValueError('Truncated synthetic PCM payload')
            if not any(payload):
                raise ValueError('TTS source unexpectedly contains only digital zeros')
        checked.append((row['id'], path, duration))
    output.mkdir(parents=True)
    audio = output / 'audio'
    audio.mkdir()
    manifest = []
    for case_id, path, duration in checked:
        target = audio / (case_id + '.wav')
        shutil.copyfile(path, target)
        manifest.append({'case_id': case_id, 'reference_case_id': case_id,
            'path': target.relative_to(output).as_posix(), 'audio_sha256': sha(target), 'duration_s': duration,
            'variant': 'original_tts', 'audio_source': 'preinstalled_sapi', 'split': 'synthetic_dev'})
    rng = random.Random(20261209)
    for control in controls:
        case_id, kind, duration = control['case_id'], control['audio_kind'], control['duration_s']
        frame_count = round(duration * 16000)
        samples = array.array('h', [0] * frame_count if kind == 'silence' else
                              [max(-32768, min(32767, round(rng.gauss(0, .025) * 32767))) for _ in range(frame_count)])
        if sys.byteorder != 'little':
            samples.byteswap()
        target = audio / (case_id + '.wav')
        with wave.open(str(target), 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            wav.writeframes(samples.tobytes())
        manifest.append({'case_id': case_id, 'reference_case_id': case_id,
            'path': target.relative_to(output).as_posix(), 'audio_sha256': sha(target), 'duration_s': frame_count / 16000,
            'variant': kind, 'audio_source': 'known_no_speech', 'split': 'synthetic_dev'})
    (output / 'audio_manifest.jsonl').write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in manifest), encoding='utf-8')
    summary = {'cases': len(manifest), 'speech_cases': len(checked), 'controls': 2,
        'speech_duration_s': sum(duration for _, _, duration in checked),
        'source_manifest_sha256': sha(source_dir / 'source.jsonl'),
        'prepared_protocol_sha256': sha(prepared_dir / 'protocol.json'),
        'audio_manifest_sha256': sha(output / 'audio_manifest.jsonl'),
        'asr_models_loaded': False, 'predictions_generated': False, 'reference_text_copied': False,
        'control_mapping': {row['case_id']: row['audio_kind'] for row in controls},
        'limit': 'TTS prompts are not human-verified transcripts; no acoustic quality result is implied.'}
    (output / 'audio_audit.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', type=Path, required=True)
    parser.add_argument('--prepared-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(bind_audio(args.source_dir, args.prepared_dir, args.output), indent=2))
