"""내 문서 검색: 글자 꺼내기·조각내기·색인·검색 (임베딩은 가짜)."""
from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from database.db import open_database
from database.documents import DocumentRepository
from memory.doc_index import DocIndex
from memory.doc_reader import SkipFile, chunk_text, extract_text


def make_docx(path: Path, paras: list[str]) -> None:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    xml = ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
           f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)


def make_hwpx(path: Path, paras: list[str]) -> None:
    body = "".join(f"<hp:p><hp:run><hp:t>{p}</hp:t></hp:run></hp:p>" for p in paras)
    xml = f'<hs:sec xmlns:hs="urn:hs" xmlns:hp="urn:hp">{body}</hs:sec>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Contents/section0.xml", xml)
        z.writestr("Contents/section1.xml", '<hs:sec xmlns:hs="urn:hs" xmlns:hp="urn:hp"><hp:p><hp:t>둘째 구역</hp:t></hp:p></hs:sec>')


def test_extract_formats(tmp_path):
    (tmp_path / "a.txt").write_text("안녕 메모", encoding="utf-8")
    (tmp_path / "b.txt").write_bytes("옛날 인코딩".encode("cp949"))
    make_docx(tmp_path / "c.docx", ["첫 문단", "둘째 문단"])
    make_hwpx(tmp_path / "d.hwpx", ["한글 문서"])
    (tmp_path / "e.hwp").write_bytes(b"\xd0\xcf\x11\xe0")
    assert extract_text(tmp_path / "a.txt") == "안녕 메모"
    assert extract_text(tmp_path / "b.txt") == "옛날 인코딩"
    assert extract_text(tmp_path / "c.docx") == "첫 문단\n둘째 문단"
    assert extract_text(tmp_path / "d.hwpx") == "한글 문서\n둘째 구역"
    with pytest.raises(SkipFile):
        extract_text(tmp_path / "e.hwp")


def test_chunk_text_limits_and_overlap():
    text = "\n".join(f"{i}번 문단 " + "가" * 100 for i in range(20)) + "\n" + "나" * 1000
    chunks = chunk_text(text, size=300, overlap=50)
    assert all(len(c) <= 300 + 50 + 1 for c in chunks)
    assert "0번 문단" in chunks[0] and any("19번 문단" in c for c in chunks)
    assert chunk_text("   \n\n ") == []


class Concept:
    """낱말 → 개념 벡터 (가짜 임베딩)."""
    model = "fake"
    AXES = [("예산", "돈", "비용", "budget"), ("여행", "제주", "비행기"), ("운동", "헬스", "러닝")]

    def _v(self, t):
        v = [float(sum(t.count(w) for w in ws)) for ws in self.AXES] + [0.05]
        n = sum(x * x for x in v) ** 0.5
        return [x / n for x in v]

    def embed_query(self, t):
        return self._v(t)

    def embed_docs(self, ts):
        return [self._v(t) for t in ts]


@pytest.fixture
def docs(tmp_path):
    root = tmp_path / "Documents"
    (root / "sub").mkdir(parents=True)
    (root / "trip.md").write_text("다음 달 제주 여행 계획: 비행기 예약, 숙소", encoding="utf-8")
    make_docx(root / "sub" / "plan.docx", ["분기 예산 정리", "마케팅 비용 300만원"])
    (root / "gym.txt").write_text("헬스 루틴과 러닝 기록", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "x.md").write_text("예산 예산", encoding="utf-8")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "y.md").write_text("예산", encoding="utf-8")
    (root / "secret").mkdir()
    (root / "secret" / "z.md").write_text("예산 비밀", encoding="utf-8")
    db = open_database(tmp_path / "t.db")
    idx = DocIndex(DocumentRepository(db), [root], Concept(),
                   is_allowed=lambda p: "secret" not in p.parts)
    return root, idx


