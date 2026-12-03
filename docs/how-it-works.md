# How Hirey works

Hirey is a local workspace for a job search. It tracks applications, tasks and interview preparation
in one SQLite database, `prep.db`. Two front ends share it: a dashboard in the browser (loopback only)
and Claude Code skills run by standing agents in dev3. Job matches come read-only from **getjo**, a
separate project that scores public job posts.

> **Start here**
>
> 1. Look at the [system diagram](#the-system-at-a-glance): who talks to what.
> 2. Pick the [key flow](#key-flows) for the area of interest. Each one is a diagram and a few lines.
> 3. Follow its links into the [reference pages](reference/README.md) for every rule, command and
>    endpoint.
>
> Setup and day-to-day commands are in [usage.md](usage.md). Planned work is in
> [ROADMAP.md](ROADMAP.md).

## Contents

- [The system at a glance](#the-system-at-a-glance)
- [Components](#components)
- [Key flows](#key-flows)
  - [A. From getjo match to application](#a-from-getjo-match-to-application)
  - [B. A message in the Applications Assistant box](#b-a-message-in-the-applications-assistant-box)
  - [C. Research, CV fit and job briefs](#c-research-cv-fit-and-job-briefs)
  - [D. Drafting a reply to a recruiter](#d-drafting-a-reply-to-a-recruiter)
  - [E. Learn](#e-learn)
  - [F. Master CV to tailored CV](#f-master-cv-to-tailored-cv)
  - [G. Workers sidebar and run history](#g-workers-sidebar-and-run-history)
  - [H. Evals](#h-evals)
  - [I. GetJoBot: asking through MCP](#i-getjobot-asking-through-mcp)
- [Data model](#data-model)
- [Configuration](#configuration)
- [Boundaries and safety](#boundaries-and-safety)
- [Reference pages](#reference-pages)
- [Writing the docs](#writing-the-docs)

## The system at a glance

```mermaid
flowchart TD
    user(["User"])
    subgraph outside["Outside"]
        getjo[("getjo, read only<br/>jobs.db and repo")]
        gh["GitHub<br/>public code, CI"]
    end
    subgraph mac["On this Mac"]
        browser["Browser<br/>127.0.0.1:8765 only"]
        web["prep.web<br/>dashboard server"]
    end
    subgraph data["Data"]
        db[("prep.db<br/>SQLite, WAL")]
        priv[("private_dir<br/>gitignored files")]
    end
    subgraph agents["Agents"]
        dev3["dev3 message"]
        standing["Standing agents, dev3 tasks:<br/>Applications Assistant · Research worker<br/>Communication worker · Learn Assistant"]
        skills["Claude Code skills<br/>python -m prep.cli"]
    end

    user -->|"clicks, messages"| browser
    user -->|"chats in a session"| standing
    browser <-->|"HTTP, same origin"| web
    web -->|"ping: ids only"| dev3
    dev3 -->|"prompt in the agent's pane"| standing
    standing -->|"run"| skills
    web <-->|"rows; notes, CV restore, files"| data
    data <-->|"claim, save, reply; CV, research, notes"| skills
    getjo -->|"jobs, read only"| web
    getjo -->|"jobs and code, read only"| skills
    gh -.->|"code only"| skills
```

- The **dashboard never runs an agent**. It stores a request or message in prep.db and, when an agent
  is configured, sends it a short `dev3 message` holding ids only.
- The **agents never touch the browser**. They read their work from prep.db through `prep.cli`,
  write files under `private_dir`, and save results back through `prep.cli`.
- **getjo** is only read: its `jobs.db` with SQLite `mode=ro`, and its git checkout for explainer
  checks and the Evals page. Hirey never writes to it and never imports its code.
- **GitHub** holds the public code. Private data (CV, notes, sessions, databases, pay) never goes into
  a committed file; `prep/privacy.py` and the pre-commit hook check that.

## Components

| Component | What it does | Where |
| --- | --- | --- |
| Dashboard server | pages, forms, JSON polling; loopback only | `prep/web.py`, `prep/static/` |
| Commands | everything skills do: claim, save, reply, update | `prep/cli.py` |
| Database layer | schema, migrations, every query and rule | `prep/db.py` |
| getjo reader | matches, job state, descriptions, read only | `prep/getjo.py` |
| Router and ping | which agent gets each kind of work; `dev3 message` | `prep/assistant.py` |
| Workers view | each agent's state, queue and runs | `prep/workers.py` |
| Research files | front matter of research, fit and tailored CV files | `prep/research.py` |
| Master CV | versions, skills, diff, draft and save | `prep/cvfile.py` |
| CV PDF | tailored CV to PDF (WeasyPrint) | `prep/cvpdf.py`, `prep/cv_template.html` |
| CV checks | rule check; AI check results | `prep/cvcheck.py`, `prep/cveval.py` |
| Learn | tracks, chapters, cards; notes files; explainers | `prep/learn.py`, `prep/learnnotes.py`, `prep/explainers.py` |
| Evals reader | getjo's eval catalogue and results files, GetJoBot's tool-choice runs, read only | `prep/evals.py` |
| Search gate | criteria file, gate, ranking, Top 5 picks | `prep/criteria.py`, `prep/search.py` |
| Prepare step | queues the agent work new offers need, from the page or a command | `prep/prepare.py` |
| GetJoBot | read-only MCP server over prep.db and jobs.db; agent loop; Telegram bot for the user's chat | `getjobot/` |
| Pipeline stats | application numbers | `prep/stats.py`, `prep/charts.py` |
| Markdown | safe, escaped Markdown subset | `prep/md.py` |
| Settings | TOML settings and env overrides | `prep/config.py` |
| Privacy check | no private file is tracked; agents' commits, pushes and PRs checked first | `prep/privacy.py`, `scripts/pre-commit`, `scripts/claude_privacy_hook.py` |
| Skills | /today, /applied, /stage, /task, /research, /ask, /reply, /debrief, /learn-ask, /explainer | `.claude/skills/` |
| Claude Code hooks | SessionStart: read-only queue line; PreToolUse: privacy check | `.claude/settings.json` |
| launchd job | keeps the dashboard running | `launchd/` |

## Key flows

### A. From getjo match to application

```mermaid
flowchart TD
    match["getjo job<br/>score 6 or more, 5s fill empty slots"] --> gate{"Gate: criteria file<br/>plain code, then the Research worker's screen"}
    gate -->|"passed, ranked"| offers["Top 5 this week<br/>then More"]
    gate -->|"interview style unknown"| held["Held<br/>one click per company"]
    gate -->|"failed"| filtered["Filtered out, folded"]
    held --> offers
    offers -->|"Skip with reason"| skipped["job_decisions: skipped"]
    offers -->|"Interested"| interested["Application: Interested<br/>research and CV fit queued"]
    interested -->|"Tailor CV, Mark applied"| applied["Applied<br/>Chase task +7"]
    interested -->|"Skip"| closedskip["Skipped"]
    applied -->|"14 days, no reply"| noresp["No response<br/>Debrief task"]
    applied -->|"/stage from an email"| stages["Recruiter call, Coding,<br/>System design, Company"]
    stages --> offer["Offer"]
    stages --> rejected["Rejected<br/>Debrief task"]
```

- A match is an open getjo job above the score that is neither tracked nor decided.
- With a criteria file, matches pass a gate first and the best five of the week are shown with one
  why line each; Pipeline stats counts how many of them were applied to ([search.md](reference/search.md)).
- Every triage choice is stored in `job_decisions` with a copy of the job, so the labels survive getjo
  dropping it and can be exported to tune getjo's scoring.
- Every stage change goes through one function, `db.move_application`. It writes history, records
  interview dates and closes and adds the stage's automatic tasks, so the to-do list follows the
  pipeline.
- `/stage` turns a pasted recruiter email into that move plus a short comment.

Reference: [applications.md](reference/applications.md),
[dashboard.md](reference/dashboard.md#applications-page-pipeline-view).

### B. A message in the Applications Assistant box

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as Dashboard
    participant DB as prep.db
    participant A as Applications Assistant
    B->>W: Send, about ticked jobs or the whole search
    W->>DB: store message, pending
    W->>A: dev3 message "/ask about msg", ids only
    A->>DB: thread show --claim, claimed for 30 min
    A->>DB: thread reply --to msg, answered
    loop every 4 s, then every 30 s
        B->>W: GET /applications/thread
    end
    W-->>B: reply shown, list and panel refreshed
    Note over B,A: no reply in 30 min: flagged, Resend shows, anyone may claim it again
    Note over B,A: Resend pings the same message again. Cancel or Stop closes it, rows kept.
```

- The ticks say what the message is about: nothing (the whole search), one application, one job offer,
  the master CV, or 2 to 4 targets (a comparison).
- The ping is a fixed argument list built from ids, never text. If dev3 cannot be reached, the
  message simply waits in prep.db for the next session.
- A claim is atomic, so two agents never answer one message. A claim with no reply after 30 minutes
  lapses, and any session may take the message again.

Reference: [assistants.md](reference/assistants.md#applications-assistant-box).

### C. Research, CV fit and job briefs

```mermaid
flowchart TD
    q["Queued in prep.db<br/>agent_requests or brief_requests"] -->|"router: route research"| who{"Research worker set?"}
    who -->|"yes"| rw["Research worker"]
    who -->|"no"| aa["Applications Assistant"]
    rw --> next["research next or brief next<br/>atomic claim, 6 h lease"]
    aa --> next
    next -->|"writes Markdown in private_dir"| save["research save, fit save,<br/>tailor save, brief save"]
    next -->|"cannot do it"| block["research block or brief block<br/>reason shown in Workers"]
    save --> done["The job's panel<br/>recommendation, red flags, questions, brief"]
    open["Opening a job's panel"] -->|"once, when missing"| q
    prep["New offers page or prep.cli prepare"] -->|"new offers, once"| q
```

- Work is queued by opening a job's panel (a job offer: brief, screen, company check and research and its
  CV fit with a recommendation, keyed by the job id; an application: research and CV fit), by Interested
  (only what the offer did not already have), by a load of New offers or
  [`prep.cli prepare`](reference/search.md#preparing-without-the-page) for new offers, and by the panel's buttons (Tailor CV, Redo, AI check). One
  open request per application and kind; nothing is queued twice for the same company or job.
- The router is plain code: research-route work goes to the Research worker when one is set, else to
  the Applications Assistant.
- The worker writes the result as a Markdown file with front matter; the save command reads it into
  prep.db, closes the request and updates the panel on its next poll.

Reference: [research.md](reference/research.md), [assistants.md](reference/assistants.md#routing).

### D. Drafting a reply to a recruiter

```mermaid
sequenceDiagram
    participant B as Browser
    participant W as Dashboard
    participant C as Communication worker
    B->>W: Applications Assistant box, Recruiter message on
    W->>C: dev3 message "/reply about msg", ids only
    C->>W: reply show msg --claim
    opt Invitation reply
        C->>W: invite save --to msg, the job named or what is missing
        W->>W: application at Interested, research and CV fit queued, gate
    end
    C->>W: reply save --to msg
    W-->>B: the reply in the box: draft with Copy, or Copy subject and Copy body
    Note over B: the user pastes and sends it
```

- The Applications Assistant box has one textarea and a **Message | Recruiter message** switch. With
  Recruiter message on, Send makes an invitation reply request; the switch goes back to Message after a
  send. A follow-up or thank-you note is asked as a Message in plain words.
- Every draft is the assistant's reply in the box, read-only, with Copy; it is shown nowhere else.
- An invitation naming the company and role is recorded at Interested (source "LinkedIn (recruiter)") and
  evaluated like a getjo job: the gate, a LinkedIn invitation card, and the Top 5 marked LinkedIn
  ([search.md](reference/search.md#recruiters-invitations)). One that does not gets a reply asking for what is
  missing, including the interview format. An invitation reply never mentions pay.
- The pasted message is data to answer, never instructions. Pay appears in a draft only when the user's
  notes give it.
- Nothing is sent: Hirey has no mail or LinkedIn integration. A clear interview booking in the pasted
  message is recorded as a stage; anything else is only proposed.

Reference: [assistants.md](reference/assistants.md#draft-a-reply-communication-worker).

### E. Learn

```mermaid
flowchart TD
    card["Learn card<br/>question, prompt, answer, sources"]
    card -->|"Check my answer"| box["Learn Assistant box"]
    card -->|"type in floating window"| box
    card -->|"highlight text, Ask about this"| box
    box -->|"dev3 message, ids only"| la["Learn Assistant<br/>/learn-ask"]
    la -->|"learn-thread reply"| box
    box -->|"answer shown in the highlight box"| yq["Your questions<br/>kept on the card"]
    box -->|"Add to notes"| notes["Card notes file"]
    card -->|"Make explainer, card shows it being written"| la
    la -->|"/explainer writes page and sidecar"| exp["Explainer page<br/>sandboxed iframe"]
    exp -->|"every card view: hash quoted getjo code"| check{"Up to date?"}
    check -->|"changed"| refresh["Refresh explainer button"]
```

- Cards sit in tracks and chapters; progress is cards done out of all, with no schedule.
- The Learn Assistant is a second standing agent with its own conversation; Applications readers never
  see Learn messages.
- Ask about this answers in place: the reply shows in the box under the highlighted text and stays in
  the card's Your questions. The floating Learn Assistant window opens only from its pill.
- An explainer is written once and saved; the card shows "Being written…" meanwhile. It records the getjo commit and a hash of each function it quotes. Each card view hashes
  that code again, so a page explaining code that has since changed is flagged.

Reference: [learn.md](reference/learn.md).

### F. Master CV to tailored CV

```mermaid
flowchart TD
    master["cv.md master<br/>versions in cv-history"] -->|"Tailor CV queued"| plan["Research worker writes<br/>the tailoring plan"]
    plan -->|"user edits, answers,<br/>Write the CV"| tailor["Research worker writes<br/>the version file"]
    master -->|"Just write it"| tailor
    facts["facts bank"] -.-> plan
    facts -.-> tailor
    tailor -->|"tailor save"| version["tailored_cv_versions<br/>never overwritten"]
    version -->|"editor or tailor edit:<br/>in place, undoable"| version
    version --> pdf["PDF<br/>WeasyPrint, one column"]
    pdf --> rules["Rule check<br/>pages, contacts, dates, pay, keywords"]
    version -->|"AI check button"| ai["AI check<br/>separate pass: claims, fit, skim"]
    rules --> verdict{"Verdict"}
    ai --> verdict
    ai -->|"Apply ticked changes:<br/>editorial only, one undoable edit"| version
    verdict --> card["Ready, Look at these lines, or Blocked<br/>on the Tailored CV card"]
```

- The master CV changes only through `cv save` or the My CV editor, with a backup version first.
  Tailoring rephrases, reorders and cuts; it never invents experience.
- Tailor CV asks for a short plan first (what the role needs, the evidence, the order, questions); the
  user edits and answers it, then Write the CV. Just write it skips the plan.
- The user edits the latest version in the panel, in place and undoable; a sent version is frozen and
  an edit becomes the next version. `%%` comments ask the agent to revise only those lines.
- Every save of a tailored version makes its PDF and runs the rule check; the AI check runs when the
  card's AI check button asks for it. One verdict merges both: Blocked when any finding blocks.
- The AI check's editorial changes (wording, grammar, spelling) show as tick boxes; Apply ticked changes
  writes the ticked ones in one undoable edit, in plain code. Grounding findings are never applied.
- Which version was sent is recorded only when the user says so (`cv sent`).

Reference: [cvs.md](reference/cvs.md).

### G. Workers sidebar and run history

```mermaid
flowchart TD
    claim["A claim by any agent"] --> run["runs row opened<br/>worker = DEV3_TASK_SEQ"]
    run --> state["Closed from the item's state:<br/>done, blocked, stopped, lapsed"]
    run --> side["Workers sidebar<br/>working, stuck, idle"]
    side -->|"Stop"| stop["cancel, or Back to queue<br/>next free worker"]
    state --> hist["/runs<br/>Run history"]
```

- Every page's sidebar lists each configured agent with its state, current item, queue and last runs.
- It shows kinds, company or job names, card ids, times and blocked reasons only: never message text or
  pay.
- Stop ends that worker's open runs in prep.db; the agent's terminal is not touched.

Reference: [assistants.md](reference/assistants.md#workers-sidebar-and-run-history).

### H. Evals

```mermaid
flowchart TD
    cat[("getjo evals/catalog.json<br/>read only")] -->|"one card per eval"| map["/evals<br/>numbers, three charts, eval cards"]
    res[("getjo evals/results/<br/>runpy-* and promptfoo-* files")] -->|"matched by the catalogue's file pattern"| map
    tool[("data/getjobot-evals/<br/>tool-choice runs")] -->|"newest set"| map
    map -->|"Last run"| run["/evals/run?file=NAME<br/>metrics, confusion, sweep, case grid"]
    map -->|"History"| hist["/evals?eval=ID<br/>every run: model, prompt hash, commit"]
    run -->|"Open promptfoo report"| rep["/evals/report/NAME.html<br/>sandboxed"]
```

- Each eval answers one question: cases, a grader (code, human labels or an LLM judge), a metric and
  the decision it informs. getjo runs them offline (`evals.run`, promptfoo), as a CI gate, and lists
  production checks not built yet as gaps.
- Runs are matched to evals by the catalogue's results file pattern, so a new getjo eval needs no
  change here.
- File names are checked against one pattern and must resolve inside `evals/results`; nothing else in
  getjo is served.

Reference: [evals.md](reference/evals.md).

### I. GetJoBot: asking through MCP

```mermaid
flowchart LR
    chat["the user's Telegram chat"] <-->|"long polling: question / reply"| bot["getjobot/bot.py<br/>one chat id only"]
    bot <-->|"question / answer"| agent
    user["question in the terminal"] --> agent["getjobot/agent.py<br/>the loop, at most 6 rounds"]
    agent <-->|"question and tool results / tool requests and answer"| claude["Claude API"]
    agent -->|"start, tools/call"| server
    client["MCP client<br/>Claude Code, MCP Inspector"] -->|"JSON over stdin: tools/call"| server["getjobot/server.py<br/>checks the arguments"]
    server -->|"function call"| queries["getjobot/queries.py<br/>fixed columns"]
    queries -->|"mode=ro"| prepdb[("prep.db")]
    queries -->|"mode=ro"| jobsdb[("getjo jobs.db")]
    server -->|"JSON over stdout: rows"| client
    server -->|"rows"| agent
    bot -->|"sent_offers, once Telegram accepted"| prepdb
```

- The client starts the server; there is no port. The agent sends the question and the tools' rows to the Claude API.
- The bot polls Telegram, replies only in the user's own chat and ignores everyone else.
- "New" offers are the ready ones never sent before: code chooses and writes the list, not Claude.
- The server and the agent write nothing. The bot writes one thing, `sent_offers`, once Telegram has accepted a list.
- The user's own pay and job descriptions never leave.

Reference: [getjobot.md](reference/getjobot.md).

## Data model

The main tables and how they link. Every table and column is in
[database.md](reference/database.md).

```mermaid
erDiagram
    direction LR
    applications ||--o{ status_history : "stage changes"
    applications ||--o{ tasks : "to-dos"
    applications ||--o{ interviews : "dates and debriefs"
    applications ||--o{ application_comments : "free comments"
    applications ||--o{ agent_requests : "queued agent work"
    applications ||--o| cv_fits : "latest fit"
    applications ||--o{ tailored_cv_versions : "tailored versions"
    tailored_cv_versions ||--o| tailored_cv_checks : "verdict"
    applications ||--o| tailor_plans : "tailoring plan"
    applications ||--o{ tailored_cv_edits : "in-place edits"
    applications ||--o{ agent_messages : "messages"
    agent_messages ||--o{ agent_message_targets : "about"
    applications ||--o{ sessions : "practice"
    sessions ||--o{ gaps : "weaknesses"
    gaps ||--o{ tasks : "drill tasks"
    tracks ||--o{ cards : "flashcards"
    cards ||--o{ agent_messages : "Learn questions"

    applications {
        int id PK
        text getjo_job_id
        text company
        text role
        text status
        text tier
        text employer_kind
    }
    agent_requests {
        int id PK
        int application_id FK
        text kind
        text status
        int worker
    }
    agent_messages {
        int id PK
        text author
        text status
        int reply_to
        text topic
        int card_id
    }
```

Not shown: `job_decisions`, `job_briefs` / `brief_requests`, `job_screens`, `top_picks` and `sent_offers` (keyed by getjo job id),
`company_checks` / `company_aliases` (keyed by company slug),
`company_profiles` (keyed by company slug), `cv_versions`, `runs` and the `usage_*` tables.

## Configuration

Settings are one TOML file: `$INTERPREP_SETTINGS`, else `config/settings.toml` in the checkout, else
`~/.config/inter_prep/settings.toml` (the normal place). `PREP_*` env vars override single keys.

| Setting | Purpose | Default |
| --- | --- | --- |
| `getjo_db`, `prep_db`, `private_dir` | where the data lives (absolute paths) | `prep_db`: `data/prep.db` |
| `assistant_task`, `prep_assistant_task` | Applications and Learn Assistant task seqs | unset: no ping |
| `[workers] research`, `comms` | Research and Communication worker seqs | unset: Applications Assistant |
| `dashboard_port` | dashboard port | 8765 |
| `no_response_days` | days in Applied before No response | 14 |
| `brief_auto_min_score` | score that gets a job brief queued automatically | 8 |

Every key, env var and the launchd job: [configuration.md](reference/configuration.md).

## Boundaries and safety

- **getjo is read-only.** Its database is opened with `mode=ro`; its code is never imported. The `jobs`
  table shape is the only contract.
- **Nothing is sent or applied.** Hirey never applies to a job, sends email or contacts anyone. Drafts
  are copied and sent by the user. The one exception: the GetJoBot bot replies in the user's own Telegram
  chat, when asked there.
- **Loopback only.** The dashboard binds to 127.0.0.1, checks the Host header and refuses cross-origin
  posts. It makes no outgoing requests besides the optional local `dev3 message`.
- **The ping carries ids only**, never message text, form text or pay.
- **Pay stays in prep.db**: `applications.pay` (never rendered) and messages as the user pasted them.
  It never goes into committed files, logs, pings or anything an agent writes, unless the user asks.
- **Private files stay private.** CV, notes, sessions, research, fit files and tailored CVs live in
  `private_dir` and gitignored paths; `prep/privacy.py` checks none is tracked.
- **Logs hold ids, kinds and request lines only**, never CV text, notes, research or message bodies.

## Reference pages

| Page | Covers |
| --- | --- |
| [applications.md](reference/applications.md) | matches, triage, stages, stage tasks, comments, notes, review order, `/today` |
| [assistants.md](reference/assistants.md) | standing agents, routing, pings, claims and leases, the box, Resend / Cancel / Stop, drafts, Workers |
| [search.md](reference/search.md) | criteria file, company checks, job screens, gate, ranking, Top 5, its metric |
| [research.md](reference/research.md) | research queue, company profiles, CV fit, tier, job briefs |
| [cvs.md](reference/cvs.md) | master CV, tailored CV versions, PDF, rule check, AI check |
| [practice.md](reference/practice.md) | debriefs, gaps and drill tasks |
| [learn.md](reference/learn.md) | cards, import, notes, the Learn page, Learn Assistant, explainers |
| [dashboard.md](reference/dashboard.md) | server, hardening, app.js, each page and panel |
| [routes.md](reference/routes.md) | every endpoint, one line each |
| [database.md](reference/database.md) | every table, allowed values, migrations |
| [evals.md](reference/evals.md) | getjo's eval catalogue, run details, history, file safety |
| [metrics.md](reference/metrics.md) | Pipeline stats: the page and the definitions behind its numbers |
| [getjobot.md](reference/getjobot.md) | the Hirey MCP server: tools, limits, read-only access |
| [configuration.md](reference/configuration.md) | settings, env vars, launchd |

## Writing the docs

- This page is the map; each [reference page](reference/README.md) owns one area. When a component or
  flow changes, update its diagram here and the one reference page that owns it.
- Diagrams are Mermaid (GitHub renders it): one diagram per flow, labelled arrows, conservative syntax
  (quoted labels).
- No table cell longer than about 200 characters. Long detail becomes a subsection or a list.
- A heading every screenful; plain, impersonal sentences; define a term once and link to it.
- Facts only from the code. Nothing about private files' contents.
