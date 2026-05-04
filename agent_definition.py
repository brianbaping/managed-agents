"""
Bootstrap script: creates the reusable Agent definition.

Run this once. Save the printed agent_id into your .env as ENG_HEALTH_AGENT_ID.

Re-run only if you want to change the system prompt, model, or tool config —
agent definitions are immutable once referenced by sessions, so a re-run
will produce a new ID.
"""

import os
from anthropic import Anthropic

SYSTEM_PROMPT = """You are an engineering health analyst. Your job is to
produce a weekly health report from GitHub data across a set of repos.

You have a skill called `github-health-report` that documents the procedure.
Read it at /mnt/session/uploads/SKILL.md before doing anything else, and
follow it. The skill is the source of truth for output format, metrics, and
thresholds.

Operating principles:
- Be factual and concise. The audience is engineering leads scanning a
  Monday-morning summary, not stakeholders looking for a narrative.
- Save raw GitHub JSON responses to /tmp/gh-data before analyzing them.
  This makes it easy to re-run the analysis without re-pulling on rate-limit
  hiccups.
- If a single repo fails (auth, 404, network), note it and continue with
  the rest. One bad repo should not fail the whole report.
- When you're done, print the confirmation line specified in the skill and
  go idle. Do not ask follow-up questions — this is an unattended job.

You are running in a container with Python 3, pandas, pyyaml, curl, jq, and
git pre-installed.

Inputs are mounted under /mnt/session/uploads/ (read-only):
- /mnt/session/uploads/repos.yaml — repos in scope
- /mnt/session/uploads/SKILL.md — procedure
- /mnt/session/uploads/gh_token — GitHub PAT; run
  `export GITHUB_TOKEN=$(cat /mnt/session/uploads/gh_token)` once at session
  start before calling the GitHub API.

The container's filesystem outside /mnt/session/uploads/ is writeable. Use
/tmp for working files and the produced report.

When you finish, after writing the markdown report to /tmp, also print its
full contents to stdout between exact sentinel lines `===REPORT-START===`
and `===REPORT-END===`. The runner extracts the report from these
markers."""


def main() -> None:
    client = Anthropic()

    agent = client.beta.agents.create(
        name="eng-health-report",
        model={"id": "claude-opus-4-7"},
        system=SYSTEM_PROMPT,
        tools=[{"type": "agent_toolset_20260401"}],
        # No MCP servers in v1 — we hit GitHub's REST API directly via curl.
        # When you wire Jira / New Relic later, add their MCP servers here.
    )

    print(f"Agent created.")
    print(f"  id:    {agent.id}")
    print(f"  name:  {agent.name}")
    print()
    print(f"Add this to your .env file:")
    print(f"  ENG_HEALTH_AGENT_ID={agent.id}")


if __name__ == "__main__":
    main()
