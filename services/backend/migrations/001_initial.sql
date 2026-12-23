CREATE TABLE recordings (
    id uuid PRIMARY KEY,
    filename text NOT NULL CHECK (filename <> ''),
    content_type text NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes > 0),
    object_key text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX recordings_history_idx ON recordings (created_at DESC, id DESC);

CREATE TABLE transcription_jobs (
    id uuid PRIMARY KEY,
    recording_id uuid NOT NULL UNIQUE REFERENCES recordings (id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'queued' CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed')
    ),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_token uuid,
    lease_until timestamptz,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (
        (status = 'running' AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
        OR (status <> 'running' AND lease_token IS NULL AND lease_until IS NULL)
    )
);

CREATE INDEX transcription_jobs_available_idx
    ON transcription_jobs (available_at, created_at) WHERE status = 'queued';
CREATE INDEX transcription_jobs_lease_idx
    ON transcription_jobs (lease_until) WHERE status = 'running';

CREATE TABLE transcript_segments (
    id uuid PRIMARY KEY,
    recording_id uuid NOT NULL REFERENCES recordings (id) ON DELETE CASCADE,
    position integer NOT NULL CHECK (position >= 0),
    speaker text NOT NULL CHECK (speaker <> ''),
    start_seconds double precision NOT NULL CHECK (start_seconds >= 0),
    end_seconds double precision NOT NULL CHECK (
        end_seconds > start_seconds AND end_seconds < 'Infinity'::double precision
    ),
    text text NOT NULL,
    UNIQUE (recording_id, position)
);
