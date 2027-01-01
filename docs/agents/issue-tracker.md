# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --json number,title,body,labels,comments`.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Make an issue a sub-issue of a parent**: `gh issue create --parent <parent> ...`, or `gh issue edit <parent> --add-sub-issue <child>` afterwards (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>` (database id, as in **Blocking** below). Without sub-issues, put `Part of #<parent>` at the top of the child body.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh issue create --blocked-by <n>,<n> ...` or `gh issue edit <child> --add-blocked-by <blocker>` (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Count open blockers**: `gh api repos/<owner>/<repo>/issues/<n> --jq .issue_dependencies_summary.blocked_by` (open blockers only; 0 means startable). `gh issue view <n> --json blockedBy` also lists closed blockers, so filter it: `--jq '[.blockedBy.nodes[] | select(.state == "OPEN")] | length'`.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: post the explanation with `gh issue comment <number> --body "..."`, then `gh issue close <number>`. On an already-closed issue, `gh issue close --comment` drops the comment and still exits 0.

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

File issues only into the user's own repo. Never file into `mattpocock/skills` (the repo these skills come from) unless the user owns it. In a fork, `gh` can default to the upstream parent, so before the first `gh issue create` of a session, check the target with `gh repo view --json nameWithOwner` and confirm it with the user if it is not their repo.

## GitHub Projects v2 (Master Board — Project #2)

- **CLI Invocation:** Run `/usr/bin/gh project ...` with `BypassSandbox: true`. The Antigravity GitHub plugin `gh` wrapper earlier on `PATH` has fixed scopes (`repo, read:org, gist, workflow`) without `project`/`read:project`, and the sandbox blocks `~/.config/gh`. Keep standard `gh issue` / `gh pr` commands on the default plugin `gh`.
- **Prioritization Rubric:** Assign `Priority Tier`, `Topology`, and `Workflow` strictly per [docs/issues/issue-prioritization-matrix.md](../issues/issue-prioritization-matrix.md) (single source of truth).
- **Project #2 Static IDs** (`Winery Planner — Master Priority & Agent Execution Board`, owner `jarredb9`, project ID `PVT_kwHOA_0ZPs4BqU2u`):

| Field | Field ID | Options (`name` -> `option-id`) |
| :--- | :--- | :--- |
| **Status** | `PVTSSF_lAHOA_0ZPs4BqU2uzhosemU` | `Todo` (`f75ad846`), `In Progress` (`47fc9ee4`), `Done` (`98236657`) |
| **Priority Tier** | `PVTSSF_lAHOA_0ZPs4BqU2uzhosrl4` | `Tier 1: P0 (Sec/Integrity)` (`69a1bcc2`), `Tier 2: P1 (Core Flows)` (`0b2b4d66`), `Tier 3: UX Enablers` (`a9df7feb`), `Tier 4: Arch & Tech Debt` (`d7f034e2`), `Tier 5: Platform` (`52453ad9`), `Tier 6: Social & Backlog` (`c6ee7ced`), `Tier 7: DevTools` (`2fe30a07`) |
| **Topology** | `PVTSSF_lAHOA_0ZPs4BqU2uzhosr28` | `Topology A: Targeted Fix` (`971c82af`), `Topology B: Plan -> Fresh Exec` (`84f68c7d`), `Topology C: Conductor Track` (`f78623b1`), `Topology D: Autonomous Overnight` (`0f6da30b`) |
| **Workflow** | `PVTSSF_lAHOA_0ZPs4BqU2uzhossQ8` | `Conductor Track` (`1b4215a1`), `Standard /plan` (`a51c0b33`), `grill-with-docs` (`196888cd`), `agent:resolve` (`1c8c9690`), `Targeted TDD Fix` (`2d59c791`) |

- **Add & Prioritize Workflow:**
  ```bash
  # 1. Add issue to Project #2 (idempotent; returns item id `PVTI_...`)
  /usr/bin/gh project item-add 2 --owner jarredb9 \
    --url https://github.com/jarredb9/finger-lakes-app-57/issues/<number> --format json

  # 2. Set Status, Priority Tier, Topology, and Workflow
  /usr/bin/gh project item-edit --project-id PVT_kwHOA_0ZPs4BqU2u --id <PVTI_...> \
    --field-id <FIELD_ID> --single-select-option-id <OPTION_ID>

  # 3. Verify applied fields
  /usr/bin/gh project item-list 2 --owner jarredb9 --limit 200 --format json \
    --jq '.items[] | select(.content.number == <number>) | {number: .content.number, status, priorityTier: ."priority Tier", topology, workflow, milestone: .milestone.title}'
  ```
- **Refresh Cache If Schema Changes:** If an option ID is rejected after editing board columns/options in GitHub UI, re-fetch current IDs via `/usr/bin/gh project field-list 2 --owner jarredb9 --format json`.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number>`, then `gh pr view <number> --comments` (off a TTY, `--comments` prints only the comments, not the body), and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh api --paginate 'repos/{owner}/{repo}/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`.
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Read it as in **Read an issue** above.

## Briefing Issues for Autonomous Resolution (`agent:resolve`)

