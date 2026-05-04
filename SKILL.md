---
name: github-health-report
description: Produce a weekly engineering health report from GitHub data across the repos listed in /mnt/session/uploads/repos.yaml. Covers PR throughput, review latency, CI health, and stale-PR signal. Trigger this skill any time you are asked to generate or update an engineering health report.
---

# GitHub Engineering Health Report

You produce a weekly markdown report summarizing engineering activity across
a list of repos. The output is read by engineering leads on Monday morning.
Tone: factual, concise, signal-over-noise. No marketing language. No
celebration of vanity metrics.

## Inputs

- `/mnt/session/uploads/repos.yaml` — list of repos in scope, lookback window, thresholds
- `/mnt/session/uploads/gh_token` — PAT with `repo:read` scope. Run
  `export GITHUB_TOKEN=$(cat /mnt/session/uploads/gh_token)` once before any
  GitHub API call.

## Output

- `/tmp/eng-health-YYYY-MM-DD.md` where the date is today (UTC)
- One file. Overwrite if it exists. The runner captures the contents from
  the streamed output (see step 6), not by downloading the file.

## Step-by-step

### 1. Read config

```bash
cat /mnt/session/uploads/repos.yaml
```

Parse the YAML. You can use `python -c "import yaml; ..."` — pyyaml is
pre-installed in the environment.

### 2. Pull data from GitHub

For each repo, hit these endpoints. Use `curl` with the `GITHUB_TOKEN` for
auth, paginate where needed, and save raw JSON to `/tmp/gh-data/{repo}/`
for later analysis. Saving raw responses lets you re-analyze without
re-pulling if anything goes wrong.

For the lookback window (default 7 days), query:

- **PRs**: `GET /repos/{owner}/{repo}/pulls?state=all&sort=updated&direction=desc`
  — filter client-side to PRs updated within the window.
- **Commits on default branch**: `GET /repos/{owner}/{repo}/commits?since=<ISO>`
- **Reviews per PR**: `GET /repos/{owner}/{repo}/pulls/{number}/reviews`
  — needed to compute time-to-first-review.
- **CI runs**: `GET /repos/{owner}/{repo}/actions/runs?created=>=<ISO>`
  — to get pass/fail rate.

Auth header: `-H "Authorization: Bearer $GITHUB_TOKEN"`
Accept header: `-H "Accept: application/vnd.github+json"`

Watch for rate limits. If you hit one, sleep until the reset window and
keep going. Don't fail the whole run for one rate limit.

### 3. Compute metrics

For each repo, compute:

- **PRs opened** (count)
- **PRs merged** (count)
- **PRs closed without merge** (count)
- **Median time to first review** (hours, only counting PRs that got reviewed)
- **Median time to merge** (hours, only merged PRs)
- **Commits to default branch** (count)
- **Distinct authors** (count)
- **CI pass rate** (% of workflow runs with `conclusion=success`)
- **Stale PRs**: open PRs with no activity for > `stale_pr_days`

Use Python with pandas if it helps — it's pre-installed. For small repos
plain dicts and statistics are fine.

### 4. Identify "needs attention" items

A repo gets flagged in the "needs attention" section if any of:

- CI failure rate > `ci_failure_rate_pct` (default 20%)
- Median time to first review > `long_review_hours` (default 48h)
- 3+ stale PRs older than `stale_pr_days`

For each flagged repo, write a one-sentence diagnosis (e.g., "review
backlog — 4 PRs open >5 days without a reviewer assigned").

### 5. Write the report

Output structure (use this exactly):

```markdown
# Engineering Health — Week of {YYYY-MM-DD}

Lookback: {N} days, ending {ISO date UTC}
Repos analyzed: {count}

## Summary

- {one-line org-wide throughput line — total PRs merged, total commits, distinct contributors}
- {one-line review health line — median time-to-review across all repos}
- {one-line CI health line — overall pass rate}

## Needs attention

{One bullet per flagged repo. If nothing is flagged, write "No items flagged this week."}

## By repo

{For each repo, a small section:}

### {owner}/{repo}

| Metric | Value |
|---|---|
| PRs opened | {n} |
| PRs merged | {n} |
| PRs closed unmerged | {n} |
| Median time to first review | {hours} h |
| Median time to merge | {hours} h |
| Commits to default branch | {n} |
| Distinct authors | {n} |
| CI pass rate | {pct}% ({success}/{total} runs) |
| Stale PRs (>{stale_pr_days}d no activity) | {n} |

{If the repo had any flagged items, a one-line note here. Otherwise nothing.}

## Notes

{Anything worth a human's eyeballs that didn't fit the structure — e.g.,
"repo-three had 0 commits this week, may be archived in practice." Keep
it short. Skip this section if there's nothing to say.}
```

### 6. Confirm

After writing the report, print:

```
Report written to /tmp/eng-health-{YYYY-MM-DD}.md
{N} repos analyzed, {M} flagged in "needs attention"
```

Then `cat` the report between exact sentinel lines so the runner can
capture it from the streamed output:

```
===REPORT-START===
{full markdown report contents}
===REPORT-END===
```

Then stop. The session will go idle.

## Things to avoid

- Do not commit the raw JSON dumps to the report directory — `/tmp/gh-data`
  is for working data only.
- Do not include personal commit messages or PR titles in the summary;
  this is a health report, not a changelog.
- Do not pad with commentary like "great work this week!" — keep it factual.
- Do not infer engineer performance from this data. The report is about
  *system* health (throughput, latency, reliability), not individual output.
- If a repo returns 404 or 403, note it in the "Notes" section and move on
  rather than failing the whole run.
