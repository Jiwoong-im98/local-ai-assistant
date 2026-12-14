-- 내 문서 검색 (2026-12-14): 허용 폴더의 문서를 조각내 저장하고 임베딩 벡터를 같이 둔다.
-- 파일이 바뀌면(mtime·size) 그 파일의 조각을 다시 만들고, 사라진 파일은 지운다.
CREATE TABLE IF NOT EXISTS doc_files (
    path       TEXT PRIMARY KEY,
    mtime      REAL NOT NULL,
    size       INTEGER NOT NULL,
    n_chunks   INTEGER NOT NULL DEFAULT 0,
    status     TEXT NOT NULL DEFAULT 'ok',      -- ok | empty | skipped | error
    indexed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS doc_chunks (
    id     INTEGER PRIMARY KEY,
    path   TEXT NOT NULL REFERENCES doc_files(path) ON DELETE CASCADE,
    idx    INTEGER NOT NULL,
    text   TEXT NOT NULL,
    model  TEXT NOT NULL DEFAULT '',           -- 벡터를 만든 임베딩 모델 ('' = 벡터 없음, 키워드만)
    vector BLOB
);
CREATE INDEX IF NOT EXISTS idx_doc_chunks_path ON doc_chunks(path);
