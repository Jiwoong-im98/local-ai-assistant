-- 002: Tool 호출 이력 (FR-27, TRD §9). 거부·실패를 포함한 모든 호출을 남긴다.
CREATE TABLE task_history (
  id               INTEGER PRIMARY KEY,
  conversation_id  INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
  tool_name        TEXT NOT NULL,
  args_json        TEXT NOT NULL,
  risk             TEXT CHECK (risk IN ('low','medium','high')),
  approved         INTEGER,            -- NULL: 승인 대상 아님 / 1 승인 / 0 거부
  outcome          TEXT NOT NULL CHECK (outcome IN ('success','unverified','failed','error','timeout',
                                                    'unknown_tool','invalid_args','denied','cancelled')),
  ok               INTEGER NOT NULL,
  verified         INTEGER NOT NULL,
  message          TEXT NOT NULL,
  started_at       TEXT NOT NULL,
  duration_ms      INTEGER
);

CREATE INDEX idx_task_history_started ON task_history(started_at DESC);
CREATE INDEX idx_task_history_conv ON task_history(conversation_id, id);
