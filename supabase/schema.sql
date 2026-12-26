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

create table messages (
    user_id uuid references auth.users(id) on delete cascade,
    id bigint generated always as identity,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    sources jsonb not null default '[]',
    primary key (user_id, id)
);

create table document_insights (
    user_id uuid references auth.users(id) on delete cascade,
    document_id bigint,
    kind text,
    content text not null,
    primary key (user_id, document_id, kind),
    foreign key (user_id, document_id) references documents on delete cascade
);

alter table documents enable row level security;
alter table pages enable row level security;
alter table chunks enable row level security;
alter table messages enable row level security;
alter table document_insights enable row level security;
