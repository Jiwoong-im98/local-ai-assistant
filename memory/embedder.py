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


# --------------------------------------------------------------------------- 프로세스 안 ONNX (기본)

ONNX_REPO = "onnx-community/embeddinggemma-300m-ONNX"
ONNX_FILE = "onnx/model_quantized.onnx"           # int8, 309MB (+ .onnx_data)


class OnnxEmbedder:
    """embeddinggemma를 Ollama 없이 고라 프로세스 안에서 CPU로 돌린다.

    실측 (2026-12-14): Ollama로 돌리면 이 PC의 Ollama가 모델을 하나만 올려 두어 대화 모델이 밀려나 응답이 멈췄다.
    ONNX(int8)는 질문 1개 0.14초, 로드 0.5초, 품질은 Ollama 판과 같은 수준 (관련 14/18, 상관없음 0/16).
    새 패키지 없음 (onnxruntime·tokenizers·huggingface_hub는 음성 엔진이 이미 씀). 모델 파일은 처음 쓸 때 내려받는다.
    """

    model = "onnx-embeddinggemma-int8"     # 벡터 캐시 구분용 (Ollama 판 벡터와 섞이지 않게)

    def __init__(self, repo: str = ONNX_REPO, onnx_file: str = ONNX_FILE, threads: int = 4) -> None:
        import threading
        self.repo = repo
        self.onnx_file = onnx_file
        self.threads = threads
        self._session = None
        self._tok = None
        self._lock = threading.Lock()

    def _load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            import onnxruntime as ort
            from huggingface_hub import hf_hub_download
            from tokenizers import Tokenizer

            def get(name: str) -> str:
                try:
                    return hf_hub_download(self.repo, name, local_files_only=True)
                except Exception:  # noqa: BLE001 - 처음이면 내려받기
                    return hf_hub_download(self.repo, name)

            path = get(self.onnx_file)
            get(self.onnx_file + "_data")
            tok = Tokenizer.from_file(get("tokenizer.json"))
            tok.enable_truncation(256)
            tok.enable_padding()
            so = ort.SessionOptions()
            so.intra_op_num_threads = self.threads
            self._session = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
            self._tok = tok

    def _embed(self, texts: list[str]) -> list[list[float]]:
        import numpy as np
        self._load()
        enc = self._tok.encode_batch(texts)
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        outs = self._session.run(None, {"input_ids": ids, "attention_mask": mask})
        vecs = outs[1] if len(outs) > 1 else outs[0]       # sentence_embedding
        vecs = vecs / np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs.astype("float32").tolist()

    def embed_query(self, text: str) -> list[float]:
        return self._embed([QUERY_PREFIX + text])[0]

    def embed_docs(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 16):
            out += self._embed([DOC_PREFIX + t for t in texts[i:i + 16]])
        return out


def make_embedder(setting: str, ollama_host: str):
    """MEMORY_EMBED_MODEL: 'onnx'(기본, 프로세스 안) / 'ollama:모델이름' / ''(끔, 키워드만)."""
    s = (setting or "").strip()
    if not s or s.lower() in {"off", "none", "0", "false"}:
        return None
    if s.lower().startswith("ollama:"):
        return OllamaEmbedder(ollama_host, s.split(":", 1)[1].strip() or "embeddinggemma")
    return OnnxEmbedder()
