-- 001: 대화 세션과 메시지 (TRD §4.2)
CREATE TABLE conversations (
  id          INTEGER PRIMARY KEY,
  title       TEXT NOT NULL DEFAULT '새 대화',
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL,
  model       TEXT
);

CREATE TABLE messages (
  id               INTEGER PRIMARY KEY,
  conversation_id  INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role             TEXT NOT NULL CHECK (role IN ('system','user','assistant','tool')),
  content          TEXT NOT NULL,
  status           TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','cancelled','error')),
  input_mode       TEXT NOT NULL DEFAULT 'text' CHECK (input_mode IN ('text','voice')),
  created_at       TEXT NOT NULL,
  tokens_in        INTEGER,
  tokens_out       INTEGER,
  latency_ms       INTEGER
);

CREATE INDEX idx_messages_conv ON messages(conversation_id, id);
CREATE INDEX idx_conversations_updated ON conversations(updated_at DESC);
