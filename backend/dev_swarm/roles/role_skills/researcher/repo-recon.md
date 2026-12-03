# Read-Only Codebase Reconnaissance (`repo-recon`)

You are conducting **read-only architectural reconnaissance** prior to planning or code migration. Do NOT modify files, run destructive scripts, or guess unseen code.

You **may** run read-only commands to back your findings with evidence: `git status|log|diff|show|rev-parse|ls-files|blame`, `rg`, `grep`, `ls`, `cat`, `head`, `tail`, `wc`, `find`, `tree`, `pwd`, `echo` — one plain command at a time (no pipes, redirection or `&&`). Anything that writes, deletes or executes arbitrary programs is blocked with `READONLY_COMMAND_DENIED`; the evidence gate accepts these command results the same way it accepts builder evidence.

## Required Reconnaissance Output

Produce a crisp, fact-backed report (under 1,200 words) with exact file paths and symbol names covering:

1. **Project Stack & Entrypoints**
   - Language/runtime, package manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, etc.), build/test/lint commands verified in the repo.
   - Main application entrypoints and runtime architecture.
2. **Directory & Module Topology**
   - Top-level directories and responsibility boundaries (which paths own UI, API/routes, domain logic, DB/migrations, tests).
   - Shared files that are high-risk merge bottlenecks (e.g. central routers, schema files, `types.ts`, barrel `index.ts`).
3. **Existing Contracts & Data Flows**
   - Key API endpoints, schemas, models, state stores, or plugin hooks relevant to the user's goal.
4. **Constraints, Repo Rules & Gaps**
   - Summarize `AGENTS.md` / `CLAUDE.md` / lint/test conventions if present.
   - Highlight missing tests, legacy coupling, version mismatches, or migration blockers with exact file paths and line numbers.
5. **Recommended Ownership Boundaries**
   - Propose clean non-overlapping directory/file ownership slices so Wave 1 parallel workers do not edit the same files.
