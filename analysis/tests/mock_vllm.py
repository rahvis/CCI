"""A stand-in for the vLLM completions endpoint used by the audit tests and by dry runs (no model, no GPU).

POST /v1/completions with ``echo`` and ``logprobs`` returns word-level tokens whose concatenation is the prompt (after a ``<bos>``) and a deterministic
pseudo log-probability per token (a function of the prompt and position), so the scorer, the audit log and the verifier can be exercised end to end.
``fail_first`` makes the first N requests fail with HTTP 500 (retry logging); ``fail_range=(a, b)`` the requests numbered a..b. GET /version and /v1/models answer like vLLM.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_TOKEN = re.compile(r"[ ]?[^\s:]+|:|\n| ")


def tokens_of(prompt: str):
    toks = _TOKEN.findall(prompt)
    assert "".join(toks) == prompt, "mock tokenizer must reproduce the prompt"
    return ["<bos>"] + toks


def logprob(prompt: str, i: int) -> float:
    h = int(hashlib.sha256(f"{prompt}|{i}".encode()).hexdigest()[:8], 16)
    return -0.25 - (h % 6000) / 1000.0


class MockVLLM:
    def __init__(self, fail_first: int = 0, model: str = "gemma-1b", fail_range=None):
        self.fail_first, self.model, self.fail_range = fail_first, model, fail_range     # fail_range = (first, last): requests number first..last answer HTTP 500
        self.requests = 0
        self.lock = threading.Lock()
        owner = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _send(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/version":
                    self._send(200, {"version": "0.0.mock"})
                elif self.path == "/v1/models":
                    self._send(200, {"object": "list", "data": [{"id": owner.model, "object": "model"}]})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n))
                with owner.lock:
                    owner.requests += 1
                    k = owner.requests
                if k <= owner.fail_first or (owner.fail_range and owner.fail_range[0] <= k <= owner.fail_range[1]):
                    self._send(500, {"error": "injected failure"})
                    return
                prompts = body["prompt"] if isinstance(body["prompt"], list) else [body["prompt"]]
                choices, total = [], 0
                for i, p in enumerate(prompts):
                    toks = tokens_of(p)
                    lps = [None] + [logprob(p, j) for j in range(1, len(toks))]
                    choices.append({"index": i, "text": "", "finish_reason": "length",
                                    "logprobs": {"tokens": toks, "token_logprobs": lps, "top_logprobs": [None] * len(toks), "text_offset": list(range(len(toks)))}})
                    total += len(toks)
                time.sleep(0.002)
                self._send(200, {"id": f"cmpl-mock{k:06d}", "object": "text_completion", "created": int(time.time()), "model": owner.model,
                                 "choices": choices, "usage": {"prompt_tokens": total, "total_tokens": total, "completion_tokens": 0}})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1/completions"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()
