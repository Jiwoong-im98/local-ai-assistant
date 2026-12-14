"""기억 관리 (FR-51~53): 명시 저장, 관련 기억만 프롬프트에 넣기, 조회·수정·삭제.

안전 규칙
- **명시적으로 부탁할 때만 저장한다.** LLM이 remember 도구를 불러도, 이번 사용자 말에 "기억해/외워/잊지 마/메모해"
  같은 표현이 없으면 저장하지 않는다 (LLM이 멋대로 사용자 정보를 모으지 못하게).
- 비밀번호·카드번호·주민번호처럼 보이는 내용은 저장하지 않는다 (규칙 8).
- 기억 내용은 로그에 남기지 않는다 (DB에만 저장, DB는 git 제외).
- 기억은 '참고 정보'로 표시해 이번 사용자 말 뒤에 붙인다 (LLM 요청에만, DB에는 저장하지 않음).
"""
from __future__ import annotations

import logging
import re

from pydantic import Field

from agent.schemas import RiskLevel, ToolArgs, ToolResult, ToolSpec
from database.memories import MAX_CONTENT, Memory, MemoryRepository, Source, clean_content
from memory.long_term_memory import LongTermMemory, ScoredMemory

log = logging.getLogger(__name__)

MAX_MEMORIES = 500

# 사용자가 '저장해 달라'고 말한 경우만 (기억나? / 기억이 안 나 는 해당 없음)
EXPLICIT = re.compile(
    r"기억\s*(해|하고|하세요|할래|해\s*줘|해\s*둬|해\s*놔|해\s*주|해\s*줄)|외워|외워\s*둬|잊지\s*(마|말아)|메모\s*해|저장\s*해\s*둬")

SECRET = re.compile(
    r"(비밀\s*번호|패스\s*워드|password|passwd|비번|pin\s*번호|otp|인증\s*번호|보안\s*코드|cvc|cvv|"
    r"카드\s*번호|계좌\s*번호|주민\s*(등록)?\s*번호|여권\s*번호|api\s*key|토큰|token|secret)"
    r"|\d{6}\s*-\s*[1-4]\d{6}"            # 주민번호 형태
    r"|(?:\d[ -]?){13,19}",              # 카드번호처럼 긴 숫자
    re.IGNORECASE)

# 관련 기억은 시스템 프롬프트가 아니라 이번 사용자 말 뒤에 덧붙여 LLM에만 보낸다 (DB에는 원래 말만 저장).
# 실측(memory-design.md): 시스템 프롬프트에 넣으면 4B 모델이 기억을 말로 되풀이하고 도구를 안 부르는 일이 잦았다
# (S7 성공 약 5/10). 사용자 말 옆에 두니 9/10.
NOTE_TEMPLATE = "\n\n(참고 — 이미 알고 있는 사용자 정보: {facts}. 요청을 처리할 때 반영하세요. 관련 없으면 무시하세요.)"

REMEMBER_RULE = (
    "\n- remember 도구는 사용자가 '기억해', '외워', '잊지 마'처럼 저장을 직접 부탁할 때만 씁니다. "
    "내용은 사용자에 대한 사실을 짧은 한 문장으로 적습니다."
)


class RememberArgs(ToolArgs):
    content: str = Field(min_length=1, max_length=200,
                         description="기억할 내용. 사용자에 대한 사실을 짧은 한 문장으로 (예: '아침에는 재즈를 즐겨 듣는다')")


def is_explicit_request(text: str) -> bool:
    return bool(EXPLICIT.search(text or ""))


def looks_secret(text: str) -> bool:
    return bool(SECRET.search(text or ""))


class MemoryManager:
    def __init__(self, repo: MemoryRepository, *, top_k: int = 3, max_memories: int = MAX_MEMORIES,
                 embedder=None, vectors=None) -> None:
        self.repo = repo
        self.search_engine = LongTermMemory(repo, top_k=top_k, embedder=embedder, vectors=vectors)
        self.max_memories = max_memories
        self.current_user_text = ""          # Assistant가 턴마다 넣어 준다 (remember 검사용)
        self.last_used: list[Memory] = []    # 이번 턴 프롬프트에 넣은 기억 (화면 표시용)

    # ------------------------------------------------------------------ 프롬프트

    def begin_turn(self, user_text: str) -> str:
        """이번 턴의 관련 기억을 골라, 사용자 말 뒤에 붙일 참고 글을 돌려준다 (없으면 "")."""
        self.current_user_text = user_text
        try:
            found: list[ScoredMemory] = self.search_engine.search(user_text)
        except Exception:  # noqa: BLE001 - 기억 검색 오류가 대화를 막지 않게
            log.exception("기억 검색 실패")
            found = []
        self.last_used = [s.memory for s in found]
        if not found:
            return ""
        self.repo.mark_used([m.id for m in self.last_used])
        log.info("관련 기억 %d개 사용 (id %s)", len(found), [m.id for m in self.last_used])
        facts = " / ".join(m.content.replace("(", "[").replace(")", "]") for m in self.last_used)
        return NOTE_TEMPLATE.format(facts=facts)

    # ------------------------------------------------------------------ CRUD (GUI·콘솔)

    def add(self, content: str, source: Source = "manual") -> Memory:
        content = clean_content(content)
        if looks_secret(content):
            raise ValueError("비밀번호·카드번호 같은 민감한 정보는 기억하지 않아요.")
        same = self.repo.find_same(content)
        if same is not None:
            return same
        if self.repo.count() >= self.max_memories:
            raise ValueError(f"기억은 {self.max_memories}개까지 저장할 수 있어요. 오래된 기억을 지워 주세요.")
        return self.repo.add(content, source)

    def update(self, memory_id: int, content: str) -> Memory:
        if looks_secret(content):
            raise ValueError("비밀번호·카드번호 같은 민감한 정보는 기억하지 않아요.")
        return self.repo.update(memory_id, content)

    def delete(self, memory_id: int) -> None:
        self.repo.delete(memory_id)

    def list(self) -> list[Memory]:
        return self.repo.list()

    # ------------------------------------------------------------------ 도구

    def _remember(self, args: RememberArgs) -> ToolResult:
        if not is_explicit_request(self.current_user_text):
            return ToolResult(False, False, "사용자가 기억해 달라고 직접 말하지 않아서 저장하지 않았어요.")
        try:
            existed = self.repo.find_same(args.content)
            m = self.add(args.content, "chat")
        except ValueError as e:
            return ToolResult(False, False, str(e))
        if existed is not None:
            return ToolResult(True, True, f"이미 기억하고 있어요 (기억 #{m.id}).", {"content": m.content})
        stored = self.repo.get(m.id)  # 다시 읽어 저장 확인 (FR-24)
        return ToolResult(True, stored.content == m.content, f"기억했어요 (기억 #{m.id}).", {"content": m.content})

    def tool_specs(self) -> list[ToolSpec]:
        return [ToolSpec(
            "remember",
            "사용자가 '기억해', '외워', '잊지 마'처럼 직접 저장을 부탁한 정보를 장기 기억에 저장한다. "
            "부탁하지 않았으면 쓰지 않는다. 민감한 정보(비밀번호·카드번호 등)는 저장하지 않는다.",
            RememberArgs, RiskLevel.LOW, self._remember, timeout_s=5)]


__all__ = ["MemoryManager", "RememberArgs", "REMEMBER_RULE", "MAX_CONTENT", "is_explicit_request", "looks_secret"]
