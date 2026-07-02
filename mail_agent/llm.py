"""Thin Ollama client. Uses /api/chat with a JSON schema so the model is
grammar-constrained to valid output — no prompt-and-pray parsing."""

from __future__ import annotations

import json

import httpx


class OllamaClient:
    def __init__(self, base_url: str, model: str, http: httpx.Client | None = None):
        self.model = model
        self._http = http or httpx.Client(base_url=base_url, timeout=httpx.Timeout(180, connect=5))

    def chat_json(self, system: str, user: str, schema: dict) -> dict:
        resp = self._http.post(
            "/api/chat",
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "format": schema,
                "stream": False,
                # Deterministic output; 4K context keeps the KV cache small
                # enough for a 16GB no-GPU box.
                "options": {"temperature": 0, "num_ctx": 4096},
            },
        )
        resp.raise_for_status()
        return json.loads(resp.json()["message"]["content"])
