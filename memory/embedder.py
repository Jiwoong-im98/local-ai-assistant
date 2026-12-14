"""문장 → 의미 벡터 (Ollama /api/embed, 기본 embeddinggemma).

실측 (2026-12-14, RTX 3060 노트북):
- CPU로 돌린다(num_gpu 0): 질문 1개 0.04초, 기억 100개 3.6초. GPU(VRAM 0.7GB)를 STT·LLM에 양보.
- 'localhost'로 부르면 Windows가 IPv6(::1)를 먼저 시도해 매번 2초가 늦었다 → 127.0.0.1로 바꿔 부른다.
- embeddinggemma는 앞머리 문구를 붙여야 검색 품질이 좋다 (질문: 'task: search result | query: ', 문서: 'title: none | text: ').
"""
from __future__ import annotations

import json
import math
import urllib.request

QUERY_PREFIX = "task: search result | query: "
DOC_PREFIX = "title: none | text: "


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class OllamaEmbedder:
    def __init__(self, host: str = "http://127.0.0.1:11434", model: str = "embeddinggemma",
                 timeout: float = 30.0, use_gpu: bool = False) -> None:
        self.host = host.rstrip("/").replace("://localhost", "://127.0.0.1")
        self.model = model
        self.timeout = timeout
        self.use_gpu = use_gpu

    def _embed(self, texts: list[str]) -> list[list[float]]:
        body = {"model": self.model, "input": texts, "keep_alive": "30m"}
        if not self.use_gpu:
            body["options"] = {"num_gpu": 0}
        req = urllib.request.Request(f"{self.host}/api/embed", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:  # noqa: S310 - 내 PC의 Ollama
            vecs = json.loads(r.read())["embeddings"]
        if len(vecs) != len(texts):
            raise ValueError("임베딩 개수가 맞지 않음")
        return vecs

    def embed_query(self, text: str) -> list[float]:
        return self._embed([QUERY_PREFIX + text])[0]

    def embed_docs(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            out += self._embed([DOC_PREFIX + t for t in texts[i:i + 64]])
        return out
