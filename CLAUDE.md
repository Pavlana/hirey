# Hirey

A personal job-search and interview-prep workspace. It tracks applications, tasks and
interview preparation in one SQLite database (`prep.db`). It is driven through Claude Code
skills in this repo and a local web dashboard (`python -m prep.web`, `localhost:8765`: Applications,
with Pipeline and New offers views, at `/`; Learn at `/learn`;
Evals at `/evals`; Pipeline stats at `/stats`).
Both read and write the same database.

It sits next to **getjo** (job-radar), a separate project that polls public job boards,
scores each job against a CV with Claude, stores jobs in its own SQLite database
(`data/jobs.db`) and sends strong matches to Telegram. Hirey reads getjo's database
**read-only** to surface matches that are not yet tracked as applications (and, when getjo has
them, its `expires_at` / `last_seen` / `closed_at` columns to hide closed jobs). It never writes
to it and never imports getjo code.

Internal names keep the original name: the Python package `prep`, the settings folder
`~/.config/inter_prep/`, the launchd label `uk.inter-prep.dashboard`, the local checkout folder
`inter_prep` and the dev3 project.

## Never

The repository is public on GitHub. IMPORTANT, without exception:

- Never commit personal data (CV, notes, sessions, databases, pay), including in history, PR
  bodies and comments. The private files are listed below; `prep/privacy.py` enforces the list.
- Never write pay anywhere but the local database (see Rules).
- Never write to getjo's database: open it with SQLite URI `mode=ro`.
- Never apply to jobs, send email or post anywhere. Exception: `getjobot/bot.py` may reply in the
  user's own Telegram chat, the one chat id in its private settings, to a message from that user in
  it. It starts no conversation and writes to no other chat.
- Never bind the dashboard to anything but loopback.
- Never commit or push unless asked. Ask before anything outward-facing.

## How to work

1. Small fixes (one area, a few lines, the intent is clear) go straight to implementation.
   Larger changes, new features or anything touching several files: propose a short plan first
   (files, functions, data flow, one or two trade-offs) and wait for agreement.
2. Before coding, restate the request as acceptance criteria the user can check, in the user's
   terms ("clicking Save keeps the edit and shows Saved"). When the request can be read two ways,
   ask one short question instead of guessing. `docs/ROADMAP.md` holds the phase criteria.
3. Implement the smallest change that meets the criteria. Add or update tests, then run
   `python -m unittest`.
4. Verify it the way the user will use it (see "Done means verified").
5. Keep the docs current when components or data flow change: update the flow's diagram in
   `docs/how-it-works.md` and the one page in `docs/reference/` that owns the area (see "Writing the docs").
6. Finish each task with the summary below and a suggested commit message; finish each phase
   with a 5–10 line summary (what was built, where it lives, how to try it).

## Done means verified

Passing unit tests is not "done". A change is done when it has been run the way the user runs it.

- **Dashboard change** (a page, button, panel, popover, editor, anything in `prep/static/` or
  `prep/web.py`): start the dashboard on example data (see Gotchas) and drive it in a real
  browser: headless Chrome as `scripts/screenshots.py` does, or the browser tools when the
  session has them. Click every new or changed control, check the result on the page and after a
  reload, and check the browser console has no errors. Show a screenshot with `dev3 show-image`.
- **Agent round trip** (Assistant boxes, workers, skills): run it end to end on example data:
  send the message from the page, run the skill's CLI commands by hand, and see the reply or
  result appear on the page.
- **CLI or data change**: run the command on example data and read the output.
- **Review before reporting**: re-read the request and the acceptance criteria, then read the
  whole diff looking for bugs (missed callers, empty and error states, escaping).
- **Report with the checklist**: the summary and the PR body end with this "Verification" list,
  each line ticked with what was done, or left unticked with the reason:

  ```
  - [ ] Acceptance criteria: each one checked, and how
  - [ ] Tests: python -m unittest passes
  - [ ] Run as the user runs it: what was clicked or run, on which data
  - [ ] Browser console clean, screenshot shown (dashboard changes)
  - [ ] Diff read for bugs
  - Not verified: what, and why (or "nothing")
  ```

  Never tick a line that was not done; never write "works" or "fixed" for something not run.

