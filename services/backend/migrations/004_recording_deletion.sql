ALTER TABLE recordings ADD COLUMN upload_expires_at timestamptz;

ALTER TABLE transcription_jobs
    ADD COLUMN analysis_auto_disabled boolean NOT NULL DEFAULT false;

CREATE TABLE recording_object_deletions (
    recording_id uuid PRIMARY KEY,
    object_key text NOT NULL UNIQUE,
    due_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    final_check_at timestamptz NOT NULL,
    initial_pending boolean NOT NULL DEFAULT true
);

CREATE INDEX recording_object_deletions_due_idx
    ON recording_object_deletions (due_at, recording_id);
