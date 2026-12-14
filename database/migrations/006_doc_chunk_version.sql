-- 문서 조각 나누는 방식 버전 (2026-12-14): 방식이 바뀌면(제목 붙이기 등) 안 바뀐 파일도 다시 색인한다.
ALTER TABLE doc_files ADD COLUMN version INTEGER NOT NULL DEFAULT 1;
