"""
Run a weekly engineering health report session.

This is what you'd run on a cron / GitHub Actions schedule each Monday.

It:
  1. Uploads inputs (repos.yaml, SKILL.md, GitHub PAT) via the Files API
  2. Creates a session with those files attached as resources at known
     mount paths inside the container
  3. Sends the kickoff user event
  4. Streams events to stdout, accumulating text content into a buffer
  5. Extracts the report from sentinel markers in the buffer and writes
     it to ./out/eng-health-{date}.md
"""

from __future__ import annotations

import io
import os
import pathlib
import sys
from datetime import datetime, timezone

from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

AGENT_ID = os.environ["ENG_HEALTH_AGENT_ID"]
ENV_ID = os.environ["ENG_HEALTH_ENV_ID"]
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]

PROJECT_ROOT = pathlib.Path(__file__).parent
OUT_DIR = PROJECT_ROOT / "out"
OUT_DIR.mkdir(exist_ok=True)

REPORT_START = "===REPORT-START==="
REPORT_END = "===REPORT-END==="


def upload_inputs(client: Anthropic) -> list[dict]:
    """Upload inputs to the Files API and return resource attachments
    (file_id + mount_path) ready for sessions.create(resources=...).

    The local files stay flat on disk; mount_path is what the agent sees
    inside the container.
    """
    # The API forces all file mounts under /mnt/session/uploads/. The
    # mount_path we pass is treated as a relative subpath under that root.
    inputs = [
        (PROJECT_ROOT / "repos.yaml", "repos.yaml", "repos.yaml"),
        (PROJECT_ROOT / "SKILL.md", "SKILL.md", "SKILL.md"),
    ]

    resources: list[dict] = []
    for local_path, display_name, mount_path in inputs:
        with open(local_path, "rb") as fp:
            metadata = client.beta.files.upload(file=(display_name, fp))
        full = f"/mnt/session/uploads/{mount_path}"
        print(f"  uploaded {local_path.name} -> {full} (file_id={metadata.id})")
        resources.append({
            "type": "file",
            "file_id": metadata.id,
            "mount_path": mount_path,
        })

    # Token-as-file. Bytes-only upload; named so the multipart filename is
    # something other than "<unnamed>" in case the API logs filenames.
    token_blob = io.BytesIO(GITHUB_TOKEN.encode())
    token_meta = client.beta.files.upload(file=("gh_token", token_blob))
    print(f"  uploaded GitHub PAT -> /mnt/session/uploads/gh_token "
          f"(file_id={token_meta.id})")
    resources.append({
        "type": "file",
        "file_id": token_meta.id,
        "mount_path": "gh_token",
    })

    return resources


def extract_report(buffer: str) -> str | None:
    """Pull the markdown report from between sentinel markers.

    The agent's transcript can contain the markers more than once: SKILL.md
    quotes them in its instructions, so any tool_result that echoes SKILL.md
    contents (read tool, cat) carries a 'fake' START/END pair before the
    real one. We anchor on the LAST END and walk back to the LAST START
    before it, which always corresponds to the agent's actual emission.
    """
    end_idx = buffer.rfind(REPORT_END)
    if end_idx == -1:
        return None
    start_idx = buffer.rfind(REPORT_START, 0, end_idx)
    if start_idx == -1:
        return None
    chunk = buffer[start_idx + len(REPORT_START):end_idx].strip()
    return chunk or None


def main() -> int:
    client = Anthropic()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    print("Uploading inputs...")
    resources = upload_inputs(client)

    print(f"\nCreating session for week of {today}...")
    session = client.beta.sessions.create(
        agent=AGENT_ID,
        environment_id=ENV_ID,
        title=f"Eng health report — {today}",
        resources=resources,
    )
    print(f"  session_id: {session.id}")

    kickoff = (
        f"Run the github-health-report skill for the week ending {today}. "
        f"The skill is at /mnt/session/uploads/SKILL.md and the repo list "
        f"is at /mnt/session/uploads/repos.yaml. The GitHub PAT is at "
        f"/mnt/session/uploads/gh_token — `export GITHUB_TOKEN=$(cat "
        f"/mnt/session/uploads/gh_token)` before any GitHub API calls. "
        f"Write the report to /tmp/eng-health-{today}.md, then emit its "
        f"full contents between the sentinel lines {REPORT_START} and "
        f"{REPORT_END} so the runner can capture it."
    )

    print(f"\nKickoff: {kickoff}\n")
    print("=" * 60)

    # Buffer everything text-shaped: agent.message and agent.tool_result
    # blocks. Sentinel extraction at the end.
    transcript: list[str] = []

    with client.beta.sessions.events.stream(session.id) as stream:
        client.beta.sessions.events.send(
            session.id,
            events=[{
                "type": "user.message",
                "content": [{"type": "text", "text": kickoff}],
            }],
        )

        for event in stream:
            if event.type == "agent.message":
                for block in event.content:
                    text = getattr(block, "text", None)
                    if text:
                        print(text, end="", flush=True)
                        transcript.append(text)
            elif event.type == "agent.tool_use":
                print(f"\n[tool: {event.name}]", flush=True)
            elif event.type == "agent.tool_result":
                for block in (event.content or []):
                    text = getattr(block, "text", None)
                    if text:
                        snippet = text[:200].replace("\n", " ")
                        print(f"\n[result: {snippet}...]", flush=True)
                        transcript.append(text)
            elif event.type == "session.status_idle":
                print("\n\n" + "=" * 60)
                stop_reason = getattr(event, "stop_reason", None)
                print(f"Session idle (stop_reason={stop_reason}).")
                break
            elif event.type == "session.error":
                print(f"\n\n[error: {event}]", file=sys.stderr)
                return 1

    full = "".join(transcript)
    report = extract_report(full)
    local_report = OUT_DIR / f"eng-health-{today}.md"

    if report is None:
        transcript_path = OUT_DIR / f"eng-health-{today}.transcript.md"
        transcript_path.write_text(full)
        print(
            f"\nWARNING: no {REPORT_START}/{REPORT_END} block found.",
            file=sys.stderr,
        )
        print(f"Full transcript written to {transcript_path}", file=sys.stderr)
        return 2

    local_report.write_text(report + "\n")
    print(f"\nReport written to {local_report} ({len(report)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
