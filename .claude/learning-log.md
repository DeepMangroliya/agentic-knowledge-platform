# Learning Log

Claude keeps this file current (rule 11 in `.claude/purpose.md`). Update it whenever a pipeline is started
or completed, a decision is made, or the user demonstrates a concept.

## Status

| Phase | Pipeline | Guide | Status | Validated on |
|---|---|---|---|---|
| Design | §1–12 system design package | `docs/design/`, `docs/adr/` | Done (Cowork session) | — |
| Phase 1: Foundation | Decomposed into 16 pipelines (Parts A/B/C) | `docs/guides/phase-1/00-phase-1-overview.md` | In progress | — |
| Phase 1 | 1.1 Dev environment and project setup | `docs/guides/phase-1/01-dev-environment-and-project-setup.md` | In progress: Step 1 done; Step 2 done with issues (review 2026-12-06) | — |
| Phase 1 | 1.2 Application structure and configuration | not written yet | Pending | — |

## Current focus

Pipeline 1.1. The user should answer the §3.3 self-check first, then do Steps 1–14.
Review checkpoints: **A** after Step 5 (pyproject files, .gitignore, tree) and **B** at the end (full branch diff).
Questions I promised to ask: Step 6 negative test (stale installed metadata vs source); three mypy strict flags (Step 9);
pre-commit isolated vs local mypy hook trade-off (Step 11).

## Decisions made during implementation

- 2026-12-05: Phase 1 numbering. The roadmap's Phase 1 holds both foundation and ingestion, so it's split into
  Part A (backend foundation, 1.1–1.6), Part B (ingestion, 1.7–1.14) and Part C (query + 100K gate, 1.15–1.16).
- 2026-12-05: Guides go one pipeline at a time, written only when the user reaches that pipeline.
- Pending: ADR-0013 (toolchain), to be written by the user in Pipeline 1.1 Step 13.

## Review history

- 2026-12-06, Steps 1–2:
  - Done: uv 0.13.13 (Homebrew); git identity set; `main`; first commit is Conventional.
  - User accidentally ran `uv python install` with no version, which installed 3.15.2. Harmless; lesson: check defaults with `--help`.
  - Open issues the user must fix:
    1. `~/.gitignore_global` ignores `.gitignore`, so the repo's `.gitignore` is NOT committed.
    2. `.venv/` is missing from `.gitignore`.
    3. `.emv.example` is a typo, and `.env.example` shouldn't be ignored at all.
    4. Only the exact `.env` is ignored (`.env.local` etc. aren't covered).
    5. No coverage output entries.
    6. `docs/guides` is ignored. Asked the user whether that's intentional; the README links to it.
  - Step 3 note: Homebrew 3.12.11 exists. Recommend a uv-managed 3.12 so `brew upgrade` can't break the venv.

## Environment facts

- macOS (Apple Silicon), Homebrew, git, Docker 28.5, uv 0.13.13 (as of 2026-12-06).
- Pythons: system 3.11.4 (python.org, /usr/local/bin), Homebrew 3.12.11 and 3.13.12, uv-managed 3.15.2 (accidental), Apple's 3.9.6.
- `~/.gitignore_global` contains `*~`, `.DS_Store`, `.gitignore`.

## Concepts the user has demonstrated

Only list a concept once the user has shown it in their own code or explanation.

None yet.

## Assessment and mock interview history

None yet.
