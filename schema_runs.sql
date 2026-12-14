-- 수집 기록 테이블: collect.py가 실행될 때마다 소스별 결과를 한 줄씩 남깁니다.
-- Supabase 대시보드 → SQL Editor에 붙여 넣고 Run을 한 번 누르면 됩니다. (여러 번 실행해도 안전)

create table if not exists collect_runs (
    id          bigserial primary key,
    started_at  timestamptz not null,          -- 이번 실행이 시작된 시각
    mode        text,                          -- full / light
    trigger     text,                          -- schedule(예약) / workflow_dispatch(수동) / local
    source      text not null,                 -- Travelpayouts / SerpApi / 환율 / 감시
    status      text not null,                 -- 성공 / 실패 / 경고
    rows        integer,                       -- 저장한 행 수 (SerpApi는 인사이트 노선 수)
    seconds     numeric,                       -- 걸린 시간(초)
    error       text                           -- 실패·경고 이유
);
create index if not exists collect_runs_started_idx on collect_runs (started_at);

alter table collect_runs enable row level security;
grant select, insert, update, delete on collect_runs to service_role;
grant usage, select on all sequences in schema public to service_role;
