# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A prototype of Anthropic's **Managed Agents** API. It schedules a long-running, containerized agent that pulls GitHub data across a list of repos and writes a weekly markdown engineering-health report to `out/`. There is no web service, no daemon, no UI — just three Python scripts that drive the Anthropic SDK's `client.beta.agents` / `beta.environments` / `beta.sessions` surface.

## Common commands

```bash
pip install -r requirements.txt

# One-time bootstrap. Each prints an ID; paste both into .env.
python agent_definition.py        # -> ENG_HEALTH_AGENT_ID
python environment_definition.py  # -> ENG_HEALTH_ENV_ID

# Run the weekly job (what cron / Actions would invoke).
python run_session.py
```

`.env` must contain `ANTHROPIC_API_KEY`, `GITHUB_TOKEN`, `ENG_HEALTH_AGENT_ID`, `ENG_HEALTH_ENV_ID`. See `.env.example`.

There is no test suite, no linter config, and no build step in this repo.

## Architecture

Three concepts from the Managed Agents API, each owned by one file:

- **Agent** (`agent_definition.py`) — the *role*: model, system prompt, allowed tool types. Created once. **Definitions are immutable once referenced by a session**, so editing the system prompt and re-running produces a new agent ID — update `.env` after re-running.
- **Environment** (`environment_definition.py`) — the *container template*: pre-installed `packages` block (pandas/pyyaml/requests), networking policy, base image. Also created once. Reusable across token rotations because the PAT does not live here.
- **Session** (`run_session.py`) — one *run*. For each input (`repos.yaml`, `SKILL.md`, the GitHub PAT) it calls `client.beta.files.upload(file=...)` to get a `file_id`, then passes the file_ids as `resources=[{"type":"file", "file_id":..., "mount_path":"/work/..."}]` on `sessions.create`. The local files stay flat on disk; `mount_path` is what the container sees. After session create it sends a `user.message` kickoff event and streams `agent.message` / `agent.tool_use` / `agent.tool_result` / `session.status_idle` events, accumulating text into a buffer and extracting the report between `===REPORT-START===` / `===REPORT-END===` sentinel markers.

The actual report logic lives in **`SKILL.md`**, not in Python. The agent's system prompt instructs it to read `/work/skills/github-health-report/SKILL.md` first and treat that file as the source of truth for output format, metrics, thresholds, and stop conditions. To change *what* the report says or *how* metrics are computed, edit `SKILL.md`. To change *which* model / tools the agent has, edit `agent_definition.py` (and re-bootstrap). To change the *container* (packages, network), edit `environment_definition.py` (and re-bootstrap).

`repos.yaml` is data, not config-of-the-runner: it's uploaded into the container and parsed by the agent inside the skill, not by `run_session.py`.

## SDK shape gotchas

This prototype was originally scaffolded against an *imagined* Managed Agents API and several of those guesses were wrong. For the SDK actually pinned in `requirements.txt` (`anthropic>=0.39.0`, currently 0.98.0):

- **No `env={}` on `sessions.create`.** Pass secrets as file resources, not env vars. There is no environment-variable injection primitive in `BetaCloudConfigParams`.
- **No `client.beta.sessions.files.upload` / `download`.** Use `client.beta.files.upload(file=...)` (returns a `file_id`) plus `sessions.create(resources=[...])` or `sessions.resources.add(...)`. Files are session-scoped (`BetaFileScope.type == "session"`).
- **`mount_path` is a relative subpath, not an absolute path.** The server forces every file resource under `/mnt/session/uploads/`. Pass `mount_path="repos.yaml"` and the agent finds it at `/mnt/session/uploads/repos.yaml`. Pass `mount_path="/work/repos.yaml"` and you get `/mnt/session/uploads/work/repos.yaml`. The SDK docstring claims defaults to `/mnt/session/uploads/<file_id>` but does not warn that the prefix is enforced — it is.
- **File-resource write-back to host is undocumented.** The SDK exposes `upload` and `download by file_id` only. Whether the agent's writes to a mounted file resource come back via `files.download` is not specified. The runner therefore captures output by streaming `agent.message` / `agent.tool_result` text and extracting between sentinel markers, *not* by post-run download. If you want write-back without that workaround, switch to a `memory_store` resource with `read_write` access — that's the only resource type with an explicit write-back contract.
- **Vaults are MCP-server-tied.** `static_bearer` credentials require an `mcp_server_url`. They cannot hold a free-form GitHub PAT. The prototype passes the PAT as a file resource at `/work/.gh_token` and the agent does `export GITHUB_TOKEN=$(cat /work/.gh_token)` before any `curl`.
- **`environment.config.packages`, not `setup.commands`.** Shape: `{"type": "packages", "pip": [...], "npm": [...], "apt": [...]}`. No arbitrary shell-command escape hatch at environment-build time — anything beyond pre-installed packages happens at session runtime.

## Things to know before editing

- The agent has no MCP servers wired up in v1 — it talks to GitHub via raw `curl` + `jq` from inside the container. When adding Jira / New Relic later, register their MCP servers in `agent_definition.py`'s `tools=[...]` list and re-bootstrap.
- `networking.type` is `"unrestricted"` for the prototype. Tighten to a host allowlist before any prod use.
- Raw GitHub JSON is staged in `/tmp/gh-data` inside the container by convention (per `SKILL.md`). It is *not* meant to ship in the report; do not move it under `/work/out/`.
