"""내 문서 검색: 허용 폴더의 문서를 색인하고 질문과 가까운 조각을 찾는다.

- 색인은 백그라운드에서 조금씩 (묶음마다 쉬어 가며) 하고, 바뀐 파일만 다시 한다 (mtime·size).
- 의미 검색은 기억 검색과 같은 임베딩(ONNX embeddinggemma, CPU)을 쓴다. 임베딩이 없으면 키워드만.
- 읽기 전용. 허용 폴더 밖·보호 폴더·숨김 폴더·개발용 폴더·링크는 들어가지 않는다.
- OneDrive '온라인 전용' 파일은 열면 내려받기가 시작되므로 건너뛴다.
"""
from __future__ import annotations

import logging
import os
import re
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from database.documents import DocumentRepository
from memory.doc_reader import CHUNK_VERSION, SkipFile, chunk_text, extract_text, supported_exts

log = logging.getLogger(__name__)

SKIP_DIRS = {"node_modules", "venv", ".venv", "__pycache__", "site-packages", "dist", "build",
             "appdata", "$recycle.bin", "temp", "tmp", "cache", ".git"}
MAX_DEPTH = 8
MAX_FILES = 5000
MAX_CHUNKS_PER_FILE = 200
BATCH = 8                        # 임베딩 한 번에 (실측: 8이 16·32보다 빠름)
PAUSE_S = 0.05                   # 묶음 사이 쉬기 (대화·음성 인식에 CPU 양보)
# 실측 (i7-11800H, ONNX int8 CPU): 조각 1개 ≈ 0.2초. 바탕화면 텍스트만 수만 조각이라 전부 계산하면 몇 시간.
# → 1단계: 모든 파일의 글자를 저장 (키워드 검색은 바로 됨)
#   2단계: 파일마다 앞 EMBED_PER_FILE 조각만 의미 벡터, 최근에 고친 파일부터, 합계 MAX_EMBED까지
EMBED_PER_FILE = 3
MAX_EMBED = 6000
CACHE_EVERY = 200                # 벡터를 이만큼 만들 때마다 검색 캐시를 새로 (점점 의미 검색이 넓어짐)
REFRESH_EVERY_S = 30 * 60
ONLINE_ONLY = 0x400000 | 0x40000 | 0x1000   # RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE
SIM_MIN = 0.30                   # 이보다 낮은 의미 유사도는 키워드가 맞을 때만
KEYWORD_W = 0.15
# 의미 벡터가 없는 조각(파일 앞 3조각 뒤)은 키워드로만 찾는다. 실측 (2026-12-14): 점수를 0.15 × 키워드로만 주니
# '권한 단계'가 그대로 들어간 조각 15개가 뜻만 비슷한 앞 조각(0.5~0.6)에 모두 밀림 → 키워드 전용 점수를 따로 둔다.
# 점수 = (의미 유사도 또는 벡터 없으면 0.35) + 0.25 × 키워드 비율 + 보너스
#   파일 이름에 질문 낱말이 있으면 +0.15 ('자기소개서 지원 동기' → 자기소개서 파일), 이웃 낱말 둘이 붙은 그대로 있으면 +0.10
KW_ONLY_BASE = 0.35
KW_W = 0.25
NAME_BONUS = 0.20                # 질문에 파일 이름 낱말 → 그 파일을 말한 것 (TF 가산점에 밀리지 않게)
PHRASE_BONUS = 0.10
# 같은 점수를 가르는 것 (실측: 0.7 동점 6개 중 '권한 단계' 표 조각이 파일당 2개 제한에 걸려 빠짐)
HEAD_BONUS = 0.08                # 조각 제목('[권한 단계]', '## …')에 질문 낱말이 둘 이상 또는 붙은 그대로
TF_STEP, TF_MAX = 0.01, 0.06     # 질문 낱말이 나온 횟수만큼 조금씩


@dataclass(frozen=True)
class DocHit:
    path: str
    text: str
    score: float


def _online_only(st: os.stat_result) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & ONLINE_ONLY)


def _words(text: str) -> list[str]:
    """질문에서 2글자 이상 낱말 (조사 떼기는 하지 않고, 흔한 요청 말은 뺀다)."""
    stop = {"내", "문서", "문서에서", "파일", "파일에서", "찾아줘", "찾아", "알려줘", "뭐야", "있어", "어디",
            "관련", "내용", "정리한", "적어둔", "써둔", "메모", "에서", "좀", "중에", "중에서"}
    out = []
    for w in re.findall(r"[0-9A-Za-z가-힣]{2,}", text.lower()):
        # 끝 조사 떼기 ('단계는'·'단계로' → '단계'). 실측: 조사가 붙은 채 키워드로 찾아 '단계'가 든 조각을 놓침
        m = _PARTICLE.match(w)
        if m and len(m.group(1)) >= 2:
            w = m.group(1)
        if w not in stop and w not in out:
            out.append(w)
    return out


_PARTICLE = re.compile(r"^([가-힣]+?)(?:으로|에서|에게|까지|부터|처럼|이랑|하고|은|는|이|가|을|를|에|의|로|와|과|도|만)$")


