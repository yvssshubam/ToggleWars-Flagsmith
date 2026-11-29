# Release Autopilot for Flagsmith

[![tests](https://github.com/yvssshubam/ToggleWars-Flagsmith/actions/workflows/tests.yml/badge.svg)](https://github.com/yvssshubam/ToggleWars-Flagsmith/actions/workflows/tests.yml)

**An open-source release agent for AI-written code, built on Flagsmith.**
It reads every pull request, sizes a release plan to the change's risk, hides the change behind a Flagsmith flag, rolls it out to staff, then 5%, then 25% of users, switches it off by a rule you approved if the new code is worse, explains why it broke, proves whether the change actually helps, asks before releasing to everyone, and finally deletes the flag.

> **AI writes and explains. Rules decide. Nothing changes in production that a human didn't approve.**

Entry for **Track 02 (AI Agents and Feature Flags)** of *Toggle Wars*, the WeMakeDevs × Flagsmith hackathon.

**Demo video:** _link added at submission_

---

## Contents

1. [The problem](#1-the-problem)
2. [Who it's for: the customer journey](#2-who-its-for-the-customer-journey)
3. [Design focus](#3-design-focus)
4. [How it works](#4-how-it-works)
5. [It ran for real: the evidence](#5-it-ran-for-real-the-evidence)
6. [How Flagsmith is used](#6-how-flagsmith-is-used)
7. [Architecture](#7-architecture)
8. [Setup](#8-setup-windows-powershell)
9. [Running the demo](#9-running-the-demo)
10. [Tests and CI](#10-tests-and-ci)
11. [Security](#11-security)
12. [Honest limits](#12-honest-limits)
13. [About the demo PRs](#13-about-the-demo-prs)

---

## 1. The problem

AI coding agents now open pull requests faster than teams can safely release them. Writing the code stopped being the bottleneck; **releasing it** is.

- In LaunchDarkly's 2026 AI Control Gap Report, **94%** of respondents said AI has increased their code velocity, but **91%** said it has made them more cautious about pushing to production. ([SD Times](https://sdtimes.com/release-automation/launchdarkly-introduces-automating-release-safeguards-for-ai-written-code/))
- New Relic's 2026 State of AI Coding report found that **94%** of leaders rate AI-generated code as higher quality than human code *at review time*, yet **82%** had at least one production failure tied to AI-generated code in the past six months. ([New Relic](https://newrelic.com/press-release/20260610))

That second finding is the heart of it: **AI code looks right in review and breaks in production.** The demo for this project reproduced it (section 5): an agent wrote a clean, compiling, reasonable-looking change that crashed for about 4 in 10 carts the moment real traffic hit it.

Feature flags are the known answer: ship the code dark, show it to a few users, watch, widen, and switch off if it misbehaves. But doing that by hand for every AI-written PR is a pile of toil that nobody keeps up with:

| Pain point | What it costs a team today |
|---|---|
| **Wrapping every change in a flag** | Someone has to create the flag, write the `if flag:` branch, and keep the old code path working. Easy to skip "just this once". |
| **Deciding how careful to be** | A copy change and a change to what customers pay get the same process, because nobody has time to size each release. |
| **Stepping through percentages** | Create a segment, 5%, wait, check dashboards, 25%, wait, check again. Manual, slow, easy to forget mid-way. |
| **Noticing it broke, fast** | Someone must be watching error rates on the *new* path specifically, not the blended average. |
| **Knowing why it broke** | Stack traces, diffs and graphs live in different tools; the on-call person pieces it together under pressure. |
| **Knowing if it actually helped** | Most rollouts only prove "it didn't crash", never "it improved conversion". |
| **Cleaning up** | The flag and the dead code path stay forever. Flag debt piles up. |
| **Trusting an agent with production** | An agent that changes production flags on its own is, in the organizers' words, "the thing nobody will deploy". |

## 2. Who it's for: the customer journey

**Who:** a small product team (say 4–8 engineers) that uses AI coding agents for routine changes and ships to real customers. One engineer, the reviewer, is on the hook for whatever gets merged.

Each step of releasing an agent-written PR: the problem a team hits today (red) and how Release Autopilot handles it (green).

```mermaid
flowchart LR
    H1["Problem today"] ~~~ H2["Release step"] ~~~ H3["How Release Autopilot solves it"]
    P1["AI code looks right in review, so the reviewer guesses how risky it is"] --- S1["1. An AI agent opens a PR"] --> F1["AI triages the risk tier with cited diff lines; the tier picks a fixed policy, and an unjustified tier defaults to high"]
    P2["Someone must create a flag and wrap the code by hand, so it gets skipped"] --- S2["2. Prepare the release"] --> F2["After the reviewer approves the plan, the bot commits the flag wrapper and creates the flag, off"]
    P3["Merging ships the change to 100% of users at once"] --- S3["3. Merge"] --> F3["Everyone stays on the old code; the bot checks the merged code matches the approved wrapper first"]
    P4["Manual percentage changes and dashboard watching"] --- S4["4. Roll out"] --> F4["One Flagsmith segment widened in place: staff, then 5%, then 25%, each stage gated on new vs old health"]
    P5["Errors are noticed late in blended graphs and reverted by hand"] --- S5["5. Something breaks"] --> F5["The rule the reviewer approved switches the flag off at once and posts the numbers"]
    P6["On-call pieces together traces, diffs and graphs under pressure"] --- S6["6. Find the cause"] --> F6["AI diagnosis cites the failing line; a fix PR changes only the new code, and only if it compiles"]
    P7["Nobody checks whether the change actually helped"] --- S7["7. Release to everyone"] --> F7["Conversion compared new vs old with a significance test in the approval request; the reviewer decides"]
    P8["The flag and the dead code stay forever"] --- S8["8. Clean up"] --> F8["Cleanup PR removes them; merging it deletes the flag and segment and posts a release report"]
    classDef head fill:#24292f,stroke:#24292f,color:#ffffff,font-weight:bold
    classDef step fill:#f6f8fa,stroke:#57606a,color:#111,font-weight:bold
    classDef pain fill:#fde8e8,stroke:#c62828,color:#111
    classDef fix fill:#e6f4ea,stroke:#2e7d32,color:#111
    class H1,H2,H3 head
    class S1,S2,S3,S4,S5,S6,S7,S8 step
    class P1,P2,P3,P4,P5,P6,P7,P8 pain
    class F1,F2,F3,F4,F5,F6,F7,F8 fix
```

The same steps in more detail:

| Step | Today | With Release Autopilot |
|---|---|---|
| PR arrives | Reviewer reads it and hopes | Bot posts a **release plan**: what changed, **risk tier with cited file:line reasons**, the flag, the rollout stages, the switch-off rule. Nothing changes yet. |
| Approve | Merge = release to everyone | `/approve` (approval **#1**): the bot commits a flag wrapper to the PR and creates the flag **off** |
| Merge | Everyone gets the new code at once | Everyone still gets the **old** code; rollout starts at staff only |
| Roll out | Manual % changes, dashboard watching | Bot widens one Flagsmith segment in place: staff → +5% → +25%, each stage gated on errors and p95 latency, new path vs old |
| It breaks | Someone notices eventually | The **rule you approved** turns the flag off at once; numbers posted, then an **AI diagnosis** with the failing line; then a **fix PR** that touches only the new code |
| Is it better? | Unknown | The 100% approval request includes **new vs old conversion with a significance test** |
| Go to 100% | Another manual step | `/approve` (approval **#2**), a **Slack** button, or one click on the local dashboard |
| Clean up | Rarely happens | Bot opens a **cleanup PR** removing the flag and the old path; merging it (approval **#3**) deletes the flag and segment from Flagsmith |
| Audit | Scattered | A **release report** on the PR: timeline, who approved what and how, numbers per stage |

## 3. Design focus

This is deliberately **not** "an AI that releases code". It's a release process where the AI does the reading and writing, and fixed rules take every safety action.

1. **Human approval is the product, not a checkbox.** Three approval points: the plan (which includes the switch-off rule), the release to everyone, and the cleanup merge. The bot only ever acts inside a plan a human approved, and announces every action on the PR. Automatic switch-off exists, but **as a rule the human approved**, not a decision the bot makes.
2. **AI writes and explains; rules decide.** The AI triages risk, picks the function to flag, names the flag, writes the explanations and diagnoses failures. It never advances a stage or turns a flag on or off. The risk tier only selects one of three **fixed policy templates**.
3. **Numbers come from code, words from the AI.** Every measured number in a comment (error rates, latencies, sample sizes, conversion) is computed by code. AI text is checked: every citation must be a real line in the PR's diff (otherwise it's dropped), the report's AI summary is rejected if it contains numbers, a diagnosis claim that quotes percentages is dropped, and a triage with no valid reasons defaults to **high** risk.
4. **Prove it helps, not just that it doesn't break.** Before asking for 100%, the bot compares checkout conversion between the new and old paths with a two-proportion z-test. It informs the human; it never approves or blocks.
5. **Fail safe everywhere.** Missing flag, SDK not ready, any lookup error → the old, known-good code path. A merged PR that doesn't match the approved wrapper → no rollout. An AI fix that doesn't compile → no fix PR.

## 4. How it works

### The lifecycle, with the three human approvals

```mermaid
flowchart TD
    A["AI agent or human opens a PR"] --> B["Bot triages it: risk tier with cited lines, function to flag, success metric"]
    B --> C["Bot posts the release plan on the PR. Nothing is created yet"]
    C -->|"HUMAN 1: /approve or Slack"| D["Bot commits the flag wrapper to the PR and creates the flag, off"]
    D --> E["Human merges. Bot checks the merged code matches the approved wrapper, then deploys"]
    E --> F["Stage 0: internal staff only"]
    F -->|"gates pass"| G["Stage 1: staff + 5 percent"]
    G -->|"gates pass"| H["Stage 2: staff + 25 percent"]
    H --> I["Approval request with the conversion comparison"]
    I -->|"HUMAN 2: /approve, Slack or dashboard"| J["Stage 3: everyone"]
    J -->|"stays healthy"| K["Bot opens a cleanup PR removing the flag and old code"]
    K -->|"HUMAN 3: merge the cleanup PR"| L["Bot deletes the flag and segment. Release report posted"]
    F -->|"gate fails"| X["Approved rule switches the flag off for everyone"]
    G -->|"gate fails"| X
    H -->|"gate fails"| X
    J -->|"gate fails"| X
    X --> Y["Numbers posted at once, then the AI diagnosis"]
    Y --> Z["Bot opens a fix PR that changes only the new code. It needs the same approvals"]
```

### What the bot commits after `/approve`

The transformer (Python `ast`, no AI) keeps both versions and adds a dispatcher with the function's **exact signature**, so the old code keeps working for everyone not in the rollout:

```python
def _calculate_total__old(items):   # the code on main, copied exactly
    ...

def _calculate_total__new(items):   # the PR's code, copied exactly
    ...

def calculate_total(items):         # same name, same signature, same decorators
    if flag_on("ap_cyber_monday_discount"):
        return _calculate_total__new(items)
    return _calculate_total__old(items)
```

It checks its own output: it parses, both versions are byte-for-byte copies, and nothing else in the file changed. At cleanup it does the reverse (`unwrap`), and the tests prove `unwrap(wrap(x)) == x`.

### One PR, end to end

```mermaid
sequenceDiagram
    autonumber
    actor Agent as AI coding agent
    actor Human as Reviewer
    participant GH as GitHub
    participant Bot as Release Autopilot
    participant FS as Flagsmith
    participant Shop as Your app

    Agent->>GH: opens a PR changing calculate_total
    GH->>Bot: webhook, HMAC-signed
    Bot->>Bot: triage with the LLM, then validate every cited line with code
    Bot->>GH: release plan comment, nothing changed yet
    Human->>GH: /approve
    Bot->>GH: commit the flag wrapper to the PR branch
    Bot->>FS: create the flag, off for everyone
    Human->>GH: merge
    Bot->>Bot: merged code matches the approved wrapper? then deploy
    Bot->>FS: create one segment, staff OR 0 percent, and enable it via a segment override
    loop every stage: staff, then 5, then 25 percent
        Shop->>FS: per-user flag evaluation, local, no API call per request
        Shop->>Bot: per-request metrics tagged new or old path
        Bot->>Bot: gates on new vs old errors and p95, rules only
        Bot->>FS: widen the same segment in place
        Bot->>GH: announce the stage
    end
    Bot->>GH: Release to everyone? plus the conversion test
    Human->>GH: /approve
    Bot->>FS: flag on for everyone, remove the override
    Bot->>GH: open the cleanup PR
    Human->>GH: merge the cleanup PR
    Bot->>FS: delete the flag and the segment
    Bot->>GH: release report
```

### Risk tiers: fixed policy templates

The AI only picks the tier, with cited reasons. Code owns every number. The reviewer can change the tier (`/set risk high`) or tighten a threshold (`/set max_error_rate 1`) before approving, but **can never loosen one past the safety bounds** (error rate ≤ 5%, p95 ≤ 2.0× old, at least 20 new-path requests per stage, staff stage always first).

| | **Low** (copy, styling, logging) | **Medium** (default) | **High** (money, auth, data writes) |
|---|---|---|---|
| Stages | staff → +5% → +25% → approval → 100% | same | same |
| Soak per stage (demo values) | 30 s | 60 s | 120 s |
| Min new-path requests per stage | 20 | 30 | 50 |
| Switch off if new-path errors are above | old + 3 pp, or 5% | old + 2 pp, or 5% | old + 1 pp, or 2% |
| Switch off if new-path p95 is above | 2.0× old | 1.5× old | 1.3× old |
| Conversion result | shown | shown in the approval request | shown, and a significant drop adds a warning |

Latency gates ignore differences under 50 ms, so normal jitter at a few-millisecond p95 can't cause a false switch-off. Anything that changes what a customer pays is always triaged **high**.

### Release states

```mermaid
stateDiagram-v2
    [*] --> proposed: PR opened, plan posted
    proposed --> pending_merge: /approve, wrapper committed, flag created off
    proposed --> rejected: /reject
    pending_merge --> stage_0: merged and wrapper verified
    pending_merge --> abandoned: PR closed without merge
    pending_merge --> error: merged code does not match the approved wrapper
    stage_0 --> stage_1: gates pass
    stage_1 --> stage_2: gates pass
    stage_2 --> awaiting_approval: gates pass, conversion attached
    awaiting_approval --> full: /approve
    full --> released: healthy at 100 percent
    released --> cleanup_pr_open: cleanup PR opened
    cleanup_pr_open --> completed: cleanup merged, flag deleted
    stage_0 --> rolled_back: gate fails
    stage_1 --> rolled_back: gate fails
    stage_2 --> rolled_back: gate fails
    full --> rolled_back: gate fails
    rolled_back --> [*]: diagnosis, fix PR if it can be built safely
    completed --> [*]
```

## 5. It ran for real: the evidence

Everything below ran against a **real Flagsmith Production environment** and **real GitHub PRs** in this repository. The PR threads keep every plan, stage announcement, switch-off, diagnosis and release report.

| PR | What it shows | Result |
|---|---|---|
| [#16](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/16) → [#17](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/17) | **Agent-written, good change** (Cyber Monday: 5.00 off orders ≥ 20.00) | Triaged **high** (changes what customers pay), 3 reasons citing exactly the 3 added lines. Staff → 5% → 25% at **0.0% errors**. Approval request: conversion **+7.5 pp (95% CI +3.4 to +11.6), p < 0.001**. Released, cleanup PR #17 merged, flag deleted. |
| [#19](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/19) | **Agent-written, buggy change** (per-category discounts) | Switched off **at the staff-only stage** after 58 new-path requests: **41.4% errors vs 0.0%** on the old path. No regular customer got the new code. AI diagnosis (confidence high): `beans` is missing from `categories`, `KeyError` at line 54. |
| [#19](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/19) | **Rules check the AI's fix** | The AI's suggested patch replaced one line too many and wouldn't compile, so the bot **refused to open a fix PR** and said why. |
| [#18](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/18) | **Merge raced the wrapper commit** | The PR was merged seconds before the bot's wrapper commit landed, so `main` got the change with no flag. The bot compared the merged code with the approved wrapper and **refused to start the rollout or deploy**. |
| [#13](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/13) → [#14](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/14) → [#15](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/15) | **Automatic fix PR** | Switched off at the staff stage (17.9% errors, a division by zero) → diagnosis → the bot **opened fix PR #14 on its own**, changing only the new code path → approved, merged, re-rolled out from staff at 0.0% errors → released → cleanup #15. |
| [#11](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/11) | **Honest statistics, dashboard approval** | Conversion +1.6 pp, p = 0.58: reported as **"no significant difference"**, not as a win. Released with the dashboard's Approve button. |
| [#5](https://github.com/yvssshubam/ToggleWars-Flagsmith/pull/5) | **Safety bounds** | `/set max_error_rate 9` was refused: it would loosen the rule past the 5% bound. |

## 6. How Flagsmith is used

Flagsmith is the engine of every release, not decoration. Every Flagsmith call lives in one module, [`autopilot/flagsmith_client.py`](autopilot/flagsmith_client.py).

```mermaid
flowchart TD
    A["After /approve: flag created, OFF for everyone"] --> B["Stage 0: create ONE segment, rule = is_internal true OR 0 percent split. Segment override turns the flag ON for it"]
    B -->|"PUT the same segment"| C["Stage 1: split widened to 5 percent"]
    C -->|"PUT the same segment"| D["Stage 2: split widened to 25 percent"]
    D -->|"human approves"| E["Stage 3: environment default ON, segment override removed"]
    E -->|"cleanup PR merged"| F["Segment and flag deleted"]
    B -.->|"gate fails"| X["Switch-off: default OFF, segment override removed"]
    C -.->|"gate fails"| X
    D -.->|"gate fails"| X
    E -.->|"gate fails"| X
```

| What | Flagsmith API | Why it matters |
|---|---|---|
| Create the flag, **off** | `POST /api/v1/projects/{id}/features/` | Created only after `/approve`. Nothing exists in Flagsmith before a human says yes. |
| Staff **OR** % split in **one** segment | `POST /api/v1/projects/{id}/segments/` with an `ANY` rule: `is_internal == "true"` OR `PERCENTAGE_SPLIT` | Staff always see the new code first; one segment covers every stage. |
| **Widen in place** 0 → 5 → 25 | `PUT /api/v1/projects/{id}/segments/{segment_id}/` | Flagsmith's % buckets are sticky, so nobody who had the new code loses it when the split widens. Measured: 0 users lost the flag when widening. |
| Turn it on for the segment / for everyone / off | `PATCH /api/__future__/environments/{env}/features/{id}/` (`environment_default`, `segment_overrides`) | The account has Feature Versioning v2, so this update endpoint creates proper versions instead of editing in place. |
| Switch off | same `PATCH` (`enabled: false`) + `DELETE …/segment-overrides/{segment_id}/` | A 404 on the delete means "already removed", not a failed switch-off. |
| Avoid name clashes | `GET /api/v1/projects/{id}/features/` | A new flag name is checked against existing flags. |
| Cleanup | `DELETE` the segment and the feature | Done only after the cleanup PR is merged and deployed, and only if `main` no longer calls `flag_on(flag)`. |
| Per-user evaluation in the app | Flagsmith **Python SDK in local evaluation** mode, traits `is_internal` | Flag checks cost **no API request per user**: the SDK re-downloads the environment document on a timer (`FLAGSMITH_REFRESH_SECONDS`). Keeps a free-plan account well inside its request quota. |

**Auth:** the bot uses an **Organisation API key** (`Authorization: Api-Key …`) for the Admin API. The app uses only a **server-side environment key** and never sees the Organisation key.

**About Flagsmith Experimentation:** I checked whether experiment results can be read through the API (for the conversion comparison). There is no results API that I could find (Experimentation is an Enterprise beta whose docs describe reading results in the dashboard), so the bot computes the comparison itself from the app's own events and labels it **"computed by Release Autopilot, not by Flagsmith Experimentation"** everywhere it appears.

## 7. Architecture

```mermaid
flowchart LR
    GH["GitHub: PRs, comments, merges"] -->|"webhook through ngrok, HMAC verified"| WH

    subgraph BOT["Release Autopilot bot, FastAPI, one process"]
        WH["webhooks + pr_handler"] --> LLM["llm: triage, plan prose, diagnosis. Every citation checked"]
        WH --> TR["transformer: ast wrap and unwrap"]
        WH --> GHC["github_client"]
        EN["engine: state machine every few seconds"] --> HE["health: new vs old gates"]
        EN --> FSC["flagsmith_client: every Flagsmith call"]
        EN --> EX["experiment: conversion z-test"]
        EN --> ST[("SQLite: releases + event log")]
        WH --> ST
        CL["cleanup + fix_pr + report"] --> GHC
        DB["dashboard: localhost only"] --> ST
        MI["/metrics ingest"] --> ST
    end

    FSC --> FS[("Flagsmith")]
    subgraph APP["Demo shop, FastAPI"]
        SDK["autopilot_sdk: flag_on, user context, metrics reporter"]
        CO["checkout.py: calculate_total"]
    end
    SDK -->|"local evaluation, environment document"| FS
    SDK -->|"per-request metrics: flag, path, ok, latency, error type and line"| MI
    SIM["Traffic simulator: rotating users, some staff, orders depend on price"] --> APP
```

| Path | What it is |
|---|---|
| [`autopilot/`](autopilot) | The bot. `pr_handler.py` (PR flow and commands), `llm.py` (Groq calls + validation), `transformer.py` (wrap/unwrap), `engine.py` (stages + switch-off rule), `health.py`, `policy.py` (risk tiers + safety bounds), `experiment.py` (conversion test), `cleanup.py`, `fix_pr.py`, `report.py`, `plan_comment.py`, `pr_notifier.py`, `dashboard.py` + `dashboard.html`, `slack.py` (optional Slack approvals), `store.py` (SQLite), `server.py`, `flagsmith_client.py`, `github_client.py`. |
| [`autopilot_sdk/`](autopilot_sdk) | The small library an app imports: `flag_on(name)` (fails safe to the old path), FastAPI middleware for `X-User-Id` / `X-Internal`, `track(event)`, and the metrics reporter. Reusable in any FastAPI app. |
| [`demo_shop/`](demo_shop) | A tiny FastAPI shop. `/checkout` prices a cart; `/order` places it. `checkout.py` is the file the demo PRs change. |
| [`simulator/`](simulator) | Simulated shoppers: rotating user IDs, ~10% staff, and a buy probability that falls as the price rises, so a better price really converts better. |
| [`scripts/`](scripts) | Read-only setup checks against the real accounts. |
| [`tests/`](tests) | 303 offline tests. |

**LLM:** Groq, model `openai/gpt-oss-120b`, with strict JSON-schema outputs. Three calls: triage, plan prose, diagnosis. The free tier is enough for the whole demo.

## 8. Setup (Windows, PowerShell)

### You need

- **Python 3.10+** (developed on Windows with 3.14; tests also pass on 3.11 and 3.13)
- A **Flagsmith** account with a project and a Production environment
- A **GitHub** repository (a fork of this one works) and a GitHub account allowed to approve
- A **Groq** API key (free): [console.groq.com](https://console.groq.com)
- **ngrok** (free), so GitHub can reach the bot on your machine

### 1. Install

```powershell
git clone https://github.com/yvssshubam/ToggleWars-Flagsmith
cd ToggleWars-Flagsmith
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest -q
```

Use `python -m uvicorn` and `python -m …` everywhere; on machines where Windows application control blocks venv launchers (`uvicorn.exe`), the `python -m` form still works.

### 2. Flagsmith

1. **Organisation API key** (bot only): Organisation → API Access → Create API Key.
2. **Server-side key** for Production (shop only): Production environment → Settings → SDK Keys → create a server-side key (starts with `ser.`).
3. Note your **project id** and the Production **client-side environment key**.

### 3. GitHub

1. **Fine-grained personal access token**, for this repository only, with **Contents**, **Issues** and **Pull requests** set to *Read and write*.
2. **Webhook** (repository → Settings → Webhooks → Add webhook):
   - Payload URL: `https://<your-ngrok-domain>/webhooks/github`
   - Content type: **`application/json`**
   - Secret: a long random string (generate one with `python -c "import secrets; print(secrets.token_hex(32))"`)
   - Events: **Pull requests** and **Issue comments**

### 4. Configure (secrets go only in `.env` files, which are gitignored)

```powershell
Copy-Item .env.example .env
Copy-Item demo_shop\.env.example demo_shop\.env
```

| File | Setting | Value |
|---|---|---|
| `.env` | `FS_TOKEN` | Organisation API key |
| `.env` | `FS_PROJECT_ID`, `FS_ENV_KEY` | project id, Production client-side key |
| `.env` | `GITHUB_TOKEN`, `GITHUB_REPO` | the token, `owner/repo` |
| `.env` | `GITHUB_WEBHOOK_SECRET` | the same secret as the webhook |
| `.env` | `ALLOWED_APPROVERS` | GitHub usernames allowed to approve, comma-separated |
| `.env` | `GROQ_API_KEY` | Groq key |
| `demo_shop/.env` | `FLAGSMITH_SERVER_KEY` | Production server-side key |
| `demo_shop/.env` | `FLAGSMITH_REFRESH_SECONDS` | how often the shop re-reads flags (60 in the demo) |

The shop reads **only** `demo_shop/.env`, so the Organisation key never enters the shop's process.

### 5. Check the setup (all read-only, none print a secret)

```powershell
python -m scripts.check_env          # where each Flagsmith setting comes from
python -m scripts.smoke_flagsmith    # Admin API works
python -m scripts.check_server_key   # the shop's key belongs to Production
python -m scripts.check_github       # GitHub settings in .env and repo access
python -m scripts.check_groq         # the three AI calls (uses 3 Groq requests)
```

## 9. Running the demo

Four PowerShell windows, each in the repo with the venv active (`.\.venv\Scripts\Activate.ps1`):

```powershell
python -m autopilot run                                    # 1: the bot (webhooks, engine, dashboard on :8000)
ngrok http 8000                                            # 2: tunnel for GitHub webhooks
python -m uvicorn demo_shop.app:app --port 8001 --reload   # 3: the shop
python -m simulator --rps 20                               # 4: shoppers
```

Then open a PR that changes `calculate_total` in `demo_shop/checkout.py`, and follow the bot on the PR and on the dashboard at **http://localhost:8000/dashboard**.

**Wait for the bot's wrapper commit before merging.** After `/approve`, the bot pushes a commit named *"Release Autopilot: put … behind flag …"* to the PR. Refresh the PR and merge only after it appears. If you merge earlier, the bot refuses to start the rollout (that's PR #18).

### PR commands

| Command | When | What it does |
|---|---|---|
| `/approve` | plan proposed | wrap the code, commit it to the PR, create the flag (off) |
| `/approve` | "Release to everyone?" | turn the flag on for everyone |
| `/reject` | plan proposed | drop the plan |
| `/set risk low\|medium\|high` | plan proposed | switch to another risk template |
| `/set <name> <value>` | plan proposed | tighten one threshold (`max_error_rate`, `max_error_increase`, `max_p95_ratio`, `min_p95_increase_ms`, `min_requests`, `soak`); safety bounds can't be loosened |
| `/rollback` | during the rollout | switch the flag off now |
| `/pause` | during the rollout | stop advancing stages |

Only users in `ALLOWED_APPROVERS` can run commands; others get a "not authorised" reply.

### Command line

```powershell
python -m autopilot status             # every release and its event log
python -m autopilot report 16          # preview a PR's release report (--post to post it)
python -m autopilot approve <flag>     # same as the second /approve
python -m autopilot rollback <flag>    # same as /rollback
python -m autopilot teardown <flag>    # delete a flag and its segment (asks you to type the name)
```

### The dashboard

`http://localhost:8000/dashboard` shows every release with its lifecycle, live gates (the same `judge` function the engine acts on), new-vs-old error-rate and p95 charts with stage markers and the switch-off limit, the conversion panel, the diagnosis, and the event log. It has **Approve: release to everyone** and **Switch off now** buttons, echoed on the PR as "the dashboard".

### Slack approvals (optional)

With Slack configured, every approval request also goes to a Slack channel with buttons: **Approve plan / Reject** for a proposed plan, and **Release to everyone / Switch off** when all stages are healthy (with the conversion result). A press runs exactly the same code as the PR comment: the same approver list, the same state checks (so the first approval wins), and it's written on the PR as well ("@user pressed **Approve** in Slack"), so the PR stays the record. The release report labels those approvals "Slack button".

```mermaid
sequenceDiagram
    autonumber
    participant Bot as Release Autopilot
    participant Slack
    actor Human as Approver
    participant GH as GitHub PR
    Bot->>Slack: approval request with buttons
    Human->>Slack: presses Approve
    Slack->>Bot: signed request through the tunnel
    Bot->>Bot: check signature and age, map the Slack user to an allowed GitHub user
    Bot->>GH: "@user pressed Approve in Slack"
    Bot->>Bot: run the same code as a /approve comment
    Bot->>GH: the usual result comment
    Bot->>Slack: private reply to the presser, buttons removed
```

Setup: create a Slack app with the bot scope `chat:write` and interactivity turned on, with the Request URL `https://<your-ngrok-domain>/slack/actions`; install it and invite it to the channel. Then set in `.env`:

| Setting | Value |
|---|---|
| `SLACK_BOT_TOKEN` | Bot User OAuth Token (`xoxb-…`) |
| `SLACK_SIGNING_SECRET` | the app's Signing Secret |
| `SLACK_CHANNEL_ID` | the channel's ID (starts with `C`) |
| `SLACK_APPROVERS` | Slack member ID → GitHub username, e.g. `U01ABCDEF:octocat` (the GitHub user must also be in `ALLOWED_APPROVERS`) |

Slack stays off unless all four are set; the bot prints which mode it's in at startup.

## 10. Tests and CI

```powershell
python -m pytest -q      # 303 tests, offline: no Flagsmith, GitHub or Groq calls
```

The tests cover the transformer (every refusal, signatures, decorators, async, CRLF), the LLM validation (recorded responses, including garbage and invalid citations), the full PR flow against fakes, the rollout engine and gates, cleanup, fix PRs, the dashboard, the conversion test (checked against `statsmodels` to 6 decimals) and the release report.

**GitHub Actions** ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)) runs the suite on every PR and every push to `main`, with no secrets and a read-only token. The bot itself never runs PR code, so PR code is only ever executed there.

One honest note: the suite tests Release Autopilot, not the shop's pricing rules, so it would **not** have caught the `beans` bug in PR #19. The staged rollout did. That's the point: some bugs only show up with real traffic, and the job is to make sure only a few staff see them when they do.

## 11. Security

- **The bot never runs PR code.** Its process holds the Flagsmith and GitHub keys, and PRs may come from AI agents, so it only parses and compiles. Tests run in GitHub Actions without secrets.
- **Webhooks are HMAC-verified** with `GITHUB_WEBHOOK_SECRET`. Comments from users outside `ALLOWED_APPROVERS` change nothing.
- **Slack requests are verified** with Slack's signing secret and rejected if older than five minutes (no replays). Only Slack users mapped in `SLACK_APPROVERS` to an allowed GitHub user can approve.
- **Separate keys:** the Organisation API key stays in the bot; the app gets only a server-side environment key.
- **The dashboard is local-only:** requests that came through the tunnel (`X-Forwarded-For` / `Forwarded`) or with a non-localhost `Host` get 404, and every button press needs a per-run token embedded in the page.
- **Error reports carry no user data:** the SDK sends the error type, a truncated message and the failing `file:line` in app code; never request bodies.
- **Secrets live only in `.env` files**, which are gitignored.

## 12. Honest limits

- **Python only, top-level functions only.** The transformer refuses methods, nested functions, signature changes and new functions, and says so on the PR ("please wrap it manually").
- **Simulated traffic.** The shoppers come from `simulator/`; the conversion behaviour (people buy more at lower prices) is a model, not real customers.
- **"Deploy" is `git pull`** on a local clone that the shop runs from with `--reload`. A real setup would call your deploy pipeline instead.
- **The bot runs on one machine** with SQLite state (it resumes after a restart) and needs a tunnel for webhooks.
- **Flagsmith's `__future__` update endpoint is experimental** and may change; every call is isolated in `flagsmith_client.py` so a change is a one-line fix.
- **Conversion is computed by the bot**, not by Flagsmith Experimentation (see section 6).
- **The AI can be wrong.** That's why its citations are checked, its numbers are never used, its fixes must compile and touch only the new code, and it never takes a safety action. PR #19 shows a correct diagnosis with a fix the rules refused.

## 13. About the demo PRs

The two headline PRs were written by **Google Antigravity CLI**, Google's coding agent, from the task text quoted in each PR's description. The agent worked in its own clone (without any `.env` file), made the change, committed it and pushed its branch; the PR was then opened from the maintainer's account. Google Jules, which opens PRs itself, was read-only ahead of its 31 December 2026 wind-down, so it couldn't start new tasks. Release Autopilot handles a PR the same way whoever opens it.

- **PR #16 (good change):** the agent's code went through unchanged.
- **PR #19 (buggy change):** the agent's task listed categories for three of the shop's four products (no `beans`) and said no fallbacks were needed. The agent's code followed it literally, so carts containing beans crash. The gap in the task was set up on purpose; the agent wrote the bug itself, and no line was edited by hand. It's exactly the kind of plausible, compiling, review-passing change this project exists to catch. (PR #19 is the same commit as PR #18, re-opened after the merge race described in section 5.)
- The earlier PRs (#5–#15) were written by hand while building the project; the division-by-zero in #6 and #13 was planted on purpose to test the switch-off, diagnosis and fix-PR paths.

---

**Built for Toggle Wars (WeMakeDevs × Flagsmith), November 2026.** Feedback and issues welcome.