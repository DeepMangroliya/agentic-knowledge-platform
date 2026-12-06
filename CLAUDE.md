# CLAUDE.md

**Before any step, follow the working agreement in `.claude/purpose.md`** (imported below, so it loads every session).
The short form: this is a learning-first project. Claude mentors, designs, explains and reviews; **the user writes
all application code**. Never write implementation code unless the user explicitly lifts that rule.

Track progress in `.claude/learning-log.md` and read it at the start of every session.

@.claude/purpose.md

## Repo map

- `docs/design/01–16`: finished system design (architecture source of truth). Roadmap in `15-implementation-roadmap.md`.
- `docs/adr/`: architecture decision records.
- `docs/guides/`: per-phase and per-pipeline implementation guides (written by Claude, implemented by the user).
- `api/openapi.yaml`, `schemas/`: contracts. `tools/capacity_model/`: capacity and cost model.