class DocIndex:
    def __init__(self, repo: DocumentRepository, roots: list[Path], embedder=None,
                 is_allowed: Callable[[Path], bool] | None = None, exts: set[str] | None = None) -> None:
        self.repo = repo
        self.roots = [Path(r) for r in roots]
        self.embedder = embedder
        self.is_allowed = is_allowed or (lambda p: True)
        self.exts = exts if exts is not None else supported_exts()
        self.model = getattr(embedder, "model", "") if embedder is not None else ""
        self._lock = threading.Lock()          # 색인은 한 번에 하나
        self._cache = None                     # (chunks, matrix)
        self._cache_lock = threading.Lock()
        self.indexing = False
        self.progress = (0, 0)                 # (처리한 파일, 할 파일)
        self.phase = ""                        # read | embed
        self.embedded = 0
        self.last_refresh = 0.0

    # ------------------------------------------------------------------ 파일 훑기
    def scan(self) -> dict[str, tuple[float, int]]:
        found: dict[str, tuple[float, int]] = {}
        for root in self.roots:
            stack = [(root, 0)]
            while stack and len(found) < MAX_FILES:
                folder, depth = stack.pop()
                try:
                    it = os.scandir(folder)
                except OSError:
                    continue
                with it:
                    for e in it:
                        name = e.name
                        if name.startswith((".", "$", "~")):
                            continue
                        try:
                            if e.is_symlink():
                                continue
                            if e.is_dir(follow_symlinks=False):
                                if depth < MAX_DEPTH and name.lower() not in SKIP_DIRS:
                                    stack.append((Path(e.path), depth + 1))
                                continue
                            if Path(name).suffix.lower() not in self.exts:
                                continue
                            st = e.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if _online_only(st) or not stat.S_ISREG(st.st_mode):
                            continue
                        found[e.path] = (st.st_mtime, st.st_size)
                        if len(found) >= MAX_FILES:
                            break
        return found

    # ------------------------------------------------------------------ 색인
    def refresh(self, cancel: threading.Event | None = None) -> dict[str, int]:
        """바뀐 파일만 다시 색인. 돌려주는 값: 새로·다시 한 파일, 지운 파일, 건너뜀."""
        if not self._lock.acquire(blocking=False):
            return {"busy": 1}
        self.indexing = True
        try:
            t0 = time.perf_counter()
            known = self.repo.files()
            found = self.scan()
            gone = [p for p in known if p not in found]
            self.repo.remove(gone)
            todo = [p for p, (m, s) in found.items()
                    if p not in known or known[p][0] != m or known[p][1] != s or known[p][3] != CHUNK_VERSION]
            self.progress = (0, len(todo))
            self.phase = "read"
            done = skipped = 0
            for i, p in enumerate(todo):
                if cancel is not None and cancel.is_set():
                    break
                m, s = found[p]
                status = self._index_file(Path(p), m, s, cancel)
                done += status == "ok"
                skipped += status != "ok"
                self.progress = (i + 1, len(todo))
            if todo or gone:
                self._cache = None
            self.phase = "embed"
            embedded = self.embed_pending(cancel)
            self.last_refresh = time.time()
            stats = {"indexed": done, "removed": len(gone), "skipped": skipped, "files": len(found),
                     "embedded": embedded}
            log.info("문서 색인: %s (%.1fs)", stats, time.perf_counter() - t0)   # 파일 이름·내용은 남기지 않음
            return stats
        finally:
            self.indexing = False
            self._lock.release()

    def _index_file(self, path: Path, mtime: float, size: int, cancel: threading.Event | None) -> str:
        try:
            if not self.is_allowed(path):
                self.repo.replace_file(str(path), mtime, size, "skipped", [], self.model, CHUNK_VERSION)
                return "skipped"
            text = extract_text(path)
        except SkipFile:
            self.repo.replace_file(str(path), mtime, size, "skipped", [], self.model, CHUNK_VERSION)
            return "skipped"
        except Exception as e:  # noqa: BLE001  (깨진 docx 등)
            log.debug("문서 읽기 실패: %s", type(e).__name__)
            self.repo.replace_file(str(path), mtime, size, "error", [], self.model, CHUNK_VERSION)
            return "error"
        pieces = chunk_text(text)[:MAX_CHUNKS_PER_FILE]
        if not pieces:
            self.repo.replace_file(str(path), mtime, size, "empty", [], self.model, CHUNK_VERSION)
            return "empty"
        self.repo.replace_file(str(path), mtime, size, "ok", [(c, None) for c in pieces], self.model, CHUNK_VERSION)
        return "ok"

    def embed_pending(self, cancel: threading.Event | None = None) -> int:
        """2단계: 의미 벡터가 없는 앞쪽 조각을 계산. 만든 개수."""
        if self.embedder is None:
            return 0
        made = since_cache = 0
        while made < MAX_EMBED:
            if cancel is not None and cancel.is_set():
                break
            budget = MAX_EMBED - self.repo.vector_count(self.model)
            if budget <= 0:
                break
            todo = self.repo.pending_vectors(self.model, EMBED_PER_FILE, min(BATCH, budget))
            if not todo:
                break
            try:
                # 파일 이름도 같이 (제목으로도 찾게)
                vecs = self.embedder.embed_docs([f"{Path(p).stem}\n{t}" for _, p, t in todo])
            except Exception as e:  # noqa: BLE001
                log.warning("문서 임베딩 실패, 키워드만: %s", type(e).__name__)
                break
            self.repo.set_vectors(self.model, [(i, v) for (i, _, _), v in zip(todo, vecs)])
            made += len(todo)
            since_cache += len(todo)
            self.embedded = made
            if since_cache >= CACHE_EVERY:
                self._cache = None
                since_cache = 0
            time.sleep(PAUSE_S)
        if made:
            self._cache = None
        return made

    def refresh_in_background(self, delay_s: float = 0.0) -> threading.Thread:
        def run() -> None:
            if delay_s:
                time.sleep(delay_s)
            try:
                self.refresh()
            except Exception:  # noqa: BLE001
                log.exception("문서 색인 오류")
        t = threading.Thread(target=run, name="doc-index", daemon=True)
        t.start()
        return t

    # ------------------------------------------------------------------ 검색
    def _matrix(self):
        import numpy as np
        with self._cache_lock:
            if self._cache is None:
                chunks = self.repo.vector_chunks(self.model) if self.embedder is not None else []
                dim = len(chunks[0].vector) if chunks else 0
                chunks = [c for c in chunks if len(c.vector) == dim]
                mat = np.array([c.vector for c in chunks], dtype=np.float32) if chunks else np.zeros((0, 0), np.float32)
                self._cache = (chunks, mat)
            return self._cache

    def search(self, query: str, k: int = 4) -> list[DocHit]:
        """점수 = 의미 유사도(벡터 있는 조각) + KEYWORD_W × 키워드 비율(DB에서 찾음)."""
        import numpy as np
        if self.last_refresh and time.time() - self.last_refresh > REFRESH_EVERY_S and not self.indexing:
            self.refresh_in_background()          # 오래됐으면 다음 검색을 위해 뒤에서 갱신
        cand: dict[int, list] = {}                # id → [chunk, sim, kw]
        chunks, mat = self._matrix()
        if len(chunks):
            try:
                q = np.asarray(self.embedder.embed_query(query), dtype=np.float32)
                sims = mat @ q
                for i in np.argsort(-sims)[:50]:
                    if sims[i] >= SIM_MIN:
                        c = chunks[int(i)]
                        cand[c.id] = [c, float(sims[i]), 0.0]
            except Exception as e:  # noqa: BLE001
                log.warning("문서 검색 임베딩 실패, 키워드만: %s", type(e).__name__)
        words = _words(query)
        if words:
            hits_per_id: dict[int, int] = {}
            stored: dict[int, object] = {}
            for w in words:
                for c in self.repo.keyword_chunks(w):
                    hits_per_id[c.id] = hits_per_id.get(c.id, 0) + 1
                    stored[c.id] = c
            for cid, n in hits_per_id.items():
                ratio = n / len(words)
                if cid in cand:
                    cand[cid][2] = ratio
                elif ratio >= 0.5:
                    cand[cid] = [stored[cid], 0.0, ratio]
        pairs = [f"{a} {b}" for a, b in zip(words, words[1:])]

        def score(item) -> float:
            c, sim, kw = item
            base = (sim if sim > 0 else KW_ONLY_BASE) + KW_W * kw
            stem = Path(c.path).stem.lower()
            if any(w in stem for w in words):
                base += NAME_BONUS
            flat = " ".join(c.text.lower().split())
            if pairs and any(p in flat for p in pairs):
                base += PHRASE_BONUS
            first = c.text.lstrip().split("\n", 1)[0].lower()
            if first.startswith(("[", "#")) and (any(p in first for p in pairs) or sum(w in first for w in words) >= 2):
                base += HEAD_BONUS
            base += min(TF_MAX, TF_STEP * sum(flat.count(w) for w in words))
            return base

        ranked = sorted(cand.values(), key=lambda x: -score(x))
        hits: list[DocHit] = []
        per_file: dict[str, int] = {}
        for item in ranked:
            c = item[0]
            if per_file.get(c.path, 0) >= 2:     # 한 파일이 결과를 다 차지하지 않게
                continue
            per_file[c.path] = per_file.get(c.path, 0) + 1
            hits.append(DocHit(c.path, c.text, score(item)))
            if len(hits) >= k:
                break
        return hits

    def status(self) -> str:
        files, chunks = self.repo.counts()
        if self.indexing and self.phase == "read":
            done, total = self.progress
            return f"문서 읽는 중 ({done}/{total}), 지금까지 {files}개"
        if self.indexing:
            return f"문서 {files}개 ({chunks}조각), 의미 검색 준비 중 ({self.embedded}조각 계산함)"
        return f"문서 {files}개 ({chunks}조각)"
