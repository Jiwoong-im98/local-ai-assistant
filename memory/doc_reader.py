"""문서 파일에서 글자를 꺼내고 검색용 조각으로 나눈다 (내 문서 검색).

새 패키지 없이 읽는 형식: .txt .md .csv (UTF-8, 안 되면 CP949), .docx (Word), .hwpx (한글 2014+).
.pdf 는 pypdf가 설치되어 있을 때만 읽는다. .hwp(옛 한글 바이너리)는 읽지 않는다.
파일은 읽기만 하고, 실행하거나 고치지 않는다.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

TEXT_EXT = {".txt", ".md", ".csv"}
ZIP_EXT = {".docx", ".hwpx"}
PDF_EXT = {".pdf"}
MAX_TEXT_BYTES = 2_000_000          # 텍스트 파일은 2MB까지
MAX_ZIP_BYTES = 30_000_000          # docx·hwpx·pdf는 30MB까지
MAX_CHARS = 200_000                 # 파일 하나에서 쓰는 글자 수
MAX_PDF_PAGES = 200
MAX_XML_BYTES = 20_000_000          # 압축 해제 폭탄 방지: zip 안 XML 하나를 이만큼만 읽는다

CHUNK_CHARS = 420                   # 실측: 한국어 500자 ≈ 243토큰, 임베딩은 256토큰에서 자름
OVERLAP_CHARS = 80


def pdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def supported_exts() -> set[str]:
    return TEXT_EXT | ZIP_EXT | (PDF_EXT if pdf_available() else set())


class SkipFile(Exception):
    """읽지 않는 파일 (너무 큼·형식 아님). 오류가 아니다."""


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    size = path.stat().st_size
    if ext in TEXT_EXT:
        if size > MAX_TEXT_BYTES:
            raise SkipFile("너무 큼")
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "cp949"):
            try:
                return raw.decode(enc)[:MAX_CHARS]
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="ignore")[:MAX_CHARS]
    if size > MAX_ZIP_BYTES:
        raise SkipFile("너무 큼")
    if ext == ".docx":
        return _docx(path)[:MAX_CHARS]
    if ext == ".hwpx":
        return _hwpx(path)[:MAX_CHARS]
    if ext in PDF_EXT and pdf_available():
        return _pdf(path)[:MAX_CHARS]
    raise SkipFile("형식 아님")


def _read_member(z: zipfile.ZipFile, name: str) -> bytes:
    with z.open(name) as f:
        data = f.read(MAX_XML_BYTES + 1)
    if len(data) > MAX_XML_BYTES:
        raise SkipFile("내용이 너무 큼")
    return data


def _paragraphs(xml: bytes, para_tag: str, text_tag: str) -> list[str]:
    """XML에서 문단(para_tag)마다 글자(text_tag)를 이어 붙인다. 네임스페이스는 무시."""
    root = ET.fromstring(xml)
    out = []
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] == para_tag:
            t = "".join(x.text or "" for x in el.iter() if x.tag.rsplit("}", 1)[-1] == text_tag)
            if t.strip():
                out.append(t)
    return out


def _docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        return "\n".join(_paragraphs(_read_member(z, "word/document.xml"), "p", "t"))


def _hwpx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        sections = sorted((n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
                          key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1]).group()))
        parts = []
        for name in sections:
            parts += _paragraphs(_read_member(z, name), "p", "t")
        return "\n".join(parts)


def _pdf(path: Path) -> str:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise SkipFile("암호 걸린 PDF")
    return "\n".join((p.extract_text() or "") for p in reader.pages[:MAX_PDF_PAGES])


# 조각 앞에 붙일 제목: '## 제목', '**제목** …', '제목:' 같은 짧은 줄
_HEAD = re.compile(r"^(?:#{1,6}\s+(.+)|\*\*([^*]{2,50})\*\*.{0,60}|([^|:]{2,40}):)$")
CHUNK_VERSION = 2       # 조각 나누는 방식이 바뀌면 올린다 → 모든 파일을 다시 색인


def _heading(p: str) -> str | None:
    if len(p) > 110:
        return None
    m = _HEAD.match(p)
    if not m:
        return None
    return (m.group(1) or m.group(2) or m.group(3)).strip(" #*`")[:50] or None


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """문단 경계를 살려 size자 안팎으로 나눈다. 긴 문단은 잘라서 overlap만큼 겹친다.
    조각이 제목 중간에서 시작하면 앞에 '[제목]'을 붙인다. 실측 (2026-12-14): '**권한 단계**' 아래 표가 다음 조각으로
    넘어가 '권한'이라는 말이 없어져, '권한 단계 몇 단계?'에 표를 못 찾음."""
    text = re.sub(r"[ \t]+", " ", text.replace("\r", ""))
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    chunks: list[str] = []

    def emit(body: str, head: str) -> None:
        body = body.strip()
        if len(body) < 2:
            return
        if head and head not in body[:len(head) + 8]:
            body = f"[{head}]\n{body}"
        chunks.append(body)

    cur, cur_head, head = "", "", ""
    for p in paras:
        h = _heading(p)
        if h:
            head = h
        while len(p) > size:                      # 아주 긴 문단
            if cur:
                emit(cur, cur_head)
                cur = ""
            emit(p[:size], head)
            p = p[size - overlap:]
        if not cur:
            cur_head = head
        if len(cur) + len(p) + 1 > size and cur:
            emit(cur, cur_head)
            cur = cur[-overlap:] + "\n" + p if overlap else p
            cur_head = head if not h else (cur_head or head)
        else:
            cur = f"{cur}\n{p}" if cur else p
    emit(cur, cur_head)
    return chunks
