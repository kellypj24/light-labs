{#
    One row per transcript record with its fields pulled out of the JSON, stored and added
    to: each build parses only the records it does not hold yet. The raw table is 400+ MB
    of JSON and seven models read these fields; as a view every one of them parsed all of
    it again.

    A change to a field here reaches stored rows only with a full refresh
    (`just analytics-refresh`). `lab claude ingest` deletes a row from this table when it
    redacts its record, so the next build parses the clean copy.
#}

{{ config(materialized='incremental', incremental_strategy='append', on_schema_change='fail') }}

WITH source AS (

    SELECT *
    FROM {{ source('raw', 'claude_records') }}
    {% if is_incremental() %}
        WHERE record_key NOT IN (SELECT held.record_key FROM {{ this }} AS held)
    {% endif %}

)

SELECT
    record_key,
    project_dir,
    transcript,
    line_no,
    CAST(record ->> '$.timestamp' AS TIMESTAMPTZ) AS recorded_at,
    CAST(record ->> '$.message.usage.input_tokens' AS BIGINT) AS input_tokens,
    CAST(record ->> '$.message.usage.output_tokens' AS BIGINT) AS output_tokens,
    CAST(record ->> '$.message.usage.cache_read_input_tokens' AS BIGINT)
        AS cache_read_tokens,
    CAST(record ->> '$.message.usage.cache_creation_input_tokens' AS BIGINT)
        AS cache_write_tokens,
    record ->> '$.type' AS record_type,
    record ->> '$.subtype' AS record_subtype,
    record ->> '$.uuid' AS record_uuid,
    record ->> '$.agentId' AS agent_id,
    record ->> '$.cwd' AS cwd,
    record ->> '$.gitBranch' AS git_branch,
    record ->> '$.version' AS claude_version,
    record ->> '$.durationMs' AS record_duration_ms,
    record ->> '$.message.id' AS message_id,
    record ->> '$.message.model' AS model_id,
    record -> '$.message.content' AS message_content,
    COALESCE(record ->> '$.sessionId', record ->> '$.parentSessionId') AS session_id,
    transcript LIKE '%/subagents/%' AS is_subagent,
    -- `cwd` follows the shell's cd, so a subfolder counts as its top-level folder.
    {{ claude_folder("record ->> '$.cwd'") }} AS folder,
    {{ claude_worktree("record ->> '$.cwd'") }} AS worktree,
    -- A prompt typed by PJ: plain text from a person, not a tool result, a
    -- slash command's expansion or a subagent's brief. Older records have no origin.
    COALESCE(
        (record ->> '$.type') = 'user'
        AND JSON_TYPE(record -> '$.message.content') = 'VARCHAR'
        AND COALESCE(record ->> '$.origin.kind', 'human') = 'human'
        AND NOT COALESCE(CAST(record ->> '$.isMeta' AS BOOLEAN), FALSE)
        AND transcript NOT LIKE '%/subagents/%',
        FALSE
    ) AS is_human_prompt
FROM source
