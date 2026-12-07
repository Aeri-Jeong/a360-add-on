-- 셀렉터 저장소 스키마 초안 (PostgreSQL 14+)
-- Runner는 DB에 직접 붙지 않고 조회 API를 거친다. 변경은 제안(proposal) -> 승인 흐름으로만 반영한다.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 사내 시스템 (ERP, 그룹웨어 등)
CREATE TABLE system (
  id          serial PRIMARY KEY,
  code        text UNIQUE NOT NULL,          -- 'ERP'
  name        text NOT NULL,
  base_url    text,
  kind        text NOT NULL DEFAULT 'web'    -- web | desktop
);

-- 화면
CREATE TABLE screen (
  id          serial PRIMARY KEY,
  system_id   int  NOT NULL REFERENCES system(id),
  code        text NOT NULL,                 -- 'login'
  url_pattern text,                          -- 화면 식별용 URL 패턴 또는 창 제목
  UNIQUE (system_id, code)
);

-- 요소: 과제 코드가 참조하는 키 'ERP.login.user_id'
CREATE TABLE element (
  id          serial PRIMARY KEY,
  screen_id   int  NOT NULL REFERENCES screen(id),
  code        text NOT NULL,                 -- 'user_id'
  key         text UNIQUE NOT NULL,          -- 'ERP.login.user_id' (system.screen.element)
  fingerprint jsonb NOT NULL DEFAULT '{}',   -- self-healing용 지문: label, tag, role, 이웃, dom_path, nth_of_type
  label       text GENERATED ALWAYS AS (fingerprint->>'label') STORED,
  version     int  NOT NULL DEFAULT 1,       -- 승인될 때마다 +1
  updated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (screen_id, code)
);
CREATE INDEX element_fp_gin    ON element USING gin (fingerprint);
CREATE INDEX element_label_trgm ON element USING gin (label gin_trgm_ops);

-- 셀렉터 후보 (우선순위 순으로 시도)
CREATE TABLE selector_candidate (
  id          serial PRIMARY KEY,
  element_id  int  NOT NULL REFERENCES element(id) ON DELETE CASCADE,
  rank        int  NOT NULL,                 -- 0이 1순위
  type        text NOT NULL,                 -- css | xpath | text | role | uia(데스크톱)
  value       text NOT NULL,
  source      text NOT NULL DEFAULT 'manual',-- demo_tool | converter | healing | manual
  hit_count   bigint NOT NULL DEFAULT 0,     -- 성공 횟수 (통계는 비동기 집계)
  miss_count  bigint NOT NULL DEFAULT 0,
  UNIQUE (element_id, rank)
);

-- 변경 제안: 시연 툴, 변환기, self-healing이 올리고 사람이 승인
CREATE TABLE proposal (
  id          bigserial PRIMARY KEY,
  element_key text NOT NULL,
  change      jsonb NOT NULL,                -- 새 후보 목록, 새 fingerprint 등
  source      text NOT NULL,                 -- demo_tool | converter | healing
  evidence    jsonb,                         -- run_id, 스크린샷 경로, 신뢰도
  status      text NOT NULL DEFAULT 'pending', -- pending | approved | rejected
  created_at  timestamptz NOT NULL DEFAULT now(),
  decided_by  text,
  decided_at  timestamptz
);

-- 실행 중 이벤트: 2순위 이하 후보 사용, healing 성공/실패
CREATE TABLE selector_event (
  id          bigserial PRIMARY KEY,
  element_key text NOT NULL,
  run_id      text NOT NULL,
  repo        text,
  tag         text,
  event       text NOT NULL,                 -- fallback | healed | not_found
  detail      jsonb,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX selector_event_key_time ON selector_event (element_key, created_at DESC);

-- MySQL 8로 갈 경우 차이점
--   jsonb -> JSON, GIN 인덱스 없음: 검색할 필드는 생성 컬럼(label 등)으로 빼서 일반 인덱스
--   pg_trgm 없음: 라벨 유사도 검색은 FULLTEXT(ngram parser) 또는 API 쪽에서 계산
--   serial/bigserial -> INT/BIGINT AUTO_INCREMENT, timestamptz -> DATETIME(6) (UTC 저장)

-- 조회 API 서버(server/)는 이 스키마를 그대로 쓴다: python -m selector_api --init-db
