CREATE TABLE IF NOT EXISTS users (
    user_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    can_upload boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS conversations (
    thread_id uuid PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES users,
    title text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    is_deleted boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS conversations_recent ON conversations(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS conversation_turns (
    turn_id uuid PRIMARY KEY,
    thread_id uuid NOT NULL REFERENCES conversations,
    status text NOT NULL CHECK (status IN ('pending','running','recovering',
        'waiting_confirmation','completed','failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    retry_count integer NOT NULL DEFAULT 0,
    error_message text,
    lease_owner uuid,
    lease_expires_at timestamptz,
    lease_version bigint NOT NULL DEFAULT 0,
    pending_request_id uuid,
    review_decision text CHECK (review_decision IN ('approve','cancel')),
    UNIQUE (thread_id, turn_id),
    CHECK (status NOT IN ('running','recovering') OR
           (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL))
);
ALTER TABLE conversation_turns
    ADD COLUMN IF NOT EXISTS elapsed_ms bigint NOT NULL DEFAULT 0 CHECK (elapsed_ms >= 0),
    ADD COLUMN IF NOT EXISTS closeout_attempts integer NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX IF NOT EXISTS uq_one_active_turn_per_thread
ON conversation_turns(thread_id)
WHERE status IN ('pending','running','recovering','waiting_confirmation');
CREATE INDEX IF NOT EXISTS turns_recovery ON conversation_turns(status, lease_expires_at);

CREATE TABLE IF NOT EXISTS messages (
    message_id uuid PRIMARY KEY,
    thread_id uuid NOT NULL,
    turn_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('user','assistant')),
    content text NOT NULL,
    sources jsonb NOT NULL DEFAULT '[]',
    payload jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (thread_id,turn_id) REFERENCES conversation_turns(thread_id,turn_id)
);
CREATE INDEX IF NOT EXISTS messages_history ON messages(thread_id,created_at,message_id);

-- Only successful publications advance current_version. Sequence gaps are expected.
CREATE SEQUENCE IF NOT EXISTS document_version_seq AS bigint CACHE 1;
CREATE TABLE IF NOT EXISTS knowledge_documents (
    collection_id uuid NOT NULL,
    source text NOT NULL,
    current_version bigint NOT NULL CHECK (current_version > 0),
    chunk_count integer NOT NULL CHECK (chunk_count > 0),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (collection_id, source)
);

CREATE SEQUENCE IF NOT EXISTS it_ticket_number START 1001;
CREATE TABLE IF NOT EXISTS it_ticket (
    ticket_id text PRIMARY KEY DEFAULT ('IT-' || nextval('it_ticket_number')),
    request_id uuid NOT NULL UNIQUE,
    requester_id bigint NOT NULL REFERENCES users,
    thread_id uuid NOT NULL REFERENCES conversations,
    category text NOT NULL,
    title text NOT NULL,
    description text NOT NULL,
    priority text NOT NULL,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','in_progress','resolved','closed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ticket_candidates ON it_ticket(requester_id,category,status,created_at DESC);

ALTER TABLE users ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT 'employee'
    CHECK (role IN ('employee','it','admin'));
ALTER TABLE it_ticket
    ADD COLUMN IF NOT EXISTS assignee_id bigint REFERENCES users,
    ADD COLUMN IF NOT EXISTS resolution text,
    ADD COLUMN IF NOT EXISTS resolved_at timestamptz,
    ADD COLUMN IF NOT EXISTS closed_at timestamptz,
    ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS ticket_mine ON it_ticket(requester_id,updated_at DESC,ticket_id DESC);
CREATE INDEX IF NOT EXISTS ticket_queue ON it_ticket(status,updated_at DESC,ticket_id DESC);
CREATE INDEX IF NOT EXISTS ticket_assigned ON it_ticket(assignee_id,updated_at DESC,ticket_id DESC)
    WHERE status='in_progress';

CREATE TABLE IF NOT EXISTS it_ticket_event (
    ticket_id text NOT NULL REFERENCES it_ticket,
    version integer NOT NULL,
    actor_id bigint NOT NULL REFERENCES users,
    action text NOT NULL CHECK (action IN ('claim','assign','note','resolve','reopen','close')),
    from_status text NOT NULL,
    to_status text NOT NULL,
    assignee_id bigint REFERENCES users,
    text text,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (ticket_id,version)
);
