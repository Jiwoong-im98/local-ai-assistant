-- 의미 기반 기억 검색 (2026-12-14): 기억 문장의 임베딩 벡터 캐시.
-- 내용이 바뀌면 content_hash가 달라져 다시 계산한다. 기억을 지우면 같이 지운다 (CASCADE + 코드에서 정리).
CREATE TABLE IF NOT EXISTS memory_vectors (
    memory_id    INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    model        TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    vector       BLOB NOT NULL
);
