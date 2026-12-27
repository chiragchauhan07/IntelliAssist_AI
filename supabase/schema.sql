create table documents (
    user_id uuid references auth.users(id) on delete cascade,
    id bigint generated always as identity,
    filename text not null,
    primary key (user_id, id)
);

create table pages (
    user_id uuid references auth.users(id) on delete cascade,
    document_id bigint,
    page_number integer,
    page_text text not null,
    primary key (user_id, document_id, page_number),
    foreign key (user_id, document_id) references documents on delete cascade
);

create table chunks (
    user_id uuid references auth.users(id) on delete cascade,
    document_id bigint,
    page_number integer,
    start_offset integer check (start_offset >= 0),
    end_offset integer not null check (end_offset > start_offset),
    embedding real[] not null,
    primary key (user_id, document_id, page_number, start_offset),
    foreign key (user_id, document_id, page_number) references pages on delete cascade
);

create table conversations (
    user_id uuid not null references auth.users(id) on delete cascade,
    id uuid not null default gen_random_uuid(),
    title text not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (user_id, id)
);

create table messages (
    user_id uuid references auth.users(id) on delete cascade,
    id bigint generated always as identity,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    sources jsonb not null default '[]',
    conversation_id uuid not null,
    primary key (user_id, id),
    constraint messages_conversation_fk foreign key (user_id, conversation_id)
        references conversations (user_id, id) on delete cascade
);

create table document_insights (
    user_id uuid references auth.users(id) on delete cascade,
    document_id bigint,
    kind text,
    content text not null,
    primary key (user_id, document_id, kind),
    foreign key (user_id, document_id) references documents on delete cascade
);

create index conversations_recent_idx on conversations (user_id, updated_at desc);

alter table documents enable row level security;
alter table pages enable row level security;
alter table chunks enable row level security;
alter table messages enable row level security;
alter table conversations enable row level security;
alter table document_insights enable row level security;

create table gemini_keys (
    user_id uuid primary key references auth.users(id) on delete cascade,
    encrypted_key bytea not null
);
alter table gemini_keys enable row level security;
