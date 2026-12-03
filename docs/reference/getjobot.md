# GetJoBot: the Hirey MCP server, the agent loop and the Telegram bot

[Overview](../how-it-works.md) · [Reference index](README.md)

A local, read-only MCP server over `prep.db` and getjo's `jobs.db`. An MCP client (Claude Code, MCP
Inspector, the agent loop) starts it and calls its tools. The agent loop answers one question with those
tools, from the terminal or from the user's Telegram chat through the bot. Code: `getjobot/`.

## Contents

- [The flow](#the-flow)
- [Files](#files)
- [Tools](#tools)
- [New offers](#new-offers)
- [The sent record](#the-sent-record)
- [What is never returned](#what-is-never-returned)
- [Read-only databases](#read-only-databases)
- [Logs and errors](#logs-and-errors)
- [The agent loop](#the-agent-loop)
- [The Telegram bot](#the-telegram-bot)
- [The tool-choice eval](#the-tool-choice-eval)
- [Install and run](#install-and-run)

## The flow

```mermaid
sequenceDiagram
    participant C as MCP client
    participant S as server.py
    participant Q as queries.py
    participant D as prep.db and jobs.db
    C->>S: "start the process, JSON over stdin and stdout"
    C->>S: "tools/list"
    S-->>C: "names, descriptions, argument limits"
    C->>S: "tools/call new_offers"
    S->>S: "check the arguments"
    S->>Q: "new_offers(settings, min_score, limit)"
    Q->>D: "open read-only, read, close"
    Q-->>S: "fixed columns"
    S-->>C: "total and offers"
```

The server has no port and no network: the client and the server talk over stdin and stdout.

## Files

| File | What it does |
| --- | --- |
| `getjobot/queries.py` | what may be read: read-only connections and fixed columns; standard library only |
| `getjobot/server.py` | the MCP tools: descriptions, argument limits, reply shapes, error messages |
| `getjobot/agent.py` | the agent loop and its command |
| `getjobot/offers.py` | the offer lists as text, written by code; standard library only |
| `getjobot/telegram.py` | the Telegram client: two methods, one chat; standard library only |
| `getjobot/bot.py` | the Telegram bot: who is answered, the polling loop and its command |
| `getjobot/evals/` | the tool-choice eval: questions, made-up data, marking, runs and report |
| `getjobot/requirements.txt` | the `mcp` and `anthropic` SDKs and everything they bring, pinned, for `getjobot/.venv` only |
| `getjobot/labs/` | hands-on sheets on example data |

`server.py` calls `queries.py`, never the reverse, so the data rules are tested without the SDK.
`prep/` never imports `getjobot/`; `getjobot/` uses `prep/getjo.py`, `prep/db.py` and `prep/config.py`.

## Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `new_offers` | `min_score` 0-10 (default 6), `limit` 1-25 (default 10) | `total` and `offers`, newest first |
| `new_top_offers` | none | `offers` (at most five) and the counts below |
| `sent_offers` | none | `offers` of the last list sent, `sent_at`, `waiting_decision` |
| `list_applications` | `stage`, one of the application statuses | `total` and `applications`, last changed first |

`new_offers` lists open getjo jobs that are neither tracked nor decided, as New offers does before its own
filters ([applications.md](applications.md)). Each offer has `id`, `company`, `title`, `location`, `url`,
`score`, `first_seen`, `posted_at` and `expires_at`. `total` also counts the offers beyond `limit`.
There is no other filter, so the description asks the client to fetch 25 before filtering itself.

`list_applications` lists every application at one stage now ([allowed values](database.md)). Each has `id`,
`company`, `role`, `status`, `tier`, `link`, `date_applied` and `last_contact`. An
offer skipped without an application (`job_decisions`) is not counted at `skipped`.

## New offers

`new_top_offers` gives the next offers never sent before. Code decides what is new; Claude only picks the tool.

- **Order:** the week's Top 5 first (`section` top), by the dashboard's own rule
  ([search.md](search.md#the-weeks-picks)), then the other passed jobs scored 6 or more (`more`), by rank.
- **At most five per list**, so one list can hold both. "Show more" is the same call again.
- **Ready** means the screen, the brief, the company research and the CV fit are all saved.
- **CV fit** (out of 10) is shown and neither filters nor ranks.
- **Checked at each call:** closed, expired, decided, tracked and no longer passing jobs are left out.
- **Recruiters' invitations** keep their place in the Top 5 rule but are left out: the user has them already.
- **No criteria file** is an error, as there is no Top 5 without it.

| Count | What it counts |
| --- | --- |
| `more_left` | ready offers beyond this list |
| `still_checking` | unsent jobs at the screen, or passed and not ready |
| `held` | unsent jobs scored 6 or more whose interview style is unknown |
| `waiting_decision` | offers sent earlier, still open and not acted on |

`sent_offers` gives the last list ("show them again") with each job's `state` now: waiting, closed, no longer passes,
or what the user did (interested, applied, skipped, tracked). It records nothing.

## The sent record

```mermaid
sequenceDiagram
    participant B as bot.py
    participant A as agent.py
    participant T as Telegram
    participant D as prep.db
    B->>A: "question"
    A-->>B: "answer, and the tool's offers as data"
    B->>B: "offers.py writes the list under the answer"
    B->>T: "sendMessage"
    T-->>B: "accepted"
    B->>D: "record_sent: the offers in that list"
```

- **Where:** the `sent_offers` table in `prep.db`, one row per job, with the list it came in.
- **Who writes:** `bot.py` only. The server reads it with `mode=ro` and takes a missing table as nothing sent.
  The terminal and other MCP clients mark nothing.
- **The list is written by code,** so what is recorded is what was sent. Each job field is put on one line and cut.
- **Not recorded:** a list Telegram refused, or one whose answer failed, was refused or was cut off.
- **A list may come twice** when Telegram's acceptance is lost, or the record fails. It is never lost.

## What is never returned

- The user's own pay: `applications.pay` and the pay gate's result.
- Job descriptions, message text, and an application's notes, contact and next action.

Columns are chosen by name in `queries.py`, which is the safeguard. The reply shapes in `server.py`
describe and check the reply, but do not filter it: the SDK also sends the reply as text, unfiltered.

A pay figure an employer puts in a job title may be shown. Job text comes from public boards and is
returned as it is, so it can hold instructions aimed at a model. The server tells the client to treat it
as data, and its tools can only read.

## Read-only databases

Both databases are opened with SQLite's `mode=ro` for each call and closed after it. `prep.db` is not opened
with `db.connect`, which creates the file and changes its schema. A missing database is an error.

`prep.db` is in WAL mode: a read-only reader may create `prep.db-wal` and `prep.db-shm` beside it, so its
folder must be writable. `immutable=1` is not used: it misses changes still in the WAL.

## Logs and errors

Stdout carries the MCP messages, so logs go to stderr: the tool name, its time and, for a database error
or a bug, the error's type (never its text). The SDK's own logs are off, because its tracebacks may hold database values. An argument outside its
limits is refused before the tool runs, with an error the model can read and correct.

## The agent loop

```mermaid
sequenceDiagram
    participant U as terminal
    participant A as agent.py
    participant S as server.py
    participant C as Claude API
    U->>A: "question"
    A->>S: "start, tools/list"
    S-->>A: "tools"
    loop "at most 6 rounds"
        A->>C: "system prompt, tools, all messages so far"
        C-->>A: "tool requests"
        A->>S: "tools/call, one by one"
        S-->>A: "rows or an error"
    end
    C-->>A: "answer"
    A-->>U: "answer on stdout"
```

A round is one call to Claude. Claude asks for tools; the program runs them. The loop ends when Claude
answers. If the sixth reply still asks for tools they are not run, and a fixed message is printed.

- **One question per run.** Nothing is kept between runs.
- **Model:** `claude-sonnet-5-5`, or the one in `GETJOBOT_MODEL`. There is no fallback to another model.
- **Tools** come from the server's own list, so a new tool needs no change here.
- **Tool errors** (a bad argument, an unknown tool) go back to Claude, which can correct itself.
- **Refusals, cut-off replies and API errors** give a short message. The exit code is 1 when Claude or the
  server could not be used, 2 when the key is missing or `--trace` is refused.
- **What leaves the Mac:** the question and the tools' rows go to the Claude API, and each run is paid.
- **The key** is read from `ANTHROPIC_API_KEY`. The server process does not get it.

`--trace` prints the system prompt, the tools and every message to stderr. It is refused unless both
databases are `data/example.db` and `data/example-getjo.db`.

## The Telegram bot

```mermaid
sequenceDiagram
    participant T as Telegram
    participant B as bot.py
    participant A as agent.py
    loop "until stopped"
        B->>T: "getUpdates, wait up to 50 s"
        T-->>B: "messages"
        B->>T: "confirm them"
        B->>B: "the user's private chat? if not, drop"
        B->>A: "question"
        A-->>B: "answer"
        B->>T: "sendMessage to the one chat"
    end
```

The bot asks Telegram for messages (long polling), so it has no public address and opens no port. It uses
getjo's bot account: getjo only sends to it.

### Who is answered

`GETJOBOT_CHAT_ID` is the user's id. A message counts only when it is in a private chat and both its chat
and its sender are that id. Every other message is dropped: no reply, no call to Claude, and the log says
only `ignored a message`. The client sends to that id alone; its `send` takes no chat.

### What a message does

- **Each message is a separate question**, answered one at a time by the agent loop. Nothing is remembered.
- **Confirmed before answered.** After a crash a question is lost, never asked and paid for twice.
- **Messages sent while the bot was off are dropped** at the start. While the Mac sleeps the bot only
  pauses, so a message sent then is answered when it wakes.
- `/start` and messages without text get a fixed reply, with no call to Claude.
- An answer takes at most 300 seconds; a longer one is stopped with a message.
- Replies are plain text without link previews, split when longer than Telegram allows (4096).

### Errors

- Claude or the server fails: a short reply, and the bot goes on.
- Telegram cannot be reached or is busy: tried again after 5 seconds, then longer, up to 60 (or as long as
  Telegram asks).
- A reply that cannot be sent is logged, and not sent again.
- Telegram answers 401 or 404 (wrong token) or 409 (another program polls the same bot, or a webhook is
  set): the bot stops with one line and exit code 1. A missing or wrong setting is exit code 2.

Logs hold tool names, timings and error types: never a message, the chat id or the token. Telegram's bot
chats are not end-to-end encrypted, so questions and answers are readable by Telegram.

## The tool-choice eval

```mermaid
sequenceDiagram
    participant R as evals/run.py
    participant A as agent.py
    participant S as server.py
    participant C as Claude API
    participant F as data/getjobot-evals
    R->>R: "build the made-up databases in a temporary folder"
    loop "each question in cases.toml"
        R->>A: "question, model"
        A->>S: "tools/call"
        A->>C: "metered calls, up to the limit"
        A-->>R: "answer and all messages"
        R->>R: "score.py: expected calls or not"
        R->>F: "save the run"
    end
    R->>F: "report: read the saved runs"
```

It asks whether the agent calls the right tool with the right arguments, on one model at a time. The model in
the agent loop is chosen from six runs: Haiku, Sonnet and Opus, twice each. Effort, prompt and tools are the
bot's own. These models take no temperature, so two runs show that answers vary, not by how much.

### Questions and marks

`cases.toml` holds the questions, the accepted calls and, optionally, a `read` note; its header has the rules.
Each question starts a new conversation, as each message to the bot does, so "Show more." and "Show them again."
are asked with nothing before them. The made-up data holds two jobs already sent and more ready ones than one list.
`score.py` marks them in code, with no second model. A pass is about the calls only: an answer can still be
misleading, which is what the note is for. A question fails when a call is missing, extra or rejected by the
server, or when there was no proper answer (refused, cut off, round limit). An API error is no result.

### Commands

| Command of `getjobot.evals.run` | What it does |
| --- | --- |
| `check` | checks `cases.toml` against the server's tools; free |
| `run --model M --run 1 or 2 --max-usd N` | asks every question once; paid. `--replace` repeats a saved run |
| `report`, `report --case ID` | the saved runs side by side, or the calls and answers to one question; free |

`--max-usd` is a limit on all runs together: every call's cost is added to `spent.jsonl`, also for runs replaced
later. It is checked before each call, so one call can go over it. Costs come from token counts and list prices
in `run.py`, not from the bill.

### Saved runs

One file per run, `data/getjobot-evals/<model>-run<N>.json` (gitignored), saved after every question:

- `format`, `created_at`, `model`, `run`, `complete`, `cost_usd`, and `schemas`, the tools' arguments;
- `set_hash`: the questions, the data, the tools, the prompt and the loop limits. Runs of another set are left
  out of the report;
- `cases`: `id`, `question`, `passed` (null: no result), `error`, `calls`, `answer` and `seconds`.

The accepted calls are not in `set_hash`: `report` marks the stored calls again and saves a changed mark.

## Install and run

```bash
/opt/homebrew/bin/python3.14 -m venv getjobot/.venv
getjobot/.venv/bin/pip install -r getjobot/requirements.txt
getjobot/.venv/bin/python -m unittest tests.test_getjobot_queries tests.test_getjobot_server \
  tests.test_getjobot_agent tests.test_getjobot_offers tests.test_getjobot_telegram tests.test_getjobot_bot \
  tests.test_getjobot_evals_score tests.test_getjobot_evals_run
```

The client runs `getjobot/.venv/bin/python -m getjobot.server` from the repository root (or with
`PYTHONPATH` set to it). Settings are Hirey's own ([configuration.md](configuration.md)). Without the SDKs,
`python -m unittest` skips the server, agent, bot and eval run tests. Trying it on example data:
[lab 1](../../getjobot/labs/1-mcp-server.md);
the eval: [lab 3](../../getjobot/labs/3-tool-choice-eval.md).

The key lives in a private file outside the repository, for example `~/.config/inter_prep/getjobot.env`
(one line, `ANTHROPIC_API_KEY=...`, readable only by its owner: `chmod 600`). One question on example data,
which calls the paid API:

```bash
python3 -m prep.seed_example
set -a; . ~/.config/inter_prep/getjobot.env; set +a
PREP_DB=$PWD/data/example.db PREP_GETJO_DB=$PWD/data/example-getjo.db \
  getjobot/.venv/bin/python -m getjobot.agent --trace "any new jobs?"
```

The bot needs two more lines in the same file, `GETJOBOT_TELEGRAM_TOKEN=...` (the bot account's token) and
`GETJOBOT_CHAT_ID=...` (the user's own numeric id). It runs until Ctrl-C, and each question is a paid call:

```bash
set -a; . ~/.config/inter_prep/getjobot.env; set +a
getjobot/.venv/bin/python -m getjobot.bot
```
