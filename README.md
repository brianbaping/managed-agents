# managed-agents

A working prototype of [Anthropic's Managed Agents](https://docs.anthropic.com/en/docs/build-with-claude/agents) (currently in beta, accessed via `client.beta.*`). This repo demonstrates the full primitive set — Agent, Environment, Session, file resources, streamed events — by building one concrete thing: a weekly engineering-health report that pulls data from GitHub and produces a markdown summary.

The report itself is the load-bearing-but-disposable use case. The *real* artifact is the wiring: how the four files in this repo map to the four concepts in the API. If you're trying to figure out whether Managed Agents is the right tool for something at your company, this is a 200-LOC walkthrough.

---

## Table of contents

- [What is "Managed Agents"?](#what-is-managed-agents)
- [When to use Managed Agents (and when not to)](#when-to-use-managed-agents-and-when-not-to)
- [The four primitives](#the-four-primitives)
- [How this repo maps to the primitives](#how-this-repo-maps-to-the-primitives)
- [Setup](#setup)
- [Running the weekly job](#running-the-weekly-job)
- [Architecture deep-dive](#architecture-deep-dive)
- [Skills as the source of truth](#skills-as-the-source-of-truth)
- [SDK gotchas we hit (so you don't have to)](#sdk-gotchas-we-hit-so-you-dont-have-to)
- [Cost model](#cost-model)
- [What's deliberately not here](#whats-deliberately-not-here)
- [Going further](#going-further)

---

## What is "Managed Agents"?

Managed Agents is Anthropic's API for running long-lived, autonomous Claude sessions inside an Anthropic-provisioned container. The product positioning, in one sentence: **schedule + container + reasoning, in a single API.**

Each of those legs already exists somewhere:

- **Schedule** → cron, GitHub Actions, AWS EventBridge.
- **Container** → Docker, ECS, Kubernetes, Cloud Run.
- **Reasoning** → ChatGPT, Claude, the Anthropic API for one-shot prompts.

What's new is the combination. You declare a container spec (base image, packages, networking) and an agent spec (model, system prompt, tools), then create a Session that runs the agent inside the container for as long as it needs — minutes, sometimes longer — without a human watching. The agent has bash, can read files, can curl APIs, can iterate. When it's done, the container is torn down. Next session gets a fresh one.

It is **not**:

- A chatbot wrapper. There's no human at the other end during the run.
- A code interpreter. The container persists for the duration of one session, not across sessions.
- A bring-your-own-Docker product. Anthropic provisions the container; you only describe it.

---

## When to use Managed Agents (and when not to)

The clearest framing I've found: **scripts handle work whose decision tree you can write down upfront. Agents handle work whose decision tree branches based on what they find.**

| Task | Better with… | Why |
|---|---|---|
| Sum a column of revenue | Script / SQL | Mechanical, deterministic, cheap. |
| Reformat 50 markdown files | Script | Same shape every time. |
| Generate a weekly CI dashboard from known metrics | Script | Trivial transformations of structured input. |
| **Triage overnight Sentry errors** — group by likely cause, file Linear tickets for unique ones | **Agent** | Severity and dedup require reading prose. |
| **Investigate a CI flake** — pull logs, correlate with deploys, draft a hypothesis | **Agent** | "Hypothesize" is the keyword. |
| **Draft a PR from a bug report** — read the report, find the code, propose a fix | **Agent** | Code generation, not transformation. |
| **Weekly security audit of dependencies** — decide which CVEs are exploitable in *your* code | **Agent** | Judgment about exploitability is the whole job. |

**Honest disclosure about the prototype in this repo:** the eng-health report is *not* a great Managed Agents use case — it's mechanical work that a `cron` + 100 lines of Python with `requests` would do better, faster, and for $0 in tokens. It earns the agent treatment thinly: the "if a repo 404s, note it and move on" branching is annoying to script robustly. It's a fine prototype because it exercises the primitives without needing real reasoning. It is **not** the canonical pitch — triage tasks are.

If your task is mechanical, deterministic, and high-frequency: write the script. Agents charge tokens for reasoning you didn't need.

---

## The four primitives

These are the concepts you wire together. In the SDK they live under `client.beta.*`.

### 1. Agent (`client.beta.agents`)

The *role*: model, system prompt, declared tool types. Created once. **Definitions are immutable once a Session has referenced them** — editing the system prompt and re-running the bootstrap mints a new agent ID. Treat re-bootstraps as a real cost (you'll have to update wherever the ID is referenced), not as free.

### 2. Environment (`client.beta.environments`)

The *container template*: base image, pre-installed packages (apt / pip / npm / cargo / gem / go), and networking policy (`unrestricted` or a host allowlist). Also created once. The PAT or other secrets do **not** belong here — pass those per-session.

### 3. Session (`client.beta.sessions`)

One *run*. A Session binds an agent + environment, attaches resources (uploaded files, GitHub repos, memory stores), and produces a stream of events. The agent's container is provisioned at session-create time and torn down when the session goes idle.

You drive a session through three sub-APIs:

- `client.beta.sessions.events.send(session_id, events=[...])` — send a `user.message` to kick the agent off (or to interject mid-session).
- `client.beta.sessions.events.stream(session_id)` — receive `agent.message`, `agent.thinking`, `agent.tool_use`, `agent.tool_result`, `session.status_idle`, `session.error` events as the agent works.
- `client.beta.sessions.resources.add(session_id, ...)` — attach more resources after creation.

### 4. Resources

Things mounted into the container's filesystem. Three types:

- **`file`** — a previously uploaded file (via `client.beta.files.upload`), mounted at a path under `/mnt/session/uploads/`. Read-only as far as host downloads go (see [gotchas](#sdk-gotchas-we-hit-so-you-dont-have-to)).
- **`github_repository`** — clones a repo into the container at `/workspace/<repo>`, with a per-repo `authorization_token`. Filesystem access, not an API surface.
- **`memory_store`** — a key-value blob the agent can read and write across sessions. The only resource type with an explicit `read_write` semantic.

Plus a fifth concept, **vaults** (`client.beta.vaults`), which hold MCP-server-tied bearer credentials for OAuth-style auth flows. Vaults are *not* a place for free-form secrets like a GitHub PAT — pass those as file resources.

---

## How this repo maps to the primitives

Four files, one primitive each, plus the skill:

| File | Primitive | One-liner |
|---|---|---|
| `agent_definition.py` | Agent | Bootstrap script. Run once. Mints an agent ID. |
| `environment_definition.py` | Environment | Bootstrap script. Run once. Mints an env ID. |
| `run_session.py` | Session | The actual weekly job. What cron / Actions invokes. |
| `SKILL.md` | (skill) | The report logic, in markdown. The agent reads this inside the container. |

Plus configuration: `repos.yaml` (data the agent uses), `.env` (IDs and the PAT), `requirements.txt` (deps for the runner only — the container has its own).

---

## Setup

### Prerequisites

- Python 3.9+ on your machine (for the runner).
- An Anthropic API key with Managed Agents beta access.
- A GitHub Personal Access Token with `repo:read` scope (and `read:org` if you want private-repo coverage).

### Install

```bash
pip install -r requirements.txt
```

`requirements.txt` is short on purpose — only what the *runner* needs. The container's packages are declared in `environment_definition.py`.

### Configure

```bash
cp .env.example .env
# edit .env and fill in ANTHROPIC_API_KEY, GITHUB_TOKEN
```

The agent and environment IDs go in `.env` after the next step (one-time bootstrap).

### Bootstrap (one-time)

```bash
python3 agent_definition.py        # prints AGENT_ID; paste into .env
python3 environment_definition.py  # prints ENV_ID; paste into .env
```

Both are idempotent in the sense that re-running them just creates new IDs — the old ones don't go anywhere. But editing the system prompt or environment config and re-running *does* mint a new ID, so update `.env` afterward.

### Edit the repo list

`repos.yaml` lists the repos to analyze, the lookback window, and threshold values for the "needs attention" section. Edit it to point at the 5–10 repos you care about.

---

## Running the weekly job

```bash
python3 run_session.py
```

What this does, end to end:

1. Reads `repos.yaml`, `SKILL.md`, and the GitHub PAT from local disk.
2. Calls `client.beta.files.upload(file=...)` for each one, getting a `file_id` back.
3. Calls `client.beta.sessions.create(agent=..., environment_id=..., resources=[...])` with the file_ids attached at known mount paths under `/mnt/session/uploads/`.
4. Sends a `user.message` kickoff event with the path of the skill and where to write the report.
5. Streams events to stdout. You see the agent's `bash` calls, `read`s, and final messages in real time.
6. Captures the agent's final markdown report between `===REPORT-START===` / `===REPORT-END===` sentinel markers and writes it to `out/eng-health-{YYYY-MM-DD}.md`.

A typical run takes 5–15 minutes for 3–10 repos. Watch the streamed output if you want to see the agent's reasoning trace; it's instructive.

In production you'd wire this to cron, GitHub Actions, or any scheduler that can run a Python script. There's no daemon, no web service, no shared state to manage between runs.

---

## Architecture deep-dive

### `agent_definition.py`

```python
agent = client.beta.agents.create(
    name="eng-health-report",
    model={"id": "claude-opus-4-7"},
    system=SYSTEM_PROMPT,
    tools=[{"type": "agent_toolset_20260401"}],
)
```

The `agent_toolset_20260401` is the standard tool bundle — bash, read, write, etc. The system prompt tells the agent to read `SKILL.md` first and treat it as the source of truth for output format. Decoupling *behavior* (skill) from *role* (system prompt) is what lets you change the report without re-bootstrapping the agent.

### `environment_definition.py`

```python
environment = client.beta.environments.create(
    name="eng-health-env",
    config={
        "type": "cloud",
        "packages": {
            "type": "packages",
            "pip": ["pandas", "pyyaml", "requests"],
        },
        "networking": {"type": "unrestricted"},
    },
)
```

`packages` is the only build-time hook. There's no arbitrary `RUN <shell-command>` escape — anything beyond pre-installed packages happens inside the session at runtime. `networking: unrestricted` is fine for a prototype; tighten to a host allowlist before any production use.

### `run_session.py`

The interesting part is how inputs and the secret get into the container. The pattern:

```python
# 1. Upload the file globally (returns a file_id).
metadata = client.beta.files.upload(file=("repos.yaml", open("repos.yaml", "rb")))

# 2. Attach by file_id when creating the session.
session = client.beta.sessions.create(
    agent=AGENT_ID,
    environment_id=ENV_ID,
    resources=[
        {"type": "file", "file_id": metadata.id, "mount_path": "repos.yaml"},
        # ... SKILL.md, gh_token similarly
    ],
)
```

The PAT is treated identically — bytes in `io.BytesIO`, `client.beta.files.upload(...)`, attach as a file resource at `mount_path="gh_token"`. Inside the container the agent runs `export GITHUB_TOKEN=$(cat /mnt/session/uploads/gh_token)` before any GitHub API call.

### `SKILL.md`

This is the actual report logic — what data to pull, what to compute, what the output should look like. Written in markdown. The agent reads it as its first action in the session. To change report behavior, edit this file. No code review, no deploy.

This works because the runtime is an LLM that can read prose instructions. It's a weird and powerful inversion of normal engineering: behavior lives in versioned plaintext, not code.

---

## Skills as the source of truth

The `SKILL.md` pattern is worth dwelling on. The Python in this repo is ~150 lines and does almost nothing — uploads files, opens a session, captures output. It does not know what a "PR" is, what "stale" means, or what the report should look like. All of that is in `SKILL.md`.

Consequences:

- **Skill changes are not code changes.** Updating thresholds, adding a metric, changing the output format — none of that touches Python. The diff is on a `.md` file.
- **You can swap skills per-run.** Different kickoff messages can point at different `SKILL.md` files mounted into the same container. Same agent, different jobs.
- **The audit trail is human-readable.** `git log SKILL.md` tells you exactly how the report definition has evolved. `git log run_session.py` tells you how the wiring has evolved. Different concerns, different files, different review cadences.
- **The agent reads it like a recipe.** Step 1, step 2, step 3. The skill format mirrors how you'd write internal docs for a junior engineer doing this work for the first time.

Limitation: skills only work when the work is reasoning-shaped. You can't write a skill that says "compute exact bit-for-bit hash of this column" and expect deterministic results — that's a script's job.

---

## SDK gotchas we hit (so you don't have to)

The SDK (`anthropic==0.98.0` at time of writing) has some shapes that are easy to guess wrong. These bit us during the build:

### `mount_path` is a relative subpath, not absolute

The server forces every file resource under `/mnt/session/uploads/`. Whatever you pass as `mount_path` is treated as a subpath. `mount_path="/work/repos.yaml"` lands the file at `/mnt/session/uploads/work/repos.yaml`, not at `/work/repos.yaml`. The SDK docstring says it "defaults to `/mnt/session/uploads/<file_id>`" but does not warn that the prefix is *enforced*. Always reference inputs as `/mnt/session/uploads/...` in your kickoff message and skill.

### There's no `env={}` on `sessions.create`

`SessionCreateParams` is fully `agent`, `environment_id`, `metadata`, `resources`, `title`, `vault_ids`, `betas`. There is no environment-variable injection primitive in `BetaCloudConfigParams` either. To get a secret into the container, write it to a file and attach as a file resource.

### `client.beta.sessions.files.upload` / `download` don't exist

The full sub-resource is missing. Files flow through:

- `client.beta.files.upload(file=...)` — uploads, returns a `file_id`.
- `client.beta.sessions.resources.add(session_id, file_id=..., type="file", mount_path=...)` — attach.
- `client.beta.files.download(file_id)` — pull bytes back, by `file_id`.

Files are session-scoped (`BetaFileScope.type == "session"`).

### Whether file-resource writes are persisted back to the host is undocumented

The SDK exposes `upload` and `download by file_id`. Whether the agent's writes inside the container come back via `files.download(file_id)` is not specified anywhere in the source. We capture report output by streaming `agent.message` / `agent.tool_result` text and extracting between sentinel markers — *not* by post-run download. If you want explicit write-back semantics, use a `memory_store` resource with `access="read_write"`; that's the only resource type with a documented contract.

### Vaults are MCP-server-tied, not free-form

`vault_ids` on `sessions.create` accepts only credentials of type `static_bearer` or `mcp_oauth`, both of which require an `mcp_server_url`. They cannot hold a free-form GitHub PAT. Use a file resource for free-form secrets.

### `match`/`case` is Python 3.10+

If your runtime is macOS system Python (3.9), expect `SyntaxError` on `match` statements. We use `if`/`elif` for portability.

### Definitions are immutable; re-bootstrapping mints new IDs

Editing the agent system prompt and re-running `agent_definition.py` produces a brand-new agent ID. The old one is orphaned. Any `.env` file or downstream wiring needs updating. Same for environments. Treat re-bootstraps as deployments — they have a cost.

### Sentinel-extraction needs `rfind`, not greedy regex

If your skill quotes its own sentinel markers (e.g., "print between `===REPORT-START===` and `===REPORT-END===`"), then *any* tool call that reads the skill — `read SKILL.md`, `cat SKILL.md` — will replay those markers in the transcript. A from-the-start regex matches the *quoted* pair, not the agent's actual emission. Anchor on the last `===REPORT-END===` and walk back.

---

## Cost model

A run of this prototype against 3 repos with a 7-day window is roughly:

- **50–200K input tokens**: SKILL.md re-read each turn, GitHub API responses fed back into context, the agent's own thinking trace.
- **5–20K output tokens**: tool call arguments, narration, the final report.
- **On Opus 4.7**: a few dollars per run.
- **On Sonnet 4.6** (swap the model in `agent_definition.py`): roughly 5× cheaper.

Cost levers:

- **Switch the model.** Sonnet 4.6 is plenty for this task. Opus is overkill.
- **Drop `lookback_days`** in `repos.yaml`. Less data per repo = fewer tokens.
- **Stage data, summarize, don't re-feed.** The skill already says "save raw JSON to `/tmp/gh-data`." If you summarize before the model sees it, you save a lot.
- **Prompt caching.** The system prompt + skill are stable across sessions. When Managed Agents exposes cache hit rate, you should see meaningful savings on the ~1.5K stable tokens per run.

The honest framing: **this run costs a few bucks of tokens**. The human time it would take to write the script-version *robustly* (with all the "what if this repo is archived / rate-limited / Actions disabled" branches) is worth more than the tokens, by a wide margin. That trade only works if reasoning is actually involved, which is the litmus from earlier.

---

## What's deliberately not here

The prototype is intentionally minimal. The following are out of scope for v1:

- **Vault integration.** The PAT is passed as a file resource. Move to vaults (or a per-repo `github_repository` resource with `authorization_token`) for production.
- **Permission policies.** The container runs unrestricted. Tighten before prod.
- **MCP servers.** No Jira, no Linear, no Slack, no New Relic. The agent talks to GitHub via raw `curl`. Wire MCP servers into `agent_definition.py`'s `tools=[...]` when you need them.
- **Scheduling.** Running this is `python3 run_session.py`. Wire to cron / GitHub Actions / Cloud Scheduler when you're ready.
- **Multi-skill / outcomes.** Research-preview features. Single skill per session here.
- **Retries / dead-letter.** A failed run dies on the spot. Fine for a prototype, not for prod.
- **Posting the report anywhere.** It lands in `out/`. Wiring it to Slack / Confluence is left as an exercise.

---

## Going further

Two natural next steps that would take this from prototype to useful tool:

### 1. Add a second skill

Create a `triage-stale-prs/SKILL.md` and have the agent pick the right one based on the kickoff message:

> "Run `triage-stale-prs` for the repos in `repos.yaml`."

The same agent (same system prompt, same model) handles both jobs. The skills carry the divergent behavior. This demonstrates skill composition without restructuring anything.

### 2. Wire in an MCP server

Add Linear, Jira, Slack, or whatever's actually in your stack. The agent gains the ability to read tickets, post messages, link PRs to issues. The reach extends beyond `curl`. To do this, register the MCP server in `agent_definition.py`'s `tools=[...]` list and re-bootstrap.

Both are days of work, not weeks.

---

## License

MIT. Take it, modify it, build something useful. If you do, I'd love to hear about it.

---

## References

- [Anthropic Managed Agents docs](https://docs.anthropic.com/en/docs/build-with-claude/agents) — official, source-of-truth.
- [`anthropic` Python SDK](https://github.com/anthropics/anthropic-sdk-python) — read the source for shapes the docs don't cover.
- [Skills](https://docs.anthropic.com/en/docs/build-with-claude/skills) — the prose-as-instructions pattern.
- [MCP](https://modelcontextprotocol.io) — for connecting the agent to external systems.
