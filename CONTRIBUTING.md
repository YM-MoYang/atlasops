# AtlasOps Contribution and Context Rules

## Context Safety

- Before opening a file, check its size when practical. Never load `uv.lock`, virtual environments, generated indexes, large logs, or the entire corpus into conversation context.
- For files above 16 KB or 250 lines, use `rg -n` to locate relevant sections and read only focused line ranges. Prefer `git diff --stat` and per-file diffs over printing a full repository diff.
- Redirect noisy command output to logs and print a compact summary. Do not dump more than about 12,000 characters from a single tool call unless the user explicitly requests it.
- When using `read_thread`, request one turn at a time, no more than 20 items, no more than 2,000 output characters per item, and omit tool outputs unless they are necessary.
- Keep normal chat answers under roughly 4,000 Chinese characters. Split design documents into files and provide links instead of repeating the full document in chat.
- Prefer creating or editing a file over printing its full content. Report changed paths, line counts, test results, and a short diff summary.
- If context usage approaches roughly one third of the model window, summarize the current state into a project note and continue in a fresh thread.
- Do not paste secrets, raw session records, private documents, or generated dependency files into a request.

## Project Hygiene

- Keep source files below roughly 400 lines. Split by responsibility before a file becomes difficult to review.
- Keep tests close to the module they validate and run focused tests first.
- The `uv.lock` file is committed but must only be inspected with targeted searches.
- Keep local plans and progress records under the ignored `local/` directory.

