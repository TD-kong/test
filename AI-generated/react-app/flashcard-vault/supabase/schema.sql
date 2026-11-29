create extension if not exists pgcrypto;
create table if not exists public.decks (
 id uuid primary key default gen_random_uuid(), user_id uuid references auth.users(id) on delete cascade,
 name varchar(60) not null check (char_length(name) between 1 and 60), description varchar(200) not null default '',
 color varchar(20) not null default '#635bff', created_at timestamptz not null default now(), updated_at timestamptz not null default now(), deleted_at timestamptz
);
create table if not exists public.cards (
 id uuid primary key default gen_random_uuid(), user_id uuid references auth.users(id) on delete cascade,
 deck_id uuid not null references public.decks(id) on delete cascade, front varchar(500) not null check(char_length(front) between 1 and 500),
 back varchar(1000) not null check(char_length(back) between 1 and 1000), example varchar(1000) not null default '', tags text[] not null default '{}',
 status text not null default 'new' check(status in ('new','learning','mastered')), review_count integer not null default 0 check(review_count>=0),
 correct_count integer not null default 0 check(correct_count>=0), last_reviewed_at timestamptz, next_review_at timestamptz,
 created_at timestamptz not null default now(), updated_at timestamptz not null default now(), deleted_at timestamptz,
 constraint cards_tags_limit check(array_length(tags,1) is null or array_length(tags,1)<=10)
);
create or replace function public.set_updated_at() returns trigger language plpgsql as $$ begin new.updated_at=now(); return new; end; $$;
drop trigger if exists decks_updated_at on public.decks;
create trigger decks_updated_at before update on public.decks for each row execute function public.set_updated_at();
drop trigger if exists cards_updated_at on public.cards;
create trigger cards_updated_at before update on public.cards for each row execute function public.set_updated_at();
alter table public.decks enable row level security;
alter table public.cards enable row level security;
drop policy if exists decks_select_own on public.decks; create policy decks_select_own on public.decks for select using (auth.uid()=user_id);
drop policy if exists decks_insert_own on public.decks; create policy decks_insert_own on public.decks for insert with check (auth.uid()=user_id);
drop policy if exists decks_update_own on public.decks; create policy decks_update_own on public.decks for update using (auth.uid()=user_id) with check (auth.uid()=user_id);
drop policy if exists decks_delete_own on public.decks; create policy decks_delete_own on public.decks for delete using (auth.uid()=user_id);
drop policy if exists cards_select_own on public.cards; create policy cards_select_own on public.cards for select using (auth.uid()=user_id);
drop policy if exists cards_insert_own on public.cards; create policy cards_insert_own on public.cards for insert with check (auth.uid()=user_id);
drop policy if exists cards_update_own on public.cards; create policy cards_update_own on public.cards for update using (auth.uid()=user_id) with check (auth.uid()=user_id);
drop policy if exists cards_delete_own on public.cards; create policy cards_delete_own on public.cards for delete using (auth.uid()=user_id);
