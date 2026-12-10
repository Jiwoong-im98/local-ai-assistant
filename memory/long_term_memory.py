"""장기 기억 검색 (FR-53): 질문과 관련된 기억만 고른다.

키워드 방식 (TRD §9 "키워드 검색부터"). FTS5 대신 파이썬에서 매칭하는 이유 (memory-design.md):
- 기본 토크나이저(unicode61)는 띄어쓰기 단위라 "재즈를"과 "재즈"가 다른 단어가 된다.
- trigram 토크나이저는 3글자 이상만 찾을 수 있어 "아침", "음악" 같은 두 글자 단어를 놓친다.
- 기억은 많아야 수백 개라 매 턴 전체를 훑어도 1ms 수준이다.

방법: 단어에서 조사를 떼고(아침엔→아침), 흔한 말(나, 좀, 해줘 …)을 빼고, 두 글자 이상 줄기가
기억 문장 안에 있는지(또는 기억의 줄기가 질문 안에 있는지) 본다. 겹치는 줄기가 많을수록 점수가 높다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from database.memories import Memory, MemoryRepository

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
    score: int
    matched: tuple[str, ...]


class LongTermMemory:
    def __init__(self, repo: MemoryRepository, *, top_k: int = 3, min_score: int = 1) -> None:
        self.repo = repo
        self.top_k = top_k
        self.min_score = min_score

    def search(self, query: str, *, limit: int | None = None) -> list[ScoredMemory]:
        q_stems = stems(query)
        q_text = query.lower().replace(" ", "")
        if not q_stems and not q_text:
            return []
        scored = []
        for m in self.repo.list():
            m_text = m.content.lower()
            m_flat = m_text.replace(" ", "")
            hit = {s for s in q_stems if s in m_flat}                 # 질문 줄기가 기억 안에
            hit |= {s for s in stems(m_text) if s in q_text}          # 기억 줄기가 질문 안에 (붙여 쓴 말)
            if len(hit) >= self.min_score:
                scored.append(ScoredMemory(m, len(hit), tuple(sorted(hit))))
        scored.sort(key=lambda s: (s.score, s.memory.updated_at), reverse=True)
        return scored[: limit or self.top_k]
