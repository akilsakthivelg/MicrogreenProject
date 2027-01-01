-- Apply manually in the Supabase SQL Editor. AI outputs remain private and advisory.
create table if not exists public.ai_insights (
    id uuid primary key,
    analysis_type text not null check (analysis_type in ('sensor', 'image')),
    created_at timestamptz not null default now(),
    result text not null,
    source_files jsonb not null default '[]'::jsonb,
    sensor_snapshot jsonb,
    capture_id uuid,
    captured_at timestamptz
);

create index if not exists ai_insights_created_at_idx
    on public.ai_insights (created_at desc);

create index if not exists ai_insights_type_created_at_idx
    on public.ai_insights (analysis_type, created_at desc);

alter table public.ai_insights enable row level security;
revoke all on public.ai_insights from anon, authenticated, public;
grant select, insert on public.ai_insights to service_role;
