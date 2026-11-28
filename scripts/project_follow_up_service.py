"""Serve the experimental evidence classifier on an authorized CUDA worker."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urlsplit


ENGINE = "qwen-project-selector-v1"
SYSTEM = (
    "判断考生是否描述了自己亲自做过的具体技术改动或验证。"
    "A=有个人具体行动，可以追问技术细节。B=没有个人具体行动，应先问他具体做了什么。"
    "只说技术栈、团队成果、参与或态度选 B。只回答 A 或 B。"
)
EXAMPLES = (
    ("我写了文件哈希校验，并用损坏文件观察告警。", "A"),
    ("我做过一点模型相关工作，和同学一起完成。", "B"),
    ("我把排序改成稳定排序，回放得分相同的用例。", "A"),
    ("记不清细节了，最后效果应该提升了不少。", "B"),
)


def capacities() -> dict[int, tuple[int, int]]:
    data = subprocess.check_output([
        "nvidia-smi", "--query-gpu=index,memory.total,memory.free", "--format=csv,noheader,nounits",
    ], text=True, timeout=5)
    cards = (tuple(int(field) for field in line.split(",")) for line in data.splitlines())
    return {gpu: (free, total) for gpu, total, free in cards}


def select_gpu() -> int:
    samples = []
    for index in range(5):
        if index:
            sleep(2)
        samples.append(capacities())
    # Keep enough space to load the verified 0.5B model while retaining 50% free.
    headroom = {
        gpu: min(sample[gpu][0] - sample[gpu][1] / 2 for sample in samples)
        for gpu in samples[0] if all(gpu in sample for sample in samples)
    }
    if not headroom or max(headroom.values()) < 2300:
        raise SystemExit("No GPU can load the model while preserving 50% free memory in all five checks.")
    gpu = max(headroom, key=headroom.__getitem__)
    print(json.dumps({"event": "gpu_preflight", "gpu": gpu, "samples": [sample[gpu] for sample in samples]}), flush=True)
    return gpu


class GpuUnavailable(RuntimeError):
    pass


def require_headroom(gpu: int) -> int:
    free, total = capacities()[gpu]
    if free * 2 < total:
        raise GpuUnavailable("GPU dropped below 50% free memory")
    return free


class Selector:
    def __init__(self, model_dir: Path, gpu: int):
        os.environ["CUDA_VISIBLE_DEVICES"] = str(gpu)
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.gpu = gpu
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False)
        require_headroom(gpu)
        self.model = AutoModelForCausalLM.from_pretrained(
            model_dir, torch_dtype=torch.float16, local_files_only=True, trust_remote_code=False,
            attn_implementation="eager",
        ).eval().to("cuda:0")
        self.label_ids = [self.tokenizer.encode(label, add_special_tokens=False) for label in ("A", "B")]
        if any(len(ids) != 1 for ids in self.label_ids):
            raise RuntimeError("Selector labels must each be one token")
        self.label_ids = [ids[0] for ids in self.label_ids]
        require_headroom(gpu)

    def choose(self, text: str) -> str:
        turns = [{"role": "system", "content": SYSTEM}]
        for example, label in EXAMPLES:
            turns.extend(({"role": "user", "content": example}, {"role": "assistant", "content": label}))
        turns.append({"role": "user", "content": text})
        prompt = self.tokenizer.apply_chat_template(turns, tokenize=False, add_generation_prompt=True)
        tokens = self.tokenizer(prompt, return_tensors="pt").to("cuda:0")
        with self.torch.inference_mode():
            logits = self.model(**tokens, use_cache=False).logits[0, -1]
            index = int(logits[self.label_ids].argmax().item())
        return ("verification", "clarify")[index]


class SelectorServer(HTTPServer):
    def __init__(self, port: int, selector: Selector, token: str, *, handler=None):
        super().__init__(("127.0.0.1", port), handler or SelectorHandler)
        self.selector = selector
        self.token = token
        self.stopping = False
        self.timeout = 1.0

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3.0)
        return connection, address


class SelectorHandler(BaseHTTPRequestHandler):
    server: SelectorServer
    token_header = "X-Retest-LLM-Token"

    def log_message(self, *args):
        pass

    def _json(self, status: int, payload: dict):
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _authorized(self) -> bool:
        try:
            host = urlsplit("//" + self.headers.get("Host", "")).hostname
        except ValueError:
            host = None
        token = self.headers.get(self.token_header, "").encode("utf-8")
        if host != "127.0.0.1" or self.headers.get("Origin") or not secrets.compare_digest(token, self.server.token.encode("utf-8")):
            self._json(403, {"error": "unauthorized"})
            return False
        return True

    def do_GET(self):
        if not self._authorized():
            return
        if self.path == "/health":
            self._json(200, {"status": "ready", "engine": ENGINE})
        else:
            self._json(404, {"error": "unknown_route"})

    def _request_text(self, route: str, minimum: int, maximum: int) -> str | None:
        # Closing a POST with a small unread body can reset the connection before the error reaches the caller.
        raw = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if 0 < length <= 2048:
                raw = self.rfile.read(length)
        except (ValueError, TimeoutError):
            pass
        if not self._authorized():
            return None
        if self.path != route:
            self._json(404, {"error": "unknown_route"})
            return None
        try:
            if raw is None or self.headers.get_content_type() != "application/json":
                raise ValueError
            request = json.loads(raw)
            if not isinstance(request, dict) or request.keys() != {"text"}:
                raise ValueError
            text = request["text"]
            if not isinstance(text, str) or not minimum <= len(text) <= maximum or text != text.strip() or "\0" in text:
                raise ValueError
        except (ValueError, RecursionError):
            self._json(400, {"error": "invalid_text"})
            return None
        return text

    def do_POST(self):
        text = self._request_text("/v1/project-follow-up", 10, 120)
        if text is None:
            return
        gpu = self.server.selector.gpu
        try:
            require_headroom(gpu)
            started = monotonic()
            decision = self.server.selector.choose(text)
            elapsed_ms = round((monotonic() - started) * 1000)
            free_mib = require_headroom(gpu)
        except (GpuUnavailable, RuntimeError, KeyError, OSError, subprocess.SubprocessError):
            self.server.stopping = True
            self._json(503, {"error": "gpu_unavailable"})
            return
        print(json.dumps({"event": "selected", "decision": decision, "model_ms": elapsed_ms, "free_mib": free_mib}), flush=True)
        self._json(200, {"engine": ENGINE, "decision": decision})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=26849)
    parser.add_argument("--duration", type=int, default=180)
    args = parser.parse_args()
    token = os.environ.get("RETEST_LLM_TOKEN", "")
    if not token or not (args.model_dir / "model.safetensors").is_file() or not 1 <= args.duration <= 300:
        parser.error("Set a token, pass a verified model snapshot and use a duration of 1 to 300 seconds.")
    gpu = select_gpu()
    started = monotonic()
    selector = Selector(args.model_dir, gpu)
    with SelectorServer(args.port, selector, token) as server:
        print(json.dumps({"event": "ready", "engine": ENGINE, "gpu": gpu,
                          "load_ms": round((monotonic() - started) * 1000)}), flush=True)
        deadline = monotonic() + args.duration
        while not server.stopping and monotonic() < deadline:
            server.handle_request()


if __name__ == "__main__":
    main()