def test_index_and_semantic_search(docs):
    root, idx = docs
    stats = idx.refresh()
    assert stats["files"] == 4 and stats["indexed"] == 3 and stats["skipped"] == 1   # node_modules·숨김은 안 봄
    hits = idx.search("돈 얼마 쓰기로 했지")
    assert hits and hits[0].path.endswith("plan.docx") and "비용" in hits[0].text
    assert idx.search("제주 가는 거")[0].path.endswith("trip.md")
    assert not any("z.md" in h.path for h in idx.search("비밀 예산"))     # 허용 안 된 파일
    assert idx.status() == "문서 3개 (3조각)"


def test_incremental_refresh_and_removal(docs):
    root, idx = docs
    idx.refresh()
    assert idx.refresh()["indexed"] == 0                         # 안 바뀌면 다시 안 함
    p = root / "gym.txt"
    p.write_text("헬스 루틴 바꿈: 여행 가서도 러닝", encoding="utf-8")
    os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 5))
    (root / "trip.md").unlink()
    s = idx.refresh()
    assert s["indexed"] == 1 and s["removed"] == 1
    assert all(not h.path.endswith("trip.md") for h in idx.search("제주 여행"))


def test_keyword_only_without_embedder(tmp_path):
    root = tmp_path / "d"
    root.mkdir()
    (root / "a.txt").write_text("와이파이 비밀번호는 공유기 아래에", encoding="utf-8")
    (root / "b.txt").write_text("장보기 목록", encoding="utf-8")
    idx = DocIndex(DocumentRepository(open_database(tmp_path / "t.db")), [root], None)
    idx.refresh()
    hits = idx.search("공유기 어디")
    assert [Path(h.path).name for h in hits] == ["a.txt"]


def test_online_only_files_are_skipped(monkeypatch, docs):
    import memory.doc_index as m
    root, idx = docs
    monkeypatch.setattr(m, "_online_only", lambda st: True)
    assert idx.scan() == {}


def test_only_first_chunks_get_vectors_but_keyword_finds_rest(tmp_path, monkeypatch):
    import memory.doc_index as m
    monkeypatch.setattr(m, "EMBED_PER_FILE", 1)
    root = tmp_path / "d"
    root.mkdir()
    long = "\n".join(["예산 이야기 " + "가" * 400] + ["다른 내용 " + "나" * 400] * 3 + ["끝부분에 적은 와이파이 암호 위치"])
    (root / "long.txt").write_text(long, encoding="utf-8")
    repo = DocumentRepository(open_database(tmp_path / "t.db"))
    idx = DocIndex(repo, [root], Concept())
    s = idx.refresh()
    assert s["embedded"] == 1 and repo.vector_count("fake") == 1 and repo.counts()[1] >= 4
    assert "와이파이" in idx.search("와이파이 암호")[0].text           # 벡터 없는 뒤쪽 조각도 키워드로
    assert idx.search("돈 비용")[0].text.startswith("예산")             # 앞 조각은 의미로


# ------------------------------------------------------------------ search_documents 도구 (04)

def test_search_documents_tool(docs):
    from tools.doc_search import DocSearchArgs, display_path, make_specs
    root, idx = docs
    (root / "contact.md").write_text("예산 담당 연락처 010-1234-5678", encoding="utf-8")
    idx.refresh()
    assert make_specs(None) == []
    spec = make_specs(idx)[0]
    r = spec.handler(DocSearchArgs(query="예산 비용"))
    assert r.ok and r.verified and "내 문서 검색 결과" in r.message
    assert "010-1234-5678" not in r.message and "[전화번호]" in r.message and "개인정보 1개는 가렸어요" in r.message
    assert display_path(str(root / "sub" / "plan.docx"), [root]) == str(Path("문서") / "sub" / "plan.docx")
    none = spec.handler(DocSearchArgs(query="양자역학 강의"))
    assert none.ok and "찾지 못했어요" in none.message


def test_search_documents_policy_and_routing():
    from agent.tool_selector import select_tools
    from security.policy import PermissionLevel, allowed
    from tools.intents import assistant_intent
    assert allowed("search_documents", PermissionLevel.EVERYDAY) and not allowed("search_documents", PermissionLevel.READ_ONLY)
    assert assistant_intent("내 문서에서 분기 예산 관련 내용 찾아줘") == ("search_documents", {"query": "분기 예산"})
    assert assistant_intent("다운로드에서 a.txt 찾아줘") is None          # 파일 이름 찾기는 웹 검색이 아님
    assert "search_documents" in select_tools("자기소개서에 지원 동기 뭐라고 썼지?")


