# Learning Log

Claude keeps this file current (rule 11 in `.claude/purpose.md`). Update it whenever a pipeline is started
or completed, a decision is made, or the user demonstrates a concept.

## Status

| Phase | Pipeline | Guide | Status | Validated on |
|---|---|---|---|---|
| Design | §1–12 system design package | `docs/design/`, `docs/adr/` | Done (Cowork session) | — |
| Phase 1: Foundation | Decomposed into 16 pipelines (Parts A/B/C) | `docs/guides/phase-1/00-phase-1-overview.md` | In progress | — |
| Phase 1 | 1.1 Dev environment and project setup | `docs/guides/phase-1/01-dev-environment-and-project-setup.md` | In progress: Steps 1–5 done, **checkpoint A closed** (2026-12-06); next Step 6 | — |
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
- 2026-12-06, re-review before Step 4:
  - Step 3 done: branch `p1.1-dev-enviornment` (typo); `.python-version` = 3.12; commit `build: pin Python 3.12`.
  - Still open from Step 2: issue 1 (global ignore), 2 (.venv), 4 (.env patterns), 5 (coverage), 6 (docs/guides, no answer yet).
  - Issue 3 got worse: the typo was fixed, but `.env.example` is now explicitly ignored (the opposite of the intent).
  - `uv python find` resolves to Homebrew 3.12.11; the advice to install a uv-managed 3.12 wasn't followed.
  - Self-check §3.3 answers still not given.
  - Advised fixing these before Step 4.
- 2026-12-06, follow-up:
  - The user confirmed `docs/guides` is ignored on purpose (issue 6 closed). The README link to the guides will break on GitHub.
  - The user created `.venv` by hand, based on Homebrew 3.12.11. It's ignored only by uv's inner `.venv/.gitignore`; the root `.gitignore` still has no `.venv/`.
  - The user asked for explicit solutions to issues 1, 4 and 5. Given in prose; they type the lines.
  - Told them: install a uv-managed 3.12, delete `.venv`, and let `uv sync` in Step 4 recreate it.
- 2026-12-06, third check:
  - Fixed: global ignore (the `.gitignore` line removed); `.venv/`; `.env*` + `!.env.example` (order correct); all 4 coverage entries.
    All `check-ignore` results are correct. uv-managed 3.12.16 installed.
  - Left to do: commit `.gitignore` (untracked); delete `.venv` (still Homebrew 3.12.11); add a trailing newline after `coverage.xml`;
    branch-name typo; self-check §3.3 answers.
  - `.DS_Store` is now only in the global ignore. That's a defensible choice (personal noise stays global).
- 2026-12-06, Step 2 closed: commit 8d8054a `chore: add repository gitignore`; trailing newline fixed; `.venv` deleted.
  The learning log was bundled into the same commit, although I advised one change per commit (minor).
  The user went to Step 4 without the §3.3 self-check answers (asked 4 times). Ask those questions at Review checkpoint A instead.
- 2026-12-06: the user asked for detailed steps instead of "figure it out yourself" (now `purpose.md` §2.1).
  Rewrote 1.1 Steps 4–14 with exact commands and settings, all checked in a scratch workspace on uv 0.13.13,
  pytest 9.2 (native `[tool.pytest]`, `strict = true`), ruff 0.17.6, mypy 2.4, pre-commit-hooks v6.0.0,
  setup-uv v10, checkout v7. Findings worth remembering:
  - tests need `__init__.py` files, or mypy errors on duplicate module names
  - mypy `files` must not include `services` until that folder exists
  - `uv init --lib` writes the git author's email into `authors` (privacy)
  - `pyvenv.cfg` shows `version_info = 3.12`, not the patch version
  - added `make validate-contracts` (openapi-spec-validator + check-jsonschema; both pass on the current files).
- 2026-12-06, **checkpoint A: NOT passed yet** (commits f85a6a4, 8f2123f). Working: uv-managed 3.12.16 venv, lock in sync,
  editable `akp-core` import, metadata 0.1.0, dev group + `tool.uv.sources`, email removed from authors, good commit messages.
  To fix:
  1. `package = false` is in `[project]`, not `[tool.uv]`, so it has no effect (`tomllib` shows `tool.uv.package` = None).
  2. `members` holds the single string "packages/*, services/*", which matches nothing. uv then appended "packages/akp_core" explicitly.
  3. The package's `requires-python` is still ">=3.12" (should match the root).
  4. The placeholder description is unchanged.
  5. `hello()` is still in `__init__.py`.
  6. The package README is empty.
  Minor: `readme` in the root `[project]` (ask why); branch-name typo. Asked the §3.3 self-check questions and whether the Step 5.4 negative test was done.
