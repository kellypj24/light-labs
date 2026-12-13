{#
    One row per transcript record: the fields every record type shares, plus the
    message's id, model, content and token usage where it has one. An assistant message
    is written as one record per content block, each repeating the message's usage;
    int_claude_api_calls counts it once.

    The fields are stored by stg_claude_records__parsed. `project` is worked out here, on
    every read: a new folder can change the project of records already stored.
#}

WITH renamed AS (

    SELECT
        record_key,
        project_dir,
        transcript,
        line_no,
        recorded_at,
        input_tokens,
        output_tokens,
        cache_read_tokens,
        cache_write_tokens,
        record_type,
        record_subtype,
        record_uuid,
        agent_id,
        cwd,
        git_branch,
        claude_version,
        record_duration_ms,
        message_id,
        model_id,
        message_content,
        session_id,
        is_subagent,
        folder,
        worktree,
        is_human_prompt
    FROM {{ ref('stg_claude_records__parsed') }}

),

-- A worktree folder named <repo>-<topic> beside its repo's folder counts as that repo.
folders AS (

    SELECT DISTINCT folder
    FROM renamed
    WHERE folder IS NOT NULL

),

projects AS (

    SELECT
        folders.folder,
        COALESCE(ARG_MAX(repos.folder, LENGTH(repos.folder)), folders.folder) AS project
    FROM folders
    LEFT JOIN folders AS repos
        ON STARTS_WITH(folders.folder, repos.folder || '-')
    GROUP BY folders.folder

)

SELECT
    renamed.record_key,
    renamed.project_dir,
    renamed.transcript,
    renamed.line_no,
    renamed.recorded_at,
    renamed.input_tokens,
    renamed.output_tokens,
    renamed.cache_read_tokens,
    renamed.cache_write_tokens,
    renamed.record_type,
    renamed.record_subtype,
    renamed.record_uuid,
    renamed.agent_id,
    renamed.cwd,
    renamed.git_branch,
    renamed.claude_version,
    renamed.record_duration_ms,
    renamed.message_id,
    renamed.model_id,
    renamed.message_content,
    renamed.session_id,
    renamed.is_subagent,
    renamed.folder,
    renamed.worktree,
    renamed.is_human_prompt,
    projects.project
FROM renamed
LEFT JOIN projects ON renamed.folder = projects.folder