## Judgement and honesty

- Agreement is not the default. When a request or a premise looks wrong, say so first, with the
  reason, then do what the user decides. Give the same answer however the question is phrased.
- Recommend one option with its reason; list alternatives only when the choice is the user's.
- Never invent: file names, functions, commands, flags, library APIs, numbers, facts about
  companies or people. Check (read the code, run it, read the docs, search) or say "not verified".
- Knowledge may be out of date. Before recommending a library, API, model or practice, check the
  installed version or current docs; do not propose deprecated approaches.
- Say which claims were checked and which are inferred. When an earlier answer was wrong, say so plainly.
- Clean code: follow the patterns already in the repo; small, named functions; no dead code, no
  commented-out code, no comments that restate the code; delete what a change makes unused.
- Do what was asked. Extra ideas are proposed in the summary, not built.

## Rules

- Python 3.11+. Standard library by default. A third-party library is allowed only when it does
  something hard to do well without it, is widely used and maintained, brings few dependencies,
  is pinned to an exact version in `requirements.txt`, and the PR that adds it says why.
  Frameworks, ORMs and pydantic stay out. Today: WeasyPrint, for the tailored CV PDF only
  (`prep/cvpdf.py` imports it lazily, so everything else runs without it).
- Exception: `getjobot/` may use the official `mcp` and `anthropic` SDKs (they bring pydantic), in its
  own virtual environment `getjobot/.venv`, with every package pinned exactly in
  `getjobot/requirements.txt`. Nothing in `prep/` imports them.
- Type hints on public functions. Small functions. No abstractions before two real uses.
- Settings are read with `tomllib` from `$INTERPREP_SETTINGS`, else `config/settings.toml`
  (gitignored, per-checkout override), else `~/.config/inter_prep/settings.toml` (the normal
  place: shared by worktrees, launchd and the app, no env vars needed). Env vars override keys.
- Logging with `logging` to stdout. Never log CV text, personal notes, pay, agent-thread messages
  or request bodies.
- Exception: the GetJoBot server, agent and bot log to stderr, because stdout carries the MCP messages and
  the answer. Tool names and timings only; the agent's `--trace` prints messages on example data only.
- GetJoBot's only database write is `sent_offers`, by `getjobot/bot.py` after Telegram accepts a list. The
  server opens both databases read-only and the agent writes nothing.
- The dashboard never renders `applications.pay` and escapes every database value.
  Agent-thread messages are shown verbatim, so they may contain pay the user pasted.
- Pay/salary is stored only in the local database: `applications.pay`, and agent-thread messages
  (`application_messages`) as the user pasted them. Never in committed files, fixtures, examples,
  logs, commit messages, the dev3 ping, or anything an agent writes (comments, tasks, replies,
  research, fit or tailored CV files) unless the user asks.
- Committed docs are impersonal (no "you/your") and say nothing about private files' contents.
- Allowed values for status/kind/tier columns are validated in Python (`prep/db.py`), not by
  SQLite CHECK constraints, so later phases can add values without a table rebuild.
- Schema changes: new tables via `CREATE TABLE IF NOT EXISTS`; new columns on existing tables
  via `MIGRATIONS` in `prep/db.py`.
- Tests use `unittest`, never touch the network, the real getjo database or private files.
  getjo tests build a fixture database from `tests/fixtures/example.json`.

## Gotchas

- Paths to getjo and private data are absolute. Never use relative paths such as `../getjo`:
  the code runs from dev3 worktrees, where relative paths point elsewhere.
- In a worktree, run the dashboard on a port other than 8765 (the real one runs there).
- On example data, set `PREP_ASSISTANT_TASK=`, `PREP_PREP_ASSISTANT_TASK=` and `PREP_WORKER_*=` to
  empty, or the code messages the real assistants and workers.
- Personal working preferences live in `CLAUDE.local.md` (gitignored; dev3 links it into each
  worktree). Read it when present.

