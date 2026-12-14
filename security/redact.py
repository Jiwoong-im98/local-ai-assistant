"""개인정보 가리기: 화면 글자(OCR)·클립보드처럼 밖에서 들어온 글을 LLM·대화 기록에 넘기기 전에 지운다.

가린 자리는 '[주민번호]'처럼 종류만 남긴다 (무엇이 있었는지는 알되 값은 모르게).
완벽하지 않다: 정해진 모양(숫자 자리수·구분자·키워드)만 찾는다. 그래서 화면 읽기는 매번 승인을 받는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _card(m: re.Match) -> str | None:
    digits = re.sub(r"\D", "", m.group(0))
    return "[카드번호]" if 13 <= len(digits) <= 19 and _luhn_ok(digits) else None


_DATE = re.compile(r"^(?:19|20)\d{2}-\d{1,2}-\d{1,2}$")


def _account(m: re.Match) -> str | None:
    s = m.group(0)
    if _DATE.match(s) or len(re.sub(r"\D", "", s)) < 10:   # 날짜·짧은 번호는 계좌로 보지 않음
        return None
    return "[계좌번호]"


# (이름, 정규식, 바꿀 말 또는 함수). 위에서부터 차례로 적용한다 (긴·구체적인 것 먼저).
_RULES: list[tuple[str, re.Pattern, object]] = [
    # 비밀번호·인증번호 같은 '이름: 값' 줄 → 값만 가림
    ("비밀번호", re.compile(r"(?i)((?:비밀\s*번호|비번|암호|패스워드|password|passwd|pwd|pin|otp|인증\s*번호|보안\s*코드|cvc|cvv)"
                         r"\s*[:=：]\s*)(\S+)"), lambda m: m.group(1) + "[비밀번호]"),
    ("API키", re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
                        r"AIza[0-9A-Za-z_\-]{30,}|xox[abpr]-[A-Za-z0-9\-]{10,})"), "[API키]"),
    ("주민번호", re.compile(r"(?<!\d)\d{6}\s*[-–]\s*[1-8]\d{6}(?!\d)"), "[주민번호]"),
    ("카드번호", re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"), _card),
    ("이메일", re.compile(r"\b[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+\b"), "[이메일]"),
    ("전화번호", re.compile(r"(?<!\d)(?:\+?82[ -]?)?0?1[016789][ -.]?\d{3,4}[ -.]?\d{4}(?!\d)"), "[전화번호]"),
    ("전화번호", re.compile(r"(?<!\d)0(?:2|[3-6][1-5])[ -.]\d{3,4}[ -.]\d{4}(?!\d)"), "[전화번호]"),
    ("계좌번호", re.compile(r"(?<!\d)\d{2,6}-\d{2,6}-\d{2,8}(?:-\d{1,4})?(?!\d)"), _account),
    ("여권번호", re.compile(r"\b[MSRODmsrod]\d{8}\b"), "[여권번호]"),
]


@dataclass
class Redacted:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def summary(self) -> str:
        return ", ".join(f"{k} {v}개" for k, v in self.counts.items())


def redact(text: str) -> Redacted:
    out = Redacted(text or "")
    for name, pattern, repl in _RULES:
        def sub(m: re.Match, name=name, repl=repl) -> str:
            value = repl(m) if callable(repl) else repl
            if value is None:
                return m.group(0)
            out.counts[name] = out.counts.get(name, 0) + 1
            return value
        out.text = pattern.sub(sub, out.text)
    return out
