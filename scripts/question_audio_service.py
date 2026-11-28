"""Render Mandarin question audio using the server's existing eSpeak NG library."""
from __future__ import annotations

import argparse
import ctypes as c
import gzip
import io
import json
import os
import wave
from ctypes.util import find_library
from time import monotonic

from project_follow_up_service import SelectorHandler, SelectorServer


ENGINE = "espeak-ng-cmn-v1"
AUDIO_OUTPUT_SYNCHRONOUS = 2
INITIALIZE_DONT_EXIT = 0x8000
POSITION_CHARACTER = 1
CHARS_UTF8 = 1
END_PAUSE = 0x1000
PCM_CALLBACK = c.CFUNCTYPE(c.c_int, c.POINTER(c.c_short), c.c_int, c.c_void_p)


class MandarinSpeech:
    def __init__(self):
        path = find_library("espeak-ng")
        if not path:
            raise RuntimeError("The eSpeak NG shared library is unavailable")
        self.library = c.CDLL(path)
        self.library.espeak_Initialize.argtypes = (c.c_int, c.c_int, c.c_char_p, c.c_int)
        self.library.espeak_SetVoiceByName.argtypes = (c.c_char_p,)
        self.library.espeak_SetSynthCallback.argtypes = (PCM_CALLBACK,)
        self.library.espeak_SetSynthCallback.restype = None
        self.library.espeak_Synth.argtypes = (
            c.c_void_p, c.c_size_t, c.c_uint, c.c_int, c.c_uint, c.c_uint, c.POINTER(c.c_uint), c.c_void_p,
        )
        self.rate = self.library.espeak_Initialize(AUDIO_OUTPUT_SYNCHRONOUS, 0, None, INITIALIZE_DONT_EXIT)
        if self.rate not in {22_050, 24_000} or self.library.espeak_SetVoiceByName(b"cmn") != 0:
            raise RuntimeError("Mandarin voice data are unavailable")
        self.parts: list[bytes] = []
        self.byte_count = 0
        self.limit = self.rate * 30 * 2
        self.callback = PCM_CALLBACK(self._collect)
        self.library.espeak_SetSynthCallback(self.callback)

    def _collect(self, samples, count, _events) -> int:
        if samples and count > 0:
            self.byte_count += count * 2
            if self.byte_count > self.limit:
                return 1
            self.parts.append(c.string_at(samples, count * 2))
        return 0

    def synthesize(self, prompt: str) -> bytes:
        self.parts.clear()
        self.byte_count = 0
        raw = c.create_string_buffer(prompt.encode("utf-8"))
        result = self.library.espeak_Synth(raw, c.sizeof(raw), 0, POSITION_CHARACTER, 0,
                                           CHARS_UTF8 | END_PAUSE, None, None)
        if result != 0 or not self.parts or self.byte_count > self.limit:
            raise RuntimeError("Speech synthesis did not produce bounded audio")
        output = io.BytesIO()
        with wave.open(output, "wb") as audio:
            audio.setparams((1, 2, self.rate, 0, "NONE", "not compressed"))
            audio.writeframes(b"".join(self.parts))
        self.parts.clear()
        return output.getvalue()


class SpeechHandler(SelectorHandler):
    token_header = "X-Retest-TTS-Token"

    def do_GET(self):
        if not self._authorized():
            return
        if self.path == "/health":
            self._json(200, {"status": "ready", "engine": ENGINE})
        else:
            self._json(404, {"error": "unknown_route"})

    def do_POST(self):
        text = self._request_text("/v1/question-audio", 1, 160)
        if text is None:
            return
        started = monotonic()
        try:
            audio = self.server.selector.synthesize(text)
        except RuntimeError:
            self._json(503, {"error": "synthesis_failed"})
            return
        print(json.dumps({"event": "question_audio", "bytes": len(audio),
                          "elapsed_ms": round((monotonic() - started) * 1000)}), flush=True)
        compressed = self.headers.get("Accept-Encoding", "") == "gzip"
        body = gzip.compress(audio, compresslevel=3, mtime=0) if compressed else audio
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(body)))
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=26850)
    parser.add_argument("--duration", type=int, default=180)
    args = parser.parse_args()
    token = os.environ.get("RETEST_TTS_TOKEN", "")
    if not token or not 1 <= args.duration <= 300:
        parser.error("Set RETEST_TTS_TOKEN and a duration of 1 to 300 seconds.")
    speech = MandarinSpeech()
    with SelectorServer(args.port, speech, token, handler=SpeechHandler) as server:
        print(json.dumps({"event": "tts_ready", "engine": ENGINE, "sample_rate": speech.rate}), flush=True)
        deadline = monotonic() + args.duration
        while monotonic() < deadline:
            server.handle_request()


if __name__ == "__main__":
    main()
