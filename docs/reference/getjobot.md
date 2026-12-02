# GetJoBot: the Hirey MCP server

[Overview](../how-it-works.md) · [Reference index](README.md)

A local, read-only MCP server over `prep.db` and getjo's `jobs.db`. An MCP client (Claude Code, MCP
Inspector, later the Telegram bot) starts it and calls its tools. Code: `getjobot/`.

## Contents

- [The flow](#the-flow)
- [Files](#files)
- [Tools](#tools)
- [What is never returned](#what-is-never-returned)
- [Read-only databases](#read-only-databases)
- [Logs and errors](#logs-and-errors)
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

There is no port and no network: the client and the server talk over stdin and stdout.

## Files

| File | What it does |
| --- | --- |
| `getjobot/queries.py` | what may be read: read-only connections and fixed columns; standard library only |
| `getjobot/server.py` | the MCP tools: descriptions, argument limits, reply shapes, error messages |
| `getjobot/requirements.txt` | the `mcp` SDK and everything it brings, pinned, for `getjobot/.venv` only |
| `getjobot/labs/` | hands-on sheets on example data |

`server.py` calls `queries.py`, never the reverse, so the data rules are tested without the SDK.
`prep/` never imports `getjobot/`; `getjobot/` uses `prep/getjo.py`, `prep/db.py` and `prep/config.py`.

## Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `new_offers` | `min_score` 0-10 (default 6), `limit` 1-25 (default 10) | `total` and `offers`, newest first |
| `list_applications` | `stage`, one of the application statuses | `total` and `applications`, last changed first |

`new_offers` lists open getjo jobs that are neither tracked nor decided, as New offers does before its own
filters ([applications.md](applications.md)). Each offer has `id`, `company`, `title`, `location`, `url`,
`score`, `first_seen`, `posted_at` and `expires_at`. `total` also counts the offers beyond `limit`.
There is no other filter, so the description asks the client to fetch 25 before filtering itself.

`list_applications` lists every application at one stage now ([allowed values](database.md)). Each has `id`,
`company`, `role`, `status`, `tier`, `link`, `date_applied` and `last_contact`. An
offer skipped without an application (`job_decisions`) is not counted at `skipped`.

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

## Install and run

```bash
/opt/homebrew/bin/python3.14 -m venv getjobot/.venv
getjobot/.venv/bin/pip install -r getjobot/requirements.txt
getjobot/.venv/bin/python -m unittest tests.test_getjobot_queries tests.test_getjobot_server
```

The client runs `getjobot/.venv/bin/python -m getjobot.server` from the repository root (or with
`PYTHONPATH` set to it). Settings are Hirey's own ([configuration.md](configuration.md)). Without the SDK,
`python -m unittest` skips the server tests. Trying it on example data:
[lab 1](../../getjobot/labs/1-mcp-server.md).