@pytest.mark.parametrize("text,query", [
    ("요구사항 정리해 둔 문서 있어?", "요구사항"),
    ("내가 정리해둔 고라 권한 단계 내용 찾아줘", "고라 권한 단계"),
    ("회의록 중에 결정된 거 있어?", "회의록 결정된"),
])
def test_doc_topic_questions_fall_back_to_document_search(text, query):
    """실측 (qwen3 4B): 모델이 이름 검색·웹 검색·되묻기로 빠진 문장들."""
    from tools.intents import assistant_intent
    assert assistant_intent(text) == ("search_documents", {"query": query})


def test_file_location_question_is_not_document_search():
    from tools.intents import assistant_intent
    assert assistant_intent("바탕화면에 자기소개서 파일 어디 있어?") is None


def make_pdf(path: Path, text: str) -> None:
    """글꼴 내장 없이 Helvetica로 한 줄 쓴 최소 PDF."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


def test_pdf_text_when_pypdf_installed(tmp_path):
    pytest.importorskip("pypdf")
    from memory.doc_reader import supported_exts
    make_pdf(tmp_path / "r.pdf", "Quarterly budget report 2026")
    assert ".pdf" in supported_exts()
    assert "Quarterly budget report 2026" in extract_text(tmp_path / "r.pdf")


def test_missing_words_are_reported():
    """실측: '지원 동기'가 없는 자기소개서의 성장 과정을 지원 동기처럼 답함 → 없다는 사실을 결과에 넣는다."""
    from tools.doc_search import missing_words
    texts = ["자기소개서 성장 과정: 꾸준하게 일하는 가정에서 자람"]
    assert missing_words("자기소개서 지원 동기", texts) == ["지원", "동기"]
    assert missing_words("자기소개서에 성장 과정 뭐라고 썼지", texts) == []


def test_tool_warns_when_asked_words_absent(docs):
    from tools.doc_search import DocSearchArgs, make_specs
    root, idx = docs
    idx.refresh()
    r = make_specs(idx)[0].handler(DocSearchArgs(query="여행 환불 규정"))   # 3개 중 2개 없음 → 찾지 못했다고
    assert "'환불'" in r.message and "찾지 못했다고 먼저 말하세요" in r.message


def test_exact_phrase_in_unembedded_chunk_beats_vaguely_similar(tmp_path, monkeypatch):
    """실측: '권한 단계'가 그대로 있는 뒤쪽 조각(벡터 없음)이 뜻만 비슷한 앞 조각에 밀렸음."""
    import memory.doc_index as m
    monkeypatch.setattr(m, "EMBED_PER_FILE", 1)
    root = tmp_path / "d"
    root.mkdir()
    body = "\n".join(["예산 개요 " + "가" * 400] + ["다른 이야기 " + "나" * 400] * 2 + ["권한 단계는 0부터 3까지 나뉜다"])
    (root / "plan.md").write_text(body, encoding="utf-8")
    (root / "money.md").write_text("돈 비용 예산 정리", encoding="utf-8")
    idx = DocIndex(DocumentRepository(open_database(tmp_path / "t.db")), [root], Concept())
    idx.refresh()
    assert "권한 단계는" in idx.search("권한 단계")[0].text


def test_folder_name_counts_and_one_missing_word_is_not_fatal(tmp_path):
    """실측: '고라'가 폴더 이름(고라_AI비서_문서)에만 있는데 '명시된 내용이 없다'고 답함."""
    from tools.doc_search import DocSearchArgs, make_specs
    root = tmp_path / "Desktop"
    (root / "고라_AI비서_문서").mkdir(parents=True)
    (root / "고라_AI비서_문서" / "tech.md").write_text("권한 단계는 0 조회만부터 3 고위험까지 네 단계", encoding="utf-8")
    idx = DocIndex(DocumentRepository(open_database(tmp_path / "t.db")), [root], None)
    idx.refresh()
    msg = make_specs(idx)[0].handler(DocSearchArgs(query="고라 권한 단계")).message
    assert "네 단계" in msg and "주의" not in msg and "※" not in msg


def test_excerpt_centers_on_query_words():
    from tools.doc_search import excerpt
    text = "가" * 350 + " 권한 단계는 0부터 3까지 " + "나" * 200
    ex = excerpt(text, "고라 권한 단계 몇 단계", size=120)
    assert "권한 단계는 0부터 3까지" in ex and ex.startswith("…") and len(ex) <= 122
    assert excerpt("짧은 글", "아무거나") == "짧은 글"
    assert excerpt("다" * 500, "없는말", size=100).startswith("다")


def test_trailing_find_in_my_docs_falls_back():
    """실측: '… 몇 단계로 나눠 놨었지? 내 문서에서 찾아줘'에 모델이 도구 없이 답함."""
    from tools.intents import assistant_intent
    name, args = assistant_intent("고라 권한 단계는 몇 단계로 나눠 놨었지? 내 문서에서 찾아줘")
    assert name == "search_documents" and args["query"].startswith("고라 권한 단계")
    assert assistant_intent("보고서 파일 다운로드 폴더에서 찾아줘") is None


def test_verb_forms_are_not_missing_words():
    from tools.doc_search import missing_words
    texts = ["권한 단계 PERMISSION_LEVEL 0~3 고라"]
    assert missing_words("고라 권한 단계는 몇 단계로 나눠 놨었지", texts) == []
    assert missing_words("자기소개서 지원 동기", ["자기소개서 성장 과정"]) == ["지원", "동기"]


def test_words_strip_particles():
    """실측: '단계는'·'단계로'를 그대로 키워드로 찾아 '권한 단계' 조각을 놓침."""
    from memory.doc_index import _words
    assert _words("고라 권한 단계는 몇 단계로 나눠 놨었지") == ["고라", "권한", "단계", "나눠", "놨었지"]
    assert _words("자기소개서에 지원 동기") == ["자기소개서", "지원", "동기"]
    assert _words("회의록 중에 결정된 거") == ["회의록", "결정된"]


def test_chunks_carry_section_heading():
    """실측: '**권한 단계**' 아래 표가 다음 조각으로 넘어가 '권한'이 없어져 못 찾음."""
    from memory.doc_reader import chunk_text
    text = ("## 4. 보안\n" + "설명 " * 60 + "\n**권한 단계** (.env의 PERMISSION_LEVEL)\n| 단계 | 이름 |\n"
            + "\n".join(f"| {i} | 이름{i} " + "가" * 60 + " |" for i in range(4)))
    chunks = chunk_text(text, size=200, overlap=40)
    assert any(c.startswith("[권한 단계]") and "| 3 | 이름3" in c for c in chunks)
    assert chunks[0].startswith("## 4. 보안")                      # 제목으로 시작하면 다시 안 붙임


def test_chunk_version_change_reindexes(docs, monkeypatch):
    import memory.doc_index as m
    root, idx = docs
    idx.refresh()
    assert idx.refresh()["indexed"] == 0
    monkeypatch.setattr(m, "CHUNK_VERSION", 99)
    assert idx.refresh()["indexed"] == 3                           # 안 바뀐 파일도 다시
    assert idx.refresh()["indexed"] == 0


def test_heading_match_breaks_ties(tmp_path):
    root = tmp_path / "d"
    root.mkdir()
    (root / "a.md").write_text("권한 단계 이야기는 나중에", encoding="utf-8")
    (root / "b.md").write_text("[권한 단계]\n| 0 | 조회만 |\n| 1 | 일상 제어 |", encoding="utf-8")
    idx = DocIndex(DocumentRepository(open_database(tmp_path / "t.db")), [root], None)
    idx.refresh()
    assert "조회만" in idx.search("권한 단계")[0].text
