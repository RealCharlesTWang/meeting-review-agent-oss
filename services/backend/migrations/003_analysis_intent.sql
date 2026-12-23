ALTER TABLE transcription_jobs
    ADD COLUMN analysis_model text,
    ADD COLUMN analysis_template_version text,
    ADD CONSTRAINT transcription_jobs_analysis_intent_check CHECK (
        (analysis_model IS NULL AND analysis_template_version IS NULL)
        OR (analysis_model IS NOT NULL AND analysis_model <> ''
            AND analysis_template_version IS NOT NULL AND analysis_template_version <> '')
    );
