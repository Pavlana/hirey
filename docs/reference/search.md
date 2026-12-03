# Search: the gate and Top 5 this week

[Overview](../how-it-works.md) · [Reference index](README.md)

New offers shows a short, ranked list instead of every getjo match: jobs that passed the user's criteria,
with the research done, best fit first. Plain code answers what is plain; the Research worker answers what
needs judgement, through the existing brief queue. Code: `prep/criteria.py` (the file),
`prep/search.py` (gate, ranking, picks, company import), `prep/prepare.py` (queues the agent work).

## Contents

- [The flow](#the-flow)
- [The criteria file](#the-criteria-file)
- [Company checks](#company-checks)
- [Job screens](#job-screens)
- [The gate](#the-gate)
- [Ranking and the why line](#ranking-and-the-why-line)
- [The week's picks](#the-weeks-picks)
- [Agent work](#agent-work)
- [Preparing without the page](#preparing-without-the-page)
- [The result metric](#the-result-metric)
- [Commands](#commands)
- [Other sources](#other-sources)
- [Recruiters' invitations](#recruiters-invitations)

## The flow

![New offers: Top 5 this week, Held and the folded lists, on example data](../screenshots/new-offers.png)

```mermaid
flowchart TD
    cand["Candidates<br/>open, untracked, undecided getjo jobs, score 5+"] --> plain{"Plain gates<br/>company, sector, interviews, location, title level"}
    plain -->|"a gate says no"| out["Filtered out<br/>collapsed, with the failed gates"]
    plain -->|"no screen yet"| queue["brief_requests<br/>brief + screen + company check"]
    queue -->|"Research worker: brief save, company check"| screened["job_screens, company_checks"]
    screened --> gate{"All gates"}
    gate -->|"a gate says no"| out
    gate -->|"interview style unknown"| held["Held: checking interviews<br/>one click per company"]
    gate -->|"passed"| rank["Ranked in the criteria's order<br/>one why line each"]
    held -->|"No LeetCode"| rank
    held -->|"LeetCode: drop"| out
    rank -->|"scored 6+"| top["Top 5 this week<br/>top_picks"]
    rank -->|"scored 5, only for empty slots"| top
    rank -->|"scored 6+, no slot"| more["More<br/>collapsed"]
```

## The criteria file

- Private Markdown: `criteria_file`, default `private_dir/notes/criteria.md`
  ([configuration.md](configuration.md)). `criteria.example.md` in the repo shows the shape with
  made-up values. Without the file, New offers is the plain list with a note that Top 5 is off.
- Plain code reads (`criteria.parse`):
  - the numbered items under the `## Gates` heading, `N. **Name**: text`. Known names: Company,
    Sector, Interviews, Role family, Level, Location, Pay. A gate left out of the file is off. **Team**
    is never a gate, whatever the file says (`criteria.NOT_GATES`, since 27 Nov 2026): a small team can
    still be interesting; a team of one or an unclear team is a red flag and a question in the job's
    panel ([dashboard.md](dashboard.md#red-flags-and-questions)).
  - Level's `Out: a, b, c.` list: title words that fail the level gate.
  - Location's `<City> on-site or hybrid` and `remote within the <Region>`.
  - the numbered items under `## Ranking`, best first, matched to signals by their words (evals,
    verdict, fit score, permanent, product company, fresh posting "under N weeks", agents).
- The agent reads the whole file for its judgement calls.
- **Pay**: the pay gate's text is never kept by the code. Only the agent compares the ad with the
  floor in the file, and only `pass` / `fail` / `unknown` is stored. Unknown pay passes.

## Company checks

`company_checks` holds what the gate needs per company (`db.company_slug`), plus
`company_aliases` for other names a company is listed under in getjo.

| Field | Values | Meaning |
| --- | --- | --- |
| `verdict` | strong, possible, drop, unknown | drop fails the company gate |
| `sector_ok` | yes, no, unknown | the sector gate |
| `interviews` | yes, no, unknown | yes: no puzzle-style rounds; no: puzzle rounds or a timed screen |
| `kind` | product, consultancy, unknown | a ranking signal |
| `note` | one line, at most 300 characters | the interview style, shown on hover in Held; never pay |
| `source` | import, agent, user | who set it last |

- **Import** (`companies import FILE`): a researched list as JSON or a JS file holding a `companies`
  list (company, sector, verdict, leetcode_risk, interview_style), or a Markdown table
  `company | yes / no / mixed / unknown | evidence` from an interview check.
  - Interviews: high LeetCode risk is no, low is yes. Medium or unknown is no only when the style names a
    puzzle screen (LeetCode, Karat, HackerRank, CodeSignal, Codility, unless negated) and nothing
    practical (take-home, pairing, mixed); otherwise unknown, so the company is held and checked.
  - A verdict of strong or possible sets `sector_ok` yes. A sector naming consultancy or agency is a
    consultancy.
  - Names in brackets become aliases ("Group (Brand, incl. Label)"); places and "in ..." parts do not.
  - A company the agent or the user has checked keeps that check.
- **Agent** (`company check --job ID`): once per company, when there is no check or an imported one
  with the interview style or verdict unknown. `agent_checked_at` records it.
- **User**: Held's one click (`POST /offers/interviews`) or `company set NAME --interviews V`.

## Job screens

`job_screens` holds the Research worker's answers for one job, from the ad and the criteria file:
`role_family`, `level`, `team`, `location`, `builds_agents`, `evals` (yes / no / unknown), `pay`
(pass / fail / unknown) and `contract` (permanent / contract / unknown).

- Written with the brief: a `+++` TOML block before the brief's key facts line in `brief save`, or
  alone with `screen save`. Any other field or value is refused.
- A missing field is unknown.
- `team`: `yes` two or more engineers named, `no` a team of one, `unknown` unclear. It is kept for the
  panel's red flags and questions, never for the gate; a screen written before (where `no` meant under
  the old minimum) no longer filters a job.

## The gate

`search.gates` gives each criterion yes / no / unknown; two answers combine as no, then yes, else
unknown.

| Gate | Plain code | Agent |
| --- | --- | --- |
| company | verdict drop: no; strong or possible: yes; no check: yes for a getjo job (the watch list) | company check |
| sector, interviews | company check | company check |
| level | an Out word in the title: no; "Senior": yes | `level` |
| location | a named city: yes; remote with a named region: yes; bare remote or empty: unknown; else no | `location` |
| role family | – | `role_family` |
| pay | – | `pay`: fail is no |

A job's state (`search.evaluate`):

1. **failed**: any gate says no. Listed under Filtered out with the gates it failed.
2. **screening**: no screen yet. Counted on one line.
3. **held**: the interview style is unknown. Listed per company under Held, with No LeetCode and
   LeetCode: drop. A drop also filters every later job at that company.
4. **passed**: ranked.

Nothing here changes an application or decides for the user: a filtered job is only hidden, and All
offers lists every match.

## Ranking and the why line

- Each passed job gets one number per ranking signal; jobs sort by them in the criteria's order
  (`search.signals`). Yes beats unknown beats no; strong beats possible; product beats unknown beats
  consultancy; permanent beats unknown beats contract; fit is getjo's score; fresh is posted (else first
  seen) under the file's days.
- The why line names the reasons: "8/10 fit · strong company · builds agents · evals in role · posted
  3 days ago", plus "consultancy" or "contract" when they apply (`search.why_line`).

## The week's picks

`top_picks` keeps the jobs shown in a week's Top 5 (`week` is its Monday, `search.week_start`).

- Each view fills the week up to `top_per_week` (default 5) from the ranked passed jobs scored 6 or
  more (`getjo.LIST_MIN`; `search.plan_week` decides, `search.pick_week` writes; [score cut-offs](applications.md#score-cut-offs)).
- Only when fewer than `top_per_week` of those pass do passed jobs scored 5 (`getjo.READ_FLOOR`) fill
  the empty slots, ranked the same way, after every 6+ job (`search.is_fallback`). Such a pick shows "filled
  in" under its score (`prep.cli top`: "[5 · filled in]"). When 6+ jobs fill every slot, no 5 shows.
- A 5 gives its slot back as soon as a 6+ job passes and has no slot (the last-ranked 5 first), so no 5
  shows while a passed 6+ job is left out.
- Jobs scored 5 never show under More, Held, Screening or Filtered out. A recruiter's invitation is never
  a fill-in: its score is the CV fit.
- The Top 5 shows only open offers. A pick the user acts on (Interested, applied, a later stage, skipped)
  leaves it at once: it lives in the Pipeline view (or Skipped) from then on, and the next passed job
  takes its slot. Its `top_picks` row stays, so [the result metric](#the-result-metric) still counts it.
- A pick not acted on that stops passing or closes is dropped and the next job takes its place.
- Anything not acted on is a candidate again next week and is ranked afresh.
- GetJoBot reads the same Top 5 without writing it (`search.top_ids`; [getjobot.md](getjobot.md#new-offers)).
- Company, title, score and the why line are copied, so the metric survives getjo dropping the job.

## Agent work

With a criteria file, every candidate plain code does not fail gets one brief request
(`db.queue_screens`), routed and claimed like any brief ([research.md](research.md#job-briefs)):

- `brief next` prints the brief format, the screen format, a company check when the company needs one,
  and company research (`research save --job ID`, a profile with no tier) when no fresh profile exists.
- A job with a brief but no screen is queued once more for the screen only (`screen_asked`), so an old
  brief gets its screen without a loop.
- A job plain code fails gets no agent work, not even the score-8 automatic brief.
- Jobs scored 5 get their brief request only while the 6+ jobs passed, held or screening cannot fill
  `top_per_week` slots (`search.reserve_ids`), so the Research worker screens them only when they
  may fill in.

### Preparing without the page

`python -m prep.cli prepare` queues this work without opening the dashboard, so it can follow getjo's poll.
Nothing schedules it yet.

```mermaid
flowchart LR
    page["New offers page load"] -->|"new offers, the open panel's job"| q["prepare.queue_work"]
    cmd["prep.cli prepare"] -->|"new offers, same filters"| q
    q -->|"one request per job"| req["brief_requests"]
    q -->|"one ping: a count, no ids"| rw["Research worker<br/>/research briefs"]
    rw -->|"brief next"| req
    rw -->|"brief, screen, company research, CV fit"| saved["prep.db, private_dir"]
```

- Both callers use one function (`prepare.queue_work`); the command's queue equals the one a load of New
  offers makes. A second run queues nothing and pings nobody.
- It writes brief requests only: no stage, decision or week's pick changes.
- It prints counts, and whether the ping was delivered. A failed ping leaves the work queued (exit 0); an
  unreadable getjo database queues nothing (exit 1).
- A job briefed and screened before job fits existed gets its CV fit when its panel opens, not here.

## The result metric

Pipeline stats' "Top 5: how many were applied to" ([metrics.md](metrics.md#definitions)): every job
ever picked counts once; the share applied to, and how many are Interested, were skipped (by reason) or
were not acted on (`search.pick_stats`).

## Commands

| Command | What it does |
| --- | --- |
| `python -m prep.cli prepare` | queues the work new offers need and pings the Research worker |
| `python -m prep.cli top` | the week's Top 5 with why lines, then held, screening, more and filtered counts (fills the picks) |
| `python -m prep.cli companies import FILE [--dry-run]` / `companies list` | import a researched company list; list every check |
| `python -m prep.cli company check --job ID` | the Research worker's company check (TOML on stdin) |
| `python -m prep.cli company set NAME --interviews yes\|no\|unknown` | the user's call on a company |
| `python -m prep.cli screen save --job ID` / `screen show --job ID` | a job's screen (TOML on stdin) |
| `python -m prep.cli invite save --to MSG …` / `invite list` | read a recruiter's invitation; list every invitation with its gate state |

## Other sources

`search.evaluate` takes a plain job dict (id, company, title, location, score, posted_at, first_seen and
`origin`). A source other than getjo builds the same dict with its own `origin`; without a company
check its company gate is unknown until the company is checked.

## Recruiters' invitations

A recruiter's message sent from the Applications Assistant box with **Recruiter message** on
([assistants.md](assistants.md#invitations)) is evaluated like a getjo job.

![An application from a recruiter's invitation: the LinkedIn invitation card, on example data](../screenshots/linkedin-invitation.png)

```mermaid
flowchart TD
    paste["Applications Assistant box<br/>Recruiter message on"] --> read{"Comms worker: invite save"}
    read -->|"company and role named"| app["Application at Interested<br/>source LinkedIn (recruiter)"]
    read -->|"company or role missing"| wait["invitations row, missing set<br/>the draft asks for it"]
    wait -->|"the recruiter's answer pasted, --invite N"| read
    app -->|"stage_tasks"| work["Company research and CV fit<br/>Research worker"]
    app -->|"screen on stdin"| screen["job_screens, id linkedin:N"]
    work -->|"company check --job linkedin:N"| gate{"The gate"}
    screen --> gate
    gate -->|"passed"| top["Top 5, marked LinkedIn"]
    gate --> card["LinkedIn invitation card<br/>in the application panel"]
```

- **Storage**: `invitations` ([database.md](database.md#research-and-cv)). The job id is `linkedin:<id>`
  (`db.INVITE_PREFIX`); the screen and the Top 5 pick use it. The recruiter's text stays only in the
  request message, which moves to the application with its reply.
- **Named** (`db.save_invitation` with company and role): the application is recorded at Interested with
  source `LinkedIn (recruiter)`, which queues company research and the CV fit. The screen comes on
  stdin and is validated before anything is recorded. Nothing ever skips or moves the application: a
  failed gate is shown, and the user decides.
- **Not named**: `missing` lists what the reply asks for (`db.MISSING_ITEMS`: company, role,
  description, sector, size, team kind, interview format; never pay). The recruiter's answer, pasted
  later, updates the same row with `--invite N`.
- **Job dict** (`search.invite_job`): origin `linkedin`; the score is the CV fit (1-5) doubled onto
  getjo's 0-10 scale (`search.fit_on_ten`), so both sources compare at a glance; it is shown only out
  of 10 ("8/10 CV fit"; the 1-5 stays in the fit file and the CV fit card). With no company check the company gate is unknown and the interview
  style holds it until the Research worker's company check (printed in its research packet).
- **Top 5**: named invitations whose application is still Interested join the candidates
  (`search.invite_jobs`, added in `search.board`). Their row is marked LinkedIn and opens the
  application. Moving the application on counts as applied, Skip as skipped (`db.invite_decisions`);
  either takes it out of the Top 5. Interested is not a decision here, because the code recorded it.
- **Pipeline**: until then the invitation is a new offer, not Interested, so the Pipeline view leaves
  its application out (`db.new_invite_app_ids`); its panel still opens from the Top 5 row. Marking it
  applied or moving its stage (a recruiter call, for example) puts it in the Pipeline.
- **Card** (`web._invite_card`), only what needs attention:
  - one line with the state and the why line (`search.gate_line`): "Passes all gates · 8/10 CV fit ·
    strong company · builds agents · posted today", or "Fails: level, team size", or "Held: interview
    style unknown";
  - the gates that say no or unknown (`search.attention`), for example "pay: unknown";
  - the week's rank while it is a Top 5 pick (not after the application moves on);
  - "Named in the recruiter's answer of …" when a second paste named the job: it then goes through the
    gate, company research and the CV fit like any invitation;
  - not the draft: it is the reply in the Applications Assistant box, with Copy.
- Tailoring starts with the panel's Tailor CV (the plan) or Just write it, as for any application.
