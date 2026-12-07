-- 로컬 시험, 자동 테스트용 SQLite 스키마. 운영은 schema.postgres.sql을 쓴다. 표와 열 이름은 같다.
CREATE TABLE IF NOT EXISTS system (
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, base_url TEXT,
  kind TEXT NOT NULL DEFAULT 'web'
);
CREATE TABLE IF NOT EXISTS screen (
  id INTEGER PRIMARY KEY, system_id INTEGER NOT NULL REFERENCES system(id), code TEXT NOT NULL,
  url_pattern TEXT, UNIQUE (system_id, code)
);
CREATE TABLE IF NOT EXISTS element (
  id INTEGER PRIMARY KEY, screen_id INTEGER NOT NULL REFERENCES screen(id), code TEXT NOT NULL,
  "key" TEXT UNIQUE NOT NULL, fingerprint TEXT NOT NULL DEFAULT '{}', version INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE (screen_id, code)
);
CREATE TABLE IF NOT EXISTS selector_candidate (
  id INTEGER PRIMARY KEY, element_id INTEGER NOT NULL REFERENCES element(id) ON DELETE CASCADE,
  "rank" INTEGER NOT NULL, type TEXT NOT NULL, value TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'manual',
  hit_count INTEGER NOT NULL DEFAULT 0, miss_count INTEGER NOT NULL DEFAULT 0, UNIQUE (element_id, "rank")
);
CREATE TABLE IF NOT EXISTS proposal (
  id INTEGER PRIMARY KEY, element_key TEXT NOT NULL, change TEXT NOT NULL, source TEXT NOT NULL,
  evidence TEXT, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  decided_by TEXT, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS selector_event (
  id INTEGER PRIMARY KEY, element_key TEXT NOT NULL, run_id TEXT NOT NULL, repo TEXT, tag TEXT,
  event TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS selector_event_key_time ON selector_event (element_key, created_at DESC);
