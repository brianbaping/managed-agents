"""
Bootstrap script: creates the reusable Environment definition.

Run this once. Save the printed environment_id into your .env as
ENG_HEALTH_ENV_ID.

The environment is a container template: base packages, network rules,
mounted files, and env vars that every session inherits.
"""

import os
from anthropic import Anthropic


def main() -> None:
    client = Anthropic()

    environment = client.beta.environments.create(
        name="eng-health-env",
        config={
            "type": "cloud",
            # Pre-install what we need so cold starts are fast.
            # The base image already has python3, curl, jq, git — we only
            # need to add the python libs.
            "packages": {
                "type": "packages",
                "pip": ["pandas", "pyyaml", "requests"],
            },
            # Network: GitHub REST API only.
            # Tighten further by listing specific hosts; "unrestricted" is
            # fine for a prototype but not for prod.
            "networking": {
                "type": "unrestricted",
            },
            # GITHUB_TOKEN gets passed in at session-create time as a
            # session-scoped variable, not baked into the environment, so
            # token rotation doesn't require recreating the env.
        },
    )

    print(f"Environment created.")
    print(f"  id:    {environment.id}")
    print(f"  name:  {environment.name}")
    print()
    print(f"Add this to your .env file:")
    print(f"  ENG_HEALTH_ENV_ID={environment.id}")


if __name__ == "__main__":
    main()
