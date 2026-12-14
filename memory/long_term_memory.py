"""장기 기억 검색 (FR-53): 질문과 관련된 기억만 고른다.

키워드 방식 (TRD §9 "키워드 검색부터"). FTS5 대신 파이썬에서 매칭하는 이유 (memory-design.md):
- 기본 토크나이저(unicode61)는 띄어쓰기 단위라 "재즈를"과 "재즈"가 다른 단어가 된다.
- trigram 토크나이저는 3글자 이상만 찾을 수 있어 "아침", "음악" 같은 두 글자 단어를 놓친다.
- 기억은 많아야 수백 개라 매 턴 전체를 훑어도 1ms 수준이다.

의미 검색 (2026-12-14 추가): 임베딩(embeddinggemma, CPU)으로 '노래 추천해줘' ↔ '재즈 음악을 좋아해'처럼
단어가 달라도 뜻이 가까운 기억을 찾는다. 키워드 점수 + 4 × 유사도로 순위를 매기고, 둘 중 하나라도 기준을 넘으면 후보.

키워드 방법: 단어에서 조사를 떼고(아침엔→아침), 흔한 말(나, 좀, 해줘 …)을 빼고, 두 글자 이상 줄기가
기억 문장 안에 있는지(또는 기억의 줄기가 질문 안에 있는지) 본다. 겹치는 줄기가 많을수록 점수가 높다.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Callable

from database.memories import Memory, MemoryRepository
from database.memory_vectors import content_hash
from memory.embedder import cosine

log = logging.getLogger(__name__)

# 긴 것부터 떼야 "에서는"이 "는"으로 잘리지 않는다
_JOSA = sorted("""은 는 이 가 을 를 에 의 도 만 랑 와 과 로 엔 께 서 요
에서 으로 에게 한테 까지 부터 처럼 보다 이랑 하고 라고 이나 에는 에선 으론 이라 이란 이요 에도 으로는 에서는 에게서 한테서
이라도 이라고 이에요 예요 이야 야""".split(), key=len, reverse=True)

_STOP = set("""나 내 너 저 제 우리 저희 좀 지금 오늘 그냥 진짜 정말 너무 아주 그거 이거 저거 그것 이것 뭐 뭐야 뭐지 뭘
어떻게 어때 언제 어디 누구 왜 있어 없어 있다 없다 해줘 해 줘 하자 할래 알려줘 알려 말해줘 틀어줘 켜줘 꺼줘 열어줘
기억 기억해 기억해줘 기억해둬 외워 외워줘 잊지 잊지마 메모 메모해 혹시 그리고 근데 그래서 하나 한번 다시 이제 요즘
거 것 수 때 좋아 좋아해 싫어 싫어해 해요 했어 했던 하는 해서 주세요 줄래 있나 없나 같아 같은 많이 조금""".split())

_WORD = re.compile(r"[0-9A-Za-z가-힣]+")


def stems(text: str) -> set[str]:
    """검색에 쓸 줄기 집합. 두 글자 이상, 흔한 말 제외."""
    out: set[str] = set()
    for w in _WORD.findall(text.lower()):
        if w in _STOP:
            continue
        stem = w
        for j in _JOSA:
            if stem.endswith(j) and len(stem) - len(j) >= 2:
                stem = stem[: -len(j)]
                break
        if len(stem) >= 2 and stem not in _STOP:
            out.add(stem)
    return out


@dataclass(frozen=True)
class ScoredMemory:
    memory: Memory
    score: int                      # 겹친 줄기 수 (키워드)
    matched: tuple[str, ...]
    similarity: float = 0.0         # 의미 유사도 (임베딩 코사인, 의미 검색을 쓸 때만)

    @property
    def rank(self) -> float:
        return self.score + SEMANTIC_WEIGHT * self.similarity


# 의미 검색 기준 (embeddinggemma 실측 2026-12-14, 기억 20개·질문 34개, memory-design.md):
# '안녕 고라야'·'잘 자' 같은 상관없는 말도 1등이 0.32~0.33까지 나와 기준 하나로는 못 거른다.
# → 기억이 5개 이상이면 '유사도 ≥ 0.30 그리고 전체 기억 평균보다 0.12 이상 높음'. 적으면 평균이 의미 없어 0.34 하나만.
#   결과: 관련 질문 13/18 찾음, 상관없는 질문 0/16 (키워드만: 6/18, 0/16)
SIM_THRESHOLD = 0.30
SIM_GAP = 0.12
SIM_THRESHOLD_FEW = 0.36   # ONNX int8 실측: 상관없는 질문 1등 최대 0.335
FEW_MEMORIES = 5
SEMANTIC_WEIGHT = 4.0
RETRY_AFTER_S = 300.0


class LongTermMemory:
    """키워드 + (있으면) 의미 검색. 임베딩 서버가 안 되면 키워드만 쓴다 (대화는 멈추지 않음)."""

    def __init__(self, repo: MemoryRepository, *, top_k: int = 3, min_score: int = 1,
                 embedder=None, vectors=None, sim_threshold: float = SIM_THRESHOLD,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.repo = repo
        self.top_k = top_k
        self.min_score = min_score
        self.embedder = embedder          # memory.embedder.OllamaEmbedder 같은 것 (embed_query, embed_docs)
        self.vectors = vectors            # database.memory_vectors.MemoryVectorRepository (없으면 메모리에만)
        self.sim_threshold = sim_threshold
        self.clock = clock
        self._cache: dict[int, tuple[str, list[float]]] | None = None
        self._down_until = 0.0
        self.last_mode = "keyword"        # 이번 검색이 실제로 쓴 방식 (화면·로그용)

    # -------------------------------------------------------------- 의미 검색

    def semantic_ready(self) -> bool:
        return self.embedder is not None and self.clock() >= self._down_until

    def _doc_vectors(self, memories: list[Memory]) -> dict[int, list[float]]:
        model = getattr(self.embedder, "model", "embed")
        if self._cache is None:
            self._cache = self.vectors.load(model) if self.vectors is not None else {}
        missing = [m for m in memories
                   if self._cache.get(m.id, ("", None))[0] != content_hash(m.content)]
        if missing:
            vecs = self.embedder.embed_docs([m.content for m in missing])
            items = [(m.id, content_hash(m.content), v) for m, v in zip(missing, vecs)]
            for mid, h, v in items:
                self._cache[mid] = (h, v)
            if self.vectors is not None:
                self.vectors.save(model, items)
                self.vectors.prune({m.id for m in memories})
            log.info("기억 벡터 %d개 계산", len(items))
        return {m.id: self._cache[m.id][1] for m in memories}

    def _similarities(self, query: str, memories: list[Memory]) -> dict[int, float]:
        if not memories or not self.semantic_ready():
            return {}
        try:
            docs = self._doc_vectors(memories)
            q = self.embedder.embed_query(query)
        except Exception as e:  # noqa: BLE001 - Ollama 꺼짐·모델 없음 → 잠시 키워드만
            self._down_until = self.clock() + RETRY_AFTER_S
            log.warning("의미 검색을 잠시 끕니다 (%s). 키워드 검색만 사용", type(e).__name__)
            return {}
        self.last_mode = "semantic"
        sims = {mid: cosine(q, v) for mid, v in docs.items()}
        if len(sims) >= FEW_MEMORIES:
            mean = sum(sims.values()) / len(sims)
            return {mid: s if s - mean >= SIM_GAP else 0.0 for mid, s in sims.items()}
        return {mid: s if s >= SIM_THRESHOLD_FEW else 0.0 for mid, s in sims.items()}

    def warm(self) -> None:
        """시작할 때 백그라운드에서: 임베딩 모델을 올리고 기억 벡터를 미리 계산 (첫 대화가 느려지지 않게)."""
        if self.semantic_ready():
            self._similarities("안녕", self.repo.list() or [])
            if self._cache is None and self.embedder is not None:
                try:
                    self.embedder.embed_query("안녕")
                except Exception:  # noqa: BLE001
                    pass

    # -------------------------------------------------------------- 검색

    def search(self, query: str, *, limit: int | None = None) -> list[ScoredMemory]:
        self.last_mode = "keyword"
        q_stems = stems(query)
        q_text = query.lower().replace(" ", "")
        if not q_stems and not q_text:
            return []
        memories = self.repo.list()
        sims = self._similarities(query, memories)
        scored = []
        for m in memories:
            m_text = m.content.lower()
            m_flat = m_text.replace(" ", "")
            hit = {s for s in q_stems if s in m_flat}                 # 질문 줄기가 기억 안에
            hit |= {s for s in stems(m_text) if s in q_text}          # 기억 줄기가 질문 안에 (붙여 쓴 말)
            sim = sims.get(m.id, 0.0)
            if len(hit) >= self.min_score or sim >= self.sim_threshold:
                scored.append(ScoredMemory(m, len(hit), tuple(sorted(hit)), round(sim, 3)))
        scored.sort(key=lambda s: (s.rank, s.memory.updated_at), reverse=True)
        return scored[: limit or self.top_k]
