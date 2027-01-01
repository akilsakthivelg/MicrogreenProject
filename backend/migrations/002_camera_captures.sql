-- Apply manually in the Supabase SQL Editor. This does not alter existing history tables.
create table if not exists public.camera_captures (
    capture_id uuid primary key,
    request_id uuid unique,
    captured_at timestamptz,
    object_path text unique,
    filename text unique,
    camera_id text not null,
    upload_status text not null check (upload_status in ('requested', 'capturing', 'uploaded', 'failed')),
    temperature double precision,
    humidity double precision,
    moisture double precision,
    ai_analysis_history jsonb not null default '[]'::jsonb,
    recommendations jsonb not null default '[]'::jsonb,
    recommendation_decision text check (
        recommendation_decision is null or recommendation_decision in ('pending', 'approved', 'executed', 'rejected')
    ),
    created_at timestamptz not null default now(),
    constraint camera_captures_uploaded_has_image check (
        upload_status <> 'uploaded' or (captured_at is not null and object_path is not null and filename is not null)
    )
);

create index if not exists camera_captures_captured_at_idx
    on public.camera_captures (captured_at desc)
    where upload_status = 'uploaded';

create index if not exists camera_captures_camera_id_captured_at_idx
    on public.camera_captures (camera_id, captured_at desc);

alter table public.camera_captures enable row level security;
revoke all on public.camera_captures from anon, authenticated, public;
grant select, insert, update on public.camera_captures to service_role;