Autonomous issue resolution via [.github/workflows/agent-resolve.yml](../../.github/workflows/agent-resolve.yml) (driven by the modular `agent_resolve` package in `scripts/agent-resolve/agent_resolve/` with `scripts/agent-resolve/agent-resolve.py` CLI shim) executes a 4-stage TDD pipeline:
1. **Stage 0 (Diagnostic Exploration)**: Bounded read-only repository search (`grep_search`, `find_files`, `read_file_snippet`).
2. **Stage 1 (Architectural Blueprint)**: Structured planning generating `task-plan.md` grounded in Stage 0 diagnostics.
3. **Stage 2 (Red Phase Tests)**: Compiling stubs and failing tests (`validate_jest_red_phase`), with **Tier 3 Blueprint Invalidation** fallback if test authoring hits an unrecoverable architectural impasse.
4. **Stage 3 (Green Phase Implementation)**: Precision fuzzy patching, iterative test feedback, and mandatory full regression gate.

To maximize first-pass success and eliminate hallucinations, maintainers should pre-triage and brief incoming issues using the structured fields in [.github/ISSUE_TEMPLATE/bug_report.yml](../../.github/ISSUE_TEMPLATE/bug_report.yml). These fields directly constrain Stage 0 diagnostic bounding and Stage 1 planning:

### Structured Pre-Triage Fields

1. **Target Files & Suspected Components**:
   - Explicit repository-relative paths to files, hooks, or components to inspect or modify.
   - Constrains Stage 0 diagnostic search and the Stage 1 Planner's search space, preventing the creation of disconnected, duplicate components or parallel state stores.
2. **Suspected Root Cause & Reproduction Seam**:
   - The concrete runtime mechanism responsible for the bug (e.g., iOS WebKit transient user gesture expiration in async callbacks, race conditions, state desync).
   - Guides Stage 0 snippet reads and directs the Stage 2 Red Phase executor to author accurate, empirical failing tests targeting the exact failure seam.
   - **Leaf-Component Styling Exception:** For localized visual or presentation bugs on a single leaf component, translate visual collision/offset symptoms into exact Tailwind class tokens (e.g., `top-14 sm:top-4`). Instruct Stage 2 Red Phase test authoring to assert strictly those delta tokens via `toHaveClass(...)` in Jest rather than repeating unrelated static layout tokens (e.g., centering or flex utilities) or attempting JSDOM layout/bounding box simulation (which evaluates to zero).
3. **Architectural Constraints & Invariants**:
   - Boundaries and non-negotiables for the agent:
     - Component refactoring boundaries (e.g., refactor existing handlers in place rather than creating redundant parallel components).
     - Domain terminology rules from `GLOSSARY.md` (e.g., "Trip Navigation" and "Trip Stop", never deprecated aliases).
     - Global architectural invariants from `AGENTS.md` (e.g., coordinate standardization via `lib/utils/winery.ts`, container/presentational separation, offline/PWA compatibility).

### Maintainer Briefing Workflow with `gh`

```bash
# 1. Inspect the incoming issue
gh issue view <number>

# 2. Update the issue body with structured briefing sections
gh issue edit <number> --body-file /path/to/briefed-issue-body.md

# 3. Queue the issue for autonomous resolution in the next batch (`agent:resolve` is the active trigger label)
gh issue edit <number> --add-label "ready-for-agent,agent:resolve" --remove-label "needs-triage"
```

### Standard `/triage` Prompts for Autonomous Qualification

When running the `/triage` skill to refine submissions and assign labels, use these prompt templates to automatically apply the [Execution Routing Matrix](triage-labels.md#execution-routing-matrix-agentresolve-vs-ready-for-agent):

- **Targeted Single-Issue Triage & Qualification:**
  > `/triage let's look at #<number>. Check the Execution Routing Matrix in docs/agents/triage-labels.md. If it involves pure data/logic or leaf-component declarative styling with deterministic Jest assertions, brief it and add agent:resolve. If it touches composite Radix UI, layout collisions, or mobile gestures, brief it for ready-for-agent only for Antigravity CLI.`

- **Batch Overnight Queue Qualification:**
  > `/triage qualify all open ready-for-agent issues against the overnight checklist in docs/agents/triage-labels.md. Promote pure-logic and leaf-component declarative styling tickets to agent:resolve and flag why composite UI tickets remain ready-for-agent.`

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (see **Make an issue a sub-issue of a parent**). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: see **Blocking** under Conventions.
- **Frontier query**: list the map's open sub-issues with no assignee and no open blocker, in map order; the first wins. `gh api --paginate repos/{owner}/{repo}/issues/<map>/sub_issues --jq '.[] | select(.state == "open" and (.assignees | length) == 0 and .issue_dependencies_summary.blocked_by == 0) | "#\(.number) \(.title)"'`. Without sub-issues, read the children from the map's task list instead, and drop any with an assignee or an open issue in its `Blocked by` line.
- **Claim**: `gh issue edit <n> --add-assignee @me`, the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then add a context pointer (gist + link) under the map's `## Decisions so far` heading.
