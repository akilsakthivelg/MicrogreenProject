-- Apply manually in the Supabase SQL Editor. AI proposals are advisory until an admin approves one.
alter table public.ai_insights
    add column if not exists recommendations jsonb not null default '[]'::jsonb;

create table if not exists public.ai_command_executions (
    id uuid primary key,
    insight_id uuid not null references public.ai_insights(id) on delete cascade,
    recommendation_index smallint not null check (recommendation_index between 0 and 2),
    device text not null check (
        device in ('fan', 'ventilation_fan', 'peltier', 'pump', 'humidifier', 'grow_light')
    ),
    action text not null check (action in ('ON', 'OFF')),
    duration_seconds integer check (duration_seconds is null or duration_seconds between 1 and 3600),
    status text not null check (status in ('claimed', 'sent', 'failed')),
    requested_by text not null,
    created_at timestamptz not null default now(),
    constraint ai_command_on_requires_duration check (
        action <> 'ON' or duration_seconds is not null
    ),
    constraint ai_command_recommendation_once unique (insight_id, recommendation_index)
);

create index if not exists ai_command_executions_created_at_idx
    on public.ai_command_executions (created_at desc);

alter table public.ai_command_executions enable row level security;
revoke all on public.ai_command_executions from anon, authenticated, public;
grant select, insert, update on public.ai_command_executions to service_role;