- 2026-12-06, checkpoint A re-check (ea060f0): all 6 config issues fixed and verified; branch renamed to `p1.1-dev-environment`.
  Remaining: the package description "AKP core package goes as a deployment" is conceptually wrong (it's a library; deployables live in services/).
  Root `readme` kept with no reason given. **Self-check answers and Step 5.4 negative-test answer still missing (asked 5+ times).**
  Config side of checkpoint A: PASSED. Learning side: open.
- 2026-12-06, self-check answers:
  - Q1 partial: right that it conflicts with the system Python. Misconception: "installing with brew is better". The real answer is per-project venvs.
  - Q2 mostly right, but mixed in the overlap mechanism. The real guard is a committed `uv.lock` + `uv sync --locked`.
  - Q3 **misconception**: equates distribution with deployable (the same error as the akp-core description). Asked to restate.
  - Q4 good on the type checker (str + int). The linter answer was vague ("import errors"); better: unused imports, bare except, B006.
  - Q5: didn't do the negative test ("you tell me"). Asked them to run it (1 min). Verified in scratch:
    after the rename, `uv sync` succeeds (no rebuild) and the import fails with ModuleNotFoundError.
  Checkpoint A: closes once Q3 is restated, the negative test is run, and the description is fixed.
- 2026-12-06: the negative test was run (ModuleNotFoundError, then restored OK).
  Q3 restated: "akp_core is an import package, akp-core is a distribution package". Correct, and the deployable confusion is gone,
  but it gives labels only. Asked where each name is used.
  Still open: one sentence on what the rename test proves; the description fix (still says "goes as a deployment", not committed).
- 2026-12-06: the rename-test answer gave only the symptom ("raises module not found error"). After two hints I explained the meaning,
  using `.venv/.../akp_core.pth` (it contains the src path). Explained, **not demonstrated**: re-ask in the checkpoint B / mock interview.
  Description still not fixed.
- 2026-12-06: description fixed in the file ("Shared kernel library: …") but **not committed yet**. Explained library vs deployable vs
  distribution, and depend/install/import/call. Found that `uv run` auto-syncs after a pyproject change, so I fixed guide Step 6.3
  to use `--no-sync` for the stale-metadata negative test. Checkpoint A closes when the description commit lands.

## Environment facts

- macOS (Apple Silicon), Homebrew, git, Docker 28.5, uv 0.13.13 (as of 2026-12-06).
- Pythons: system 3.11.4 (python.org, /usr/local/bin), Homebrew 3.12.11 and 3.13.12, uv-managed 3.15.2 (accidental), Apple's 3.9.6.
- `~/.gitignore_global` contains `*~`, `.DS_Store`, `.gitignore`.

## Concepts the user has demonstrated

Only list a concept once the user has shown it in their own code or explanation.

None yet.

## Assessment and mock interview history

None yet.
- 2026-12-06: **Checkpoint A closed** with commit 9ba0bd1 `docs: correct akp-core description`. The commit also included
  `.claude/learning-log.md`, which had been staged earlier without the user noticing. Taught `git diff --staged` before committing.
- 2026-12-13: the user asked for flashcards at every checkpoint (now `purpose.md` §5.1). Wrote the first deck:
  `docs/guides/phase-1/flashcards/1.1-checkpoint-A.md` (Steps 1–5; ⚠️ cards: Q1, Q2, Q3, library vs deployable,
  `package = false` placement, members string, rename-test meaning, staged-files commit). Deck is under `docs/guides/`, so git ignores it.
- 2026-12-14: the user wants the repo on GitHub to work from a second PC. Decision: **private repo for now, public later**.
  `docs/guides/` (guides and flashcard decks) stays git-ignored so it never enters history; the flashcard PNG/PDF stay in
  `~/Downloads/AKP Flashcards/`. Gave the push steps (SSH remote, push `main` + `p1.1-dev-environment`) for the user to run.
  `tests/` (Step 6, in progress) is untracked and wasn't part of the push.
