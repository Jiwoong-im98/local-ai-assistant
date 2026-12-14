"""내 문서 검색 Tool (search_documents). 색인은 memory/doc_index.DocIndex가 한다.

- 허용 폴더(문서·다운로드·바탕화면 등) 안의 문서 내용에서 질문과 가까운 부분을 찾아 발췌를 돌려준다.
- 읽기만 한다. 발췌는 개인정보를 가린 뒤 넘긴다 (security/redact). 로그에는 개수만.
"""
from __future__ import annotations

import logging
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
            r = redact(" ".join(h.text.split())[:EXCERPT_CHARS])
            hidden += r.total
            lines.append(f"{i}. [{display_path(h.path, index.roots)}] {r.text}")
        head = f"내 문서 검색 결과 ({status}):"
        if hidden:
            head += f" 개인정보 {hidden}개는 가렸어요."
        return ToolResult(True, True, head + "\n" + "\n".join(lines),
                          {"files": [display_path(h.path, index.roots) for h in hits]})

    return [ToolSpec("search_documents",
                     "사용자 PC의 문서(문서·다운로드·바탕화면 폴더의 txt·md·docx·hwpx 등) '내용'에서 질문과 관련된 부분을 찾는다. "
                     "'내 문서에서 예산 정리한 거 찾아 줘', '자기소개서에 뭐라고 썼지?' 같은 요청에 사용. "
                     "파일 '이름'으로 찾을 때는 search_files를 쓴다.",
                     DocSearchArgs, RiskLevel.LOW, search_documents, 15)]
