-- 003: 사용자 설정·장기 기억·도구별 제한 (spec §8, TRD §9, FR-50~53)

-- 재시작 후 복원할 설정. 허용 키는 코드(database/settings.py)에서 정한다. 권한 단계는 여기에 두지 않는다(.env 전용).
CREATE TABLE user_settings (
  key         TEXT PRIMARY KEY,
  value       TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

-- 사용자가 명시적으로 저장한 기억. source: chat(대화 중 '기억해') / manual(기억 화면에서 직접)
CREATE TABLE memories (
  id            INTEGER PRIMARY KEY,
  content       TEXT NOT NULL CHECK (length(content) BETWEEN 1 AND 300),
  source        TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('chat','manual')),
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  last_used_at  TEXT,
  use_count     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX idx_memories_updated ON memories(updated_at DESC);

-- 도구별 제한. 권한을 '줄이는' 방향만 가능: 끄기(enabled=0), 항상 승인 받기(always_ask=1).
-- 권한 단계 밖의 도구를 켜거나 승인을 없애는 설정은 존재하지 않는다.
CREATE TABLE tool_permissions (
  tool_name   TEXT PRIMARY KEY,
  enabled     INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  always_ask  INTEGER NOT NULL DEFAULT 0 CHECK (always_ask IN (0,1)),
  updated_at  TEXT NOT NULL
);
