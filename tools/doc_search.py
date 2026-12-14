"""내 문서 검색 Tool (search_documents). 색인은 memory/doc_index.DocIndex가 한다.

- 허용 폴더(문서·다운로드·바탕화면 등) 안의 문서 내용에서 질문과 가까운 부분을 찾아 발췌를 돌려준다.
- 읽기만 한다. 발췌는 개인정보를 가린 뒤 넘긴다 (security/redact). 로그에는 개수만.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from pydantic import Field

from agent.schemas import RiskLevel, ToolArgs, ToolResult, ToolSpec
from security.redact import redact

log = logging.getLogger(__name__)
EXCERPT_CHARS = 300


class DocSearchArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=200, description="찾을 내용·주제 (예: '분기 예산', '자기소개서 지원 동기')")


def display_path(path: str, roots: list[Path]) -> str:
    """C:\\Users\\me\\OneDrive\\Desktop\\a\\b.md → 바탕화면\\a\\b.md"""
    from security.allowlist import ROOT_ALIASES, ROOT_KO
    p = Path(path)
    for r in roots:
        try:
            rel = p.relative_to(r)
        except ValueError:
            continue
        alias = next((a for a, name in ROOT_ALIASES.items() if name.lower() == r.name.lower()), None)
        return str(Path(ROOT_KO.get(alias, r.name)) / rel)
    return p.name


_VERBISH = re.compile(r"(?:지|야|줘|해|어|까|니|요|냐|다)$")
# 동사·어미 꼴('나눠', '놨었지', '정리했던')은 문서에 그대로 없을 수 있어 '없는 낱말'로 치지 않는다
# (실측: '※ 나눠가 없음' 표시 때문에 '권한 단계 0~3'이 있는데도 '명시되어 있지 않다'고 답함)
_VERB_FORM = re.compile(r"(?:었|았|했|겠|였)|[어아워줘봐해돼져눠놔둬와]$|(?:는지|던|은지|을까)$")
_ASK_WORDS = {"뭐라고", "어떻게", "무엇", "무슨", "뭐였지", "언제", "어디", "누구", "정리", "요약", "찾아줘", "알려줘",
              "있는지", "썼는지", "적었는지", "얼마", "얼마나"}


def missing_words(query: str, texts: list[str]) -> list[str]:
    """질문의 핵심 낱말 중 어느 발췌(파일 이름 포함)에도 없는 것.
    실측 (2026-12-14): 자기소개서에 '지원 동기'가 없는데 모델이 성장 과정을 지원 동기처럼 답함 → 없다는 사실을 함께 넘긴다."""
    from memory.doc_index import _words
    low = " ".join(texts).lower()
    out = []
    for w in dict.fromkeys(_words(query)):
        if w in _ASK_WORDS or (_VERBISH.search(w) and len(w) <= 3) or _VERB_FORM.search(w):
            continue
        stem = w[:-1] if len(w) > 2 and w[-1] in "에의을를이가은는도로와과" else w
        if w not in low and stem not in low:
            out.append(w)
    return out


def excerpt(text: str, query: str, size: int = EXCERPT_CHARS) -> str:
    """질문 낱말이 처음 나오는 곳을 중심으로 size자. 실측 (2026-12-14): 앞 300자만 보여 주니 조각 뒤쪽의
    '권한 단계는 0~3' 문장이 잘려 모델이 '명시되어 있지 않다'고 답함."""
    from memory.doc_index import _words
    flat = " ".join(text.split())
    if len(flat) <= size:
        return flat
    low = flat.lower()
    words = list(dict.fromkeys(_words(query)))
    pairs = [f"{a} {b}" for a, b in zip(words, words[1:])]
    pos = next((low.find(x) for x in pairs + words if low.find(x) >= 0), 0)
    start = max(0, min(pos - size // 4, len(flat) - size))
    return ("…" if start else "") + flat[start:start + size] + ("…" if start + size < len(flat) else "")


def make_specs(index) -> list[ToolSpec]:
    if index is None:          # 문서 검색 꺼짐 (DOC_SEARCH=false)
        return []

    def search_documents(a: DocSearchArgs) -> ToolResult:
        hits = index.search(a.query)
        status = index.status()
        log.info("문서 검색 결과 %d개", len(hits))
        if not hits:
            msg = "관련 문서를 찾지 못했어요."
            if index.indexing:
                msg += f" 아직 문서를 읽는 중이라 나중에 다시 찾으면 나올 수 있어요 ({status})."
            return ToolResult(True, True, msg + " (찾는 곳: 문서·다운로드·바탕화면의 txt·md·csv·docx·hwpx)")
        lines, hidden = [], 0
        for i, h in enumerate(hits, 1):
            r = redact(excerpt(h.text, a.query))
            hidden += r.total
            gone = missing_words(a.query, [h.text + " " + h.path])     # 폴더 이름도 ('고라_AI비서_문서\…')
            note = f" ※ 이 발췌에는 {'·'.join(repr(w) for w in gone)}이(가) 없음" if gone else ""
            lines.append(f"{i}. [{display_path(h.path, index.roots)}] {r.text}{note}")
        head = f"내 문서 검색 결과 ({status}):"
        if hidden:
            head += f" 개인정보 {hidden}개는 가렸어요."
        gone = missing_words(a.query, [h.text + " " + h.path for h in hits])
        asked = missing_words(a.query, [])          # 핵심 낱말 전체
        if gone and len(gone) * 2 > len(asked):     # 절반 넘게 없을 때만 '찾지 못했다' (하나만 빠졌다고 다 버리지 않게)
            head += (f"\n주의: {', '.join(repr(w) for w in gone)}이(가) 들어간 부분은 문서에 없었어요. "
                     "아래는 뜻이 가까운 발췌일 뿐이니, 그 내용은 찾지 못했다고 먼저 말하세요.")
        elif any(missing_words(a.query, [h.text + " " + h.path]) for h in hits):
            head += "\n주의: ※ 표시가 붙은 발췌에는 물은 낱말이 없어요. 그 발췌를 물은 내용이라고 답하지 마세요."
        return ToolResult(True, True, head + "\n" + "\n".join(lines),
                          {"files": [display_path(h.path, index.roots) for h in hits]})

    return [ToolSpec("search_documents",
                     "사용자 PC의 문서(문서·다운로드·바탕화면 폴더의 txt·md·docx·hwpx 등) '내용'에서 질문과 관련된 부분을 찾는다. "
                     "'내 문서에서 예산 정리한 거 찾아 줘', '자기소개서에 뭐라고 썼지?' 같은 요청에 사용. "
                     "파일 '이름'으로 찾을 때는 search_files를 쓴다.",
                     DocSearchArgs, RiskLevel.LOW, search_documents, 15)]
