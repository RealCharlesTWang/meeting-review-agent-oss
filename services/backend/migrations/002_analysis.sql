CREATE TABLE analysis_jobs (
    id uuid PRIMARY KEY,
    transcription_job_id uuid NOT NULL UNIQUE REFERENCES transcription_jobs (id) ON DELETE CASCADE,
    model text NOT NULL CHECK (model <> ''),
    template_version text NOT NULL CHECK (template_version <> ''),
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

CREATE INDEX analysis_jobs_available_idx
    ON analysis_jobs (available_at, created_at) WHERE status = 'queued';
CREATE INDEX analysis_jobs_lease_idx
    ON analysis_jobs (lease_until) WHERE status = 'running';

CREATE TABLE analysis_reports (
    id uuid PRIMARY KEY,
    analysis_job_id uuid NOT NULL UNIQUE REFERENCES analysis_jobs (id) ON DELETE CASCADE,
    result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now()
);
