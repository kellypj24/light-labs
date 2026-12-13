{% macro claude_shell_task(part, writes_files) -%}
    {#-
        `rank|task` for one part of a shell command (split at &&, ;, | and newlines,
        setup stripped). A command counts as its highest-ranked part: the wait in
        `cd x && sleep 30 && gh pr checks`, the curl in `rm -f out; curl ...`.
        `writes_files` says the whole command writes files (a Python heredoc's body).

        A redirect is `>` or `>>` not after `-` or `=`: `echo "a -> b"` writes nothing.

        `scripted` is a `lab` command that already stands in for git, GitHub, waiting or
        service calls (`lab git`, `lab heavy`, `lab deploy`, `lab services`): the script
        exists, so the call is not one a script could still take. Git that only reads
        (`status`, `log`, `diff`, `show`, ...) ranks below read and run: before
        `sed -n 1,40p x.py` it is a habit on a read, and alone it is still git.

        Edit ranks first: the response's tokens are the text it wrote, so
        `lab git start x && python3 - <<EOF ...` is an edit, not a git call a script
        could have made.
    -#}
    CASE
        WHEN REGEXP_MATCHES({{ part }}, '^(sed|perl)\s+(-\w*i|--in-place)') THEN '12|edit'
        WHEN REGEXP_MATCHES({{ part }}, '^python3?\b') AND {{ writes_files }} THEN '12|edit'
        WHEN
            REGEXP_MATCHES({{ part }}, '^(cat|tee|printf|echo)\b.*[^-=>]>{1,2}\s*[^&\s]')
            AND NOT REGEXP_MATCHES({{ part }}, '>\s*/dev/null')
            THEN '12|edit'
        WHEN REGEXP_MATCHES({{ part }}, '^(until|sleep|wait)\b') THEN '11|wait'
        WHEN
            REGEXP_MATCHES(
                {{ part }},
                '^(just\s+\S*check|just\s+(test|hooks)|pytest|ruff|sqlfluff|dbt|pre-commit'
                || '|go\s+(test|vet)|npm\s+test|tsc|dotnet\s+(build|test)'
                || '|claude\s+plugin\s+(validate|test))\b'
            )
            OR REGEXP_MATCHES(
                {{ part }}, '^(uvx|npx)\s+(-\S+\s+)*\S*(ruff|pre-commit|sqlfluff|tsc)'
            )
            THEN '10|checks'
        WHEN REGEXP_MATCHES({{ part }}, '^gh\b') THEN '09|github'
        WHEN
            REGEXP_MATCHES(
                {{ part }}, '^(uv\s+run\s+(--\S+\s+)*)?lab\s+(git|heavy|deploy|services)\b'
            )
            THEN '08|scripted'
        WHEN
            REGEXP_MATCHES(
                {{ part }},
                '^git\s+(-C\s+\S+\s+)?(status|log|diff|show|ls-files|grep|rev-parse|blame|describe'
                || '|branch\s+--show-current|worktree\s+list|remote\s+-v|stash\s+list)\b'
            )
            THEN '01|git'
        WHEN REGEXP_MATCHES({{ part }}, '^git\b') THEN '07|git'
        WHEN REGEXP_MATCHES({{ part }}, '^(curl|wget|ssh|scp|nc|ping)\b') THEN '06|network'
        WHEN
            REGEXP_MATCHES(
                {{ part }},
                '^(launchctl|docker|brew|pkill|kill|ps|lsof|pgrep|tailscale|security|open)\b'
            )
            THEN '05|services'
        WHEN
            REGEXP_MATCHES(
                {{ part }}, '^(python3?|uv|uvx|node|go|just|lab|npm|npx|bash|sh|make|dotnet)\b'
            )
            THEN '04|run'
        WHEN REGEXP_MATCHES({{ part }}, '^(mkdir|cp|mv|rm|touch|chmod|ln|tee)\b') THEN '02|files'
        WHEN
            REGEXP_MATCHES(
                {{ part }},
                '^(cat|head|tail|less|sed|awk|grep|rg|find|ls|wc|diff|file|stat|tree|jq|du)\b'
            )
            THEN '03|read'
        ELSE '00|other'
    END
{%- endmacro %}
