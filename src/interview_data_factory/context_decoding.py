"""Model-independent, request-scoped contextual ASR with counterfactual review.

Importing this module never imports or loads a model. A deployment injects an
already initialized decoder and, optionally, its speech-activity detector.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Protocol
from uuid import uuid4

from .asr_context_transport import CONTEXT_VERSION, context_wire_hash, effective_context_hash, validate_wire_context
from .asr_router import inspect_wav
from .context_guard import select_context_candidate


ENGINE_VERSION = 'grounded-context-asr-v1'


def _seaco_atomic_hint(term: str) -> bool:
    # The native parser branches to local-file/HTTP handling for these strings.
    # Only use its plain-inline branch; never let terminology initiate I/O.
    key = term.casefold()
    return bool(term) and not any(c.isspace() for c in term) and not key.startswith('http') and not key.endswith('.txt')


class ContextDecoder(Protocol):
    model_id: str
    revision: str

    def decode(self, path: Path, *, language: str | None = None,
               hotwords: tuple[str, ...] = (), prompt: str = '') -> dict[str, Any]: ...


class ContextASREngine:
    """Keep model outputs verbatim and isolate hints between every request.

    Counterfactual decoding doubles some inference work; this is an explicit
    quality mode, not a proven latency optimization. The guard does not measure
    acoustic truth, and every speech result still requires user confirmation.
    """
    def __init__(self, runtime_dir: Path, decoder: ContextDecoder, *,
                 mode: str, speech_gate: Callable[[Path], bool] | None = None,
                 wav_inspector: Callable[[Path], dict] = inspect_wav,
                 normalize: Callable[[str], str] | None = None):
        if mode not in {'whisper_prompt', 'seaco_hotwords', 'plain'}:
            raise ValueError('Choose a supported model-specific context projection')
        self.root, self.decoder, self.mode = runtime_dir.resolve(), decoder, mode
        self.speech_gate = speech_gate
        self.wav_inspector = wav_inspector
        self.normalize = normalize or (lambda value: value)
        # create_server uses this solely for readiness reporting. The launcher
        # owns model construction and memory lifetime.
        self.process = getattr(decoder, 'model', None)
        self.workers = {'context_decoder': self}

    def transcribe(self, *, audio_path: Path | str, segment_id: str,
                   request_id: str | None = None, start_ms: int = 0,
                   end_ms: int | None = None, context: dict | None = None) -> dict:
        if not isinstance(segment_id, str) or not 0 < len(segment_id) <= 256:
            raise ValueError('Invalid segment id')
        if request_id is not None and (not isinstance(request_id, str) or not 0 < len(request_id) <= 256):
            raise ValueError('Invalid request id')
        if isinstance(start_ms, bool) or not isinstance(start_ms, int) or start_ms < 0:
            raise ValueError('Invalid start timestamp')
        path = Path(audio_path).resolve()
        path.relative_to(self.root)
        info = self.wav_inspector(path)
        actual_end = start_ms + round(info['duration_s'] * 1000)
        if end_ms is not None and (isinstance(end_ms, bool) or not isinstance(end_ms, int)
                or end_ms <= start_ms or abs(end_ms - actual_end) > 100):
            raise ValueError('End timestamp disagrees with audio')
        if self.mode == 'plain' and context is not None:
            raise ValueError('This recognizer does not support terminology prompts')
        wire = validate_wire_context(context) if context is not None else None
        language = None if wire is None or wire['language_policy'] == 'auto' else wire['language_policy']
        result = {'segment_id': segment_id, 'request_id': request_id or uuid4().hex,
            'start_ms': start_ms, 'end_ms': actual_end if end_ms is None else end_ms,
            'status': 'silence', 'text': '', 'raw_text': '', 'needs_review': False,
            'route': self.mode, 'engine_version': ENGINE_VERSION, 'language_guess': 'unknown',
            'model_id': self.decoder.model_id, 'model_revision': self.decoder.revision,
            'context_applied': False, 'context_decode_attempted': False, 'context_decode_performed': False,
            'speech_gate': 'injected_detector' if self.speech_gate is not None else 'digital_zero_only', **info}
        if wire:
            result.update(context_hash=wire['profile_hash'], context_version=CONTEXT_VERSION,
                context_wire_hash=context_wire_hash(wire), context_effective_hash=effective_context_hash(wire),
                context_language_policy=wire['language_policy'])
        started = time.perf_counter()
        try:
            no_speech = info['rms'] == 0 or (self.speech_gate is not None and not self.speech_gate(path))
        except (OSError, ValueError, RuntimeError) as exc:
            return {**result, 'status': 'failed', 'needs_review': True, 'error_type': type(exc).__name__,
                    'context_decision': 'speech_gate_failed', 'latency_s': time.perf_counter() - started}
        if no_speech:
            return {**result, 'context_decision': 'silence_gate', 'latency_s': time.perf_counter() - started}
        try:
            baseline = self.decoder.decode(path, language=language)
        except (OSError, ValueError, RuntimeError) as exc:
            return {**result, 'status': 'failed', 'needs_review': True, 'error_type': type(exc).__name__,
                    'context_decision': 'unbiased_decode_failed', 'latency_s': time.perf_counter() - started}
        if not isinstance(baseline, dict):
            return {**result, 'status': 'failed', 'needs_review': True,
                    'context_decision': 'invalid_unbiased_response', 'latency_s': time.perf_counter() - started}
        text = baseline.get('text')
        if not isinstance(text, str) or not text.strip():
            return {**result, 'status': 'failed', 'needs_review': True,
                    'context_decision': 'unbiased_decode_empty', 'latency_s': time.perf_counter() - started}
        result.update(status='ok', text=text, raw_text=baseline.get('raw_text', text),
            language_guess=baseline.get('language', language or 'unknown'), needs_review=True,
            context_decision='unbiased_only', effective_term_count=0)
        if wire:
            # SeACo inline hints are whitespace-delimited. Passing a multi-word
            # English name as a string would turn its ordinary component words
            # into independent hints. Keep atomic aliases for that backend and
            # preserve complete phrases for Whisper's prompt encoder.
            terms = tuple(w for w in wire['hotwords'] if self.mode != 'seaco_hotwords' or _seaco_atomic_hint(w))
            result.update(effective_term_count=len(terms), omitted_context_terms=len(wire['hotwords']) - len(terms),
                          omitted_phrase_terms=sum(any(c.isspace() for c in w) for w in wire['hotwords']) if self.mode == 'seaco_hotwords' else 0)
            if terms:
                result['context_decode_attempted'] = True
                try:
                    candidate = self.decoder.decode(path, language=language,
                        hotwords=terms if self.mode == 'seaco_hotwords' else (),
                        prompt=', '.join(terms) if self.mode == 'whisper_prompt' else '')
                    candidate_text = candidate.get('text') if isinstance(candidate, dict) else None
                    if not isinstance(candidate_text, str):
                        raise ValueError('Invalid context candidate')
                    decision = select_context_candidate(text, candidate_text, terms)
                    result.update(text=decision['text'],
                        raw_text=candidate.get('raw_text', candidate_text) if decision['selected'] == 'context' else result['raw_text'],
                        context_applied=True, context_decode_performed=True,
                        context_decision=decision['reason'], selected_candidate=decision['selected'],
                        guard_version=decision['guard_version'], changed_fraction=decision['changed_fraction'])
                except (OSError, ValueError, RuntimeError) as exc:
                    # Do not retry or rewrite. A failed optional decode leaves
                    # the completed unbiased draft available and clearly marked.
                    result.update(context_applied=False, context_decode_performed=False,
                        context_decision='context_decode_failed_keep_unbiased', selected_candidate='baseline',
                        context_error_type=type(exc).__name__)
            else:
                result.update(context_applied=False, context_decision='empty_effective_term_list', selected_candidate='baseline')
        result['text'] = self.normalize(result['text'])
        result['text_normalization'] = 'configured_display_only' if result['text'] != result['raw_text'] else 'none'
        result['latency_s'] = time.perf_counter() - started
        return result


class SeacoContextDecoder:
    """Inject an initialized FunASR SeACo model; no model loading in this class."""
    def __init__(self, model: Any, *, model_id: str, revision: str):
        self.model, self.model_id, self.revision = model, model_id, revision

    def decode(self, path: Path, *, language: str | None = None,
               hotwords: tuple[str, ...] = (), prompt: str = '') -> dict:
        if language not in {None, 'zh'}:
            raise ValueError('SeACo backend is not an English-only recognizer')
        if prompt:
            raise ValueError('SeACo does not accept a Whisper prompt')
        if any(not _seaco_atomic_hint(word) for word in hotwords):
            raise ValueError('SeACo hints must stay in its plain inline parser branch')
        output = self.model.generate(input=str(path), cache={}, batch_size=1, hotword=' '.join(hotwords))
        if not isinstance(output, list) or len(output) != 1 or not isinstance(output[0].get('text'), str):
            raise ValueError('Invalid FunASR output')
        text = output[0]['text']
        return {'text': text, 'raw_text': text, 'language': 'zh'}


class WhisperContextDecoder:
    """Inject a loaded Hugging Face Whisper model and processor, on its device.

    Actual acoustic performance and runtime of this optional adapter still need
    model testing. The software suite tests the request-scoped decoder contract.
    """
    def __init__(self, model: Any, processor: Any, *, model_id: str, revision: str):
        self.model, self.processor, self.model_id, self.revision = model, processor, model_id, revision

    def decode(self, path: Path, *, language: str | None = None,
               hotwords: tuple[str, ...] = (), prompt: str = '') -> dict:
        import wave
        import numpy as np
        import torch
        if hotwords:
            raise ValueError('Use Whisper prompt projection instead of SeACo hotwords')
        with wave.open(str(path), 'rb') as wav:
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2').astype('float32') / 32768
        inputs = self.processor(samples, sampling_rate=16000, return_attention_mask=True, return_tensors='pt')
        options: dict[str, Any] = {'task': 'transcribe', 'num_beams': 5, 'do_sample': False,
            'return_timestamps': False, 'max_new_tokens': 224}
        if language is not None:
            options['language'] = language
        if prompt:
            prompt_ids = self.processor.get_prompt_ids(prompt, return_tensors='pt')
            if len(prompt_ids) > 192:
                raise ValueError('Actual model-token prompt budget exceeded')
            options['prompt_ids'] = prompt_ids.to(self.model.device)
        with torch.inference_mode():
            ids = self.model.generate(inputs.input_features.to(device=self.model.device, dtype=self.model.dtype),
                attention_mask=inputs.attention_mask.to(self.model.device), **options)
        text = self.processor.batch_decode(ids, skip_special_tokens=True)[0].strip()
        return {'text': text, 'raw_text': text, 'language': language or 'unknown'}