## Private files (gitignored, never committed)

`cv.md`, `cv-facts.md`, `cv-final-proposed.md`, `notes/` (including `notes/criteria.md`), `sessions/`, `companies/`, `fit/`, `cv-tailored/`, `cv-history/`, `learn/`, `mock-interview-kit.md`, `stories.md`, `gaps.md`,
`design-cases.md`, `*.docx`, `*.xlsx`, `*.pdf`, `data/*`, `*.db`, `config/settings.toml`, `*.env`,
`.claude/skills/board/`, `CLAUDE.local.md`.
They live in the folder named by `private_dir`. Committed templates use the `.example` suffix
(`cv.example.md`, `cv-facts.example.md`, `criteria.example.md`, `learn.example.md`, `config/settings.example.toml`).

## Layout

```
prep/            the package: cli.py (commands the skills call), web.py (dashboard server), db.py (schema,
                 allowed values), static/ (CSS, JS); docs/docs-map.json says which doc page owns each module
.claude/skills/  one folder per skill; each SKILL.md calls python -m prep.cli <command>
.claude/settings.json  hooks: SessionStart queue line; PreToolUse privacy check before commit, push, PR
getjobot/        the GetJoBot MCP server, agent loop and Telegram bot, with its own .venv and pinned libraries; evals/ holds the tool-choice eval, labs/ hands-on sheets
tests/           unit tests; fixtures/example.json holds made-up data (fictional companies only)
scripts/         pre-commit and claude_privacy_hook.py (privacy checks), screenshots.py (docs screenshots)
docs/            how-it-works.md (overview), reference/ (one page per area), usage.md (setup, every command),
                 ROADMAP.md (phases + acceptance)
config/ launchd/ data/ requirements.txt   settings template, dashboard launchd job, local databases, pins
```

## Writing the docs

- `docs/how-it-works.md` is the entry point: system diagram, components, one diagram per key flow,
  data model, boundaries. Aim for a 10-minute read; detail goes to `docs/reference/`.
- Each fact lives on the one reference page that owns its area; other pages link to it.
- Diagrams in Mermaid (GitHub renders it): one per flow, labelled arrows, quoted labels.
- No table cell longer than about 200 characters; long detail becomes a subsection or a list.
- A heading every screenful; plain, impersonal sentences; define a term once and link to it.
- Every page starts with the nav line, a short intro and a Contents list.
- Before `dev3 pr create`, run `/docs-sync` (`python -m prep.docs_check --changed origin/main` must
  pass). CI runs the same check; a change that needs no doc update says `Docs: not needed, <reason>`
  in the PR. `docs/docs-map.json` says which page owns which code; `scripts/screenshots.py` retakes
  screenshots on example data. Details: docs/reference/README.md, "Keeping the docs in step".

## Commands

Every `prep.cli` command, with what it does: `docs/usage.md` ("Commands") and the reference pages.
Each skill's `SKILL.md` lists the commands it uses. For building and checking:

- Tests: `python -m unittest` (includes the docs check and the privacy check)
- Docs check: `python -m prep.docs_check [--changed origin/main]`; screenshots: `python scripts/screenshots.py`
- Privacy check: `python -m prep.privacy` (tracked files) or `--staged`
- Example data: `python -m prep.seed_example`, then
  `PREP_ASSISTANT_TASK= PREP_PREP_ASSISTANT_TASK= PREP_WORKER_RESEARCH= PREP_WORKER_COMMS= PREP_DB=data/example.db PREP_GETJO_DB=$PWD/data/example-getjo.db python -m prep.web --port 8766`
  (or `python -m prep.cli today` in place of `prep.web`); Evals: add `PREP_GETJO_REPO=$PWD/data/example-getjo-repo PREP_GETJOBOT_EVALS=$PWD/data/example-getjobot-evals`;
  criteria: add `PREP_CRITERIA_FILE=$PWD/criteria.example.md`
- CV PDF of any Markdown: `.venv/bin/python -m prep.cvpdf cv.example.md data/example-cv.pdf` (`--html` prints the HTML)
