# Project Workflow

## Guiding Principles

1. **The Plan is the Source of Truth:** All work must be tracked in `plan.md`
2. **The Tech Stack is Deliberate:** Changes to the tech stack must be documented in `tech-stack.md` *before* implementation
3. **Test-Driven Development:** Write unit tests before implementing functionality
4. **High Code Coverage:** Aim for >80% code coverage for all modules
5. **User Experience First:** Every decision should prioritize user experience
6. **Non-Interactive & CI-Aware:** Prefer non-interactive commands. Use `CI=true` for watch-mode tools (tests, linters) to ensure single execution.

## Task Workflow

All tasks follow a strict lifecycle:

### Standard Task Workflow

**DATABASE MANDATE:** For any task involving database schema changes (DDL), you MUST develop the migration locally. You are FORBIDDEN from applying migrations to the remote/production project (`jfsxclrdxmvftxacjuqf`) during the implementation phase. Remote application is reserved for the final deployment process after PR approval.

**TDD TASK GRANULARITY INVARIANT:** All TDD features in `plan.md` must be planned as two separate, sequential top-level tasks:
1. `Task: Write failing unit/integration tests for <feature> (TDD Red phase)` -> Commits `test(<scope>): ...` with failing assertions.
2. `Task: Implement <feature> to pass tests (TDD Green phase)` -> Commits `feat(<scope>): ...` with passing implementation.
Never collapse Red and Green phases into a single composite task item in `plan.md`. Separate tasks ensure zero ambiguity between prompt generator sessions and prevent premature completion halts.

1. **Select Task:** Choose the next available task from `plan.md` in sequential order.

2. **Mark In Progress:** Before beginning work, edit `plan.md` and change the task from `[ ]` to `[~]`.

3. **Write Failing Tests (Red Phase):**
   - Create a new test file or add cases to an existing one.
   - Write unit tests that clearly define the expected behavior and acceptance criteria for the task.
   - **CRITICAL:** Run the tests and confirm that they fail as expected. This is the "Red" phase of TDD. Do not proceed until you have documented the failure.

4. **Implement to Pass Tests (Green Phase):**
   - Write the minimum amount of application code necessary to make the failing tests pass.
   - Run the test suite again and confirm that all tests now pass. This is the "Green" phase.

5. **Refactor (Optional but Recommended):**
   - With the safety of passing tests, refactor the implementation code and the test code to improve clarity, remove duplication, and enhance performance without changing the external behavior.
   - Rerun tests to ensure they still pass after refactoring.

6. **Verify Coverage & Tests:** Run unit and integration tests using the project's test runners:
   ```bash
   npm run test            # Jest unit tests
   npm run test:functions  # Supabase Edge Function Deno tests
   ```
   Target: >80% coverage for domain modules and invariant boundaries.

7. **Document Deviations:** If implementation differs from tech stack:
   - **STOP** implementation
   - Update `tech-stack.md` with new design
   - Add dated note explaining the change
   - Resume implementation

8. **Commit Code Changes:**
   - Stage all code changes related to the task.
   - Propose a clear, concise commit message following Conventional Commits, e.g., `feat(winery): add operational hours resilience helper` or `test(trips): add failing collaboration permission tests`.
   - Perform the commit.

9. **Attach Task Summary with Git Notes:**
   - **Step 9.1: Get Commit Hash:** Obtain the hash of the *just-completed commit* (`git log -1 --format="%H"`).
   - **Step 9.2: Draft Note Content:** Create a detailed summary for the completed task. This should include the task name, a summary of changes, a list of all created/modified files, and the core "why" for the change.
   - **Step 9.3: Attach Note:** Use the `git notes` command to attach the summary to the commit.
     ```bash
     # The note content from the previous step is passed via the -m flag.
     git notes add -m "<note content>" <commit_hash>
     ```

10. **Get and Record Task Commit SHA:**
    - **Step 10.1: Update Plan:** Read `plan.md`, find the line for the completed task, update its status from `[~]` to `[x]`, and append the first 7 characters of the *just-completed commit's* commit hash.
    - **Step 10.2: Write Plan:** Write the updated content back to `plan.md`.

11. **Commit Plan Update:**
    - **Action:** Stage the modified `plan.md` file.
    - **Action:** Commit this change with a descriptive message (e.g., `conductor(plan): Mark task 'Create user model' as complete`).

### Phase Completion Verification and Checkpointing Protocol

**Trigger:** This protocol is executed immediately after a task is completed that also concludes a phase in `plan.md`.

1.  **Announce Protocol Start:** Inform the user that the phase is complete and the verification and checkpointing protocol has begun.

2.  **Ensure Test Coverage for Phase Changes:**
    -   **Step 2.1: Determine Phase Scope:** To identify the files changed in this phase, you must first find the starting point. Read `plan.md` to find the Git commit SHA of the *previous* phase's checkpoint. If no previous checkpoint exists, the scope is all changes since the first commit.
    -   **Step 2.2: List Changed Files:** Execute `git diff --name-only <previous_checkpoint_sha> HEAD` to get a precise list of all files modified during this phase.
    -   **Step 2.3: Verify and Create Tests:** For each file in the list:
        -   **CRITICAL:** First, check its extension. Exclude non-code files (e.g., `.json`, `.md`, `.yaml`).
        -   For each remaining code file, verify a corresponding test file exists.
        -   If a test file is missing, you **must** create one. Before writing the test, **first, analyze other test files in the repository to determine the correct naming convention and testing style.** The new tests **must** validate the functionality described in this phase's tasks (`plan.md`).

3.  **Execute Automated Tests with Proactive Debugging:**
    -   Before execution, you **must** announce the exact shell command you will use to run the tests.
    -   **Example Announcement:** "I will now run the automated test suite to verify the phase. **Command:** `CI=true npm test`"
    -   Execute the announced command.
    -   If tests fail, you **must** inform the user and begin debugging. You may attempt to propose a fix a **maximum of two times**. If the tests still fail after your second proposed fix, you **must stop**, report the persistent failure, and ask the user for guidance.

4.  **Propose a Detailed, Actionable Manual Verification Plan:**
    -   **CRITICAL:** To generate the plan, first analyze `product.md`, `product-guidelines.md`, and `plan.md` to determine the user-facing goals of the completed phase.
    -   You **must** generate a step-by-step plan that walks the user through the verification process, including any necessary commands and specific, expected outcomes.
    -   The plan you present to the user **must** follow this format:

        **For a Frontend Change:**
        ```
        The automated tests have passed. For manual verification, please follow these steps:

        **Manual Verification Steps:**
        1.  **Start the development server with the command:** `npm run dev`
        2.  **Open your browser to:** `http://localhost:3000`
        3.  **Confirm that you see:** The new user profile page, with the user's name and email displayed correctly.
        ```

        **For a Backend Change:**
        ```
        The automated tests have passed. For manual verification, please follow these steps:

        **Manual Verification Steps:**
        1.  **Ensure the server is running.**
        2.  **Execute the following command in your terminal:** `curl -X POST http://localhost:8080/api/v1/users -d '{"name": "test"}'`
        3.  **Confirm that you receive:** A JSON response with a status of `201 Created`.
        ```

5.  **Await Explicit User Feedback:**
    -   After presenting the detailed plan, ask the user for confirmation: "**Does this meet your expectations? Please confirm with yes or provide feedback on what needs to be changed.**"
    -   **PAUSE** and await the user's response. Do not proceed without an explicit yes or confirmation.

6.  **Create Checkpoint Commit:**
    -   Stage all changes. If no changes occurred in this step, proceed with an empty commit.
    -   Perform the commit with a clear and concise message (e.g., `conductor(checkpoint): Checkpoint end of Phase X`).

7.  **Attach Auditable Verification Report using Git Notes:**
    -   **Step 7.1: Draft Note Content:** Create a detailed verification report including the automated test command, the manual verification steps, and the user's confirmation.
    -   **Step 7.2: Attach Note:** Use the `git notes` command and the full commit hash from the previous step to attach the full report to the checkpoint commit.

8.  **Get and Record Phase Checkpoint SHA:**
    -   **Step 8.1: Get Commit Hash:** Obtain the hash of the *just-created checkpoint commit* (`git log -1 --format="%H"`).
    -   **Step 8.2: Update Plan:** Read `plan.md`, find the heading for the completed phase, and append the first 7 characters of the commit hash in the format `[checkpoint: <sha>]`.
    -   **Step 8.3: Write Plan:** Write the updated content back to `plan.md`.

9. **Commit Plan Update:**
    - **Action:** Stage the modified `plan.md` file.
    - **Action:** Commit this change with a descriptive message following the format `conductor(plan): Mark phase '<PHASE NAME>' as complete`.

10.  **Announce Completion:** Inform the user that the phase is complete and the checkpoint has been created, with the detailed verification report attached as a git note.

### Phase & Task Structuring Rules

When authoring or updating `plan.md` for a track, follow these structural rules so both interactive sessions and autonomous tooling (`generate-prompt.py` / `conductor-auto.py`) execute cleanly without duplicate work:

1. **No Standalone "Run Test Suite" Tasks Duplicating Gate 1:**
   - Do **not** create top-level tasks whose sole purpose is "Run the full test suite", "Run integration tests for Phase X", or "Verify all phase tests pass".
   - The mandatory phase-ending checkpoint task (`Task: Conductor - User Manual Verification 'Phase X: <Name>' (Protocol in workflow.md)`) serves as **Gate 1** and automatically executes phase-scoped test suites and coverage audits. Individual TDD Green tasks already run targeted tests and `npm run type-check`.
2. **Right-Sizing `[exempt: docs]` Placement:**
   - **End of Feature Phase:** Place a single `[exempt: docs]` task at the end of a feature phase when the documentation change is small and tightly coupled to that phase (e.g., updating a single section in `GLOSSARY.md`, adding an ADR, or updating a feature README).
   - **Dedicated Final Documentation Phase:** Place `[exempt: docs]` tasks in a dedicated final documentation phase when the deliverables are substantial (e.g., authoring new operational guides, multi-file documentation updates, or end-to-end `--dry-run` validation). Isolating heavy docs work into its own phase keeps feature reviews focused and enables the docs-only fast-path.
3. **Non-TDD `[exempt: <category>]` Taxonomy & `[exempt: docs]` Fast-Path:**
   - Exempt categories and their verification commands are declaratively configured in [`conductor/profile.toml`](./profile.toml) under `[exempt.*]`; undeclared categories fail fast during prompt generation and supervisor verification.
   - Tasks that do not involve testable logic must append an explicit `[exempt: <category>]` tag to the task line in `plan.md`:
     - `[exempt: ui]` / `[exempt: styling]` — verified via `npm run build` (`style(...)` commit).
     - `[exempt: infra]` / `[exempt: scripts]` — verified via `npm run lint` (`chore(...)` commit).
     - `[exempt: types]` — verified via `npm run type-check` (`types(...)` commit).
     - `[exempt: docs]` — verified via `git diff --name-only` asserting non-empty `.md`/`.markdown` changes (`docs(...)` commit).
   - **`[exempt: docs]` Tier 1 / Gate 2 Fast-Path:** Under `conductor-auto`, `[exempt: docs]` tasks automatically skip Tier 1 blueprint generation (`phase-X-task-Y-plan.md`) and execute directly from `plan.md` and `spec.md` (overridable with `--force-plan`). If every active non-checkpoint task in a phase is `[exempt: docs]`, Gate 1 defaults verification to `git diff --name-only` and Gate 2 (`/conductor:review`) is automatically skipped unless `--force-review` is specified.

### Unattended Multi-Task Execution & Prompt Generation

Conductor tracks are automated by the portable zero-dependency `conductor-tools` package (`scripts/conductor-tools/`), configured declaratively via [`conductor/profile.toml`](./profile.toml) and exposed through thin Python-3.6-safe shims in `scripts/agent/`:

1. **Manual Single-Turn Prompt Generation (`npm run conductor:prompt` / `conductor-prompt`):**
   - Backed by `scripts/agent/generate-prompt.py` delegating to `conductor_tools.prompt_cli:main`.
   - Generates zero-amnesia prompts for individual Planning (`--plan`), Execution (`--exec`), Recovery (`--recovery`), Checkpoint (`--checkpoint`), or Review (`--review`) turns to paste or pipe into interactive `agy` sessions.
   - Use `-C` / `--repo-root <dir>` for cross-repo execution, `--copy-plan` / `--copy-exec` for clipboard dispatch, or `--red` / `--green` to force a specific TDD phase. (The deprecated composite TDD prompt flag has been removed; run Red and Green tasks separately.)
2. **Unattended Multi-Task Runner (`npm run conductor:auto` / `conductor-auto`):**
   - Backed by `scripts/agent/conductor-auto.py` delegating to `conductor_tools.auto_cli:main`.
   - Executes all pending tasks in the active phase sequentially via `agy --print` (`Tier 1 Plan -> Tier 2 Exec -> Post-Exec Supervisor Verification -> Gate 1 Unattended Checkpoint -> Gate 2 Unattended Review`), halting cleanly at phase boundaries or on invariant violations.
   - Supports `-C` / `--repo-root <dir>` for `.git`-boundary-guarded workspace selection and `--brain-dir <dir>` (`CONDUCTOR_BRAIN_DIR`) for Gate 2 transcript snapshotting.
   - Uses the heterogeneous Gemini model matrix from `conductor/profile.toml` (`plan=gemini-4-neon-high`, `exec=gemini-helium-high`, `repair=gemini-4-neon-high`, `checkpoint=gemini-helium-medium`, `review=gemini-4-carbon-medium`; package universal fallback `gemini-helium`), streams dual logs to `conductor/tracks/<track>/logs/`, and exits with code `2` (plus an `agy --conversation <id>` resume command) if Gate 2 detects `Critical` or `High` findings.
   - See [scripts/conductor-tools/README.md](../scripts/conductor-tools/README.md) and [docs/agents/conductor-auto.md](../docs/agents/conductor-auto.md) for full architecture, profile schema, CLI flags, exit codes, and model matrix overrides.

### Quality Gates

Before marking any task complete, verify:

- [ ] All tests pass
- [ ] Code coverage meets requirements (>80%)
- [ ] Code follows project's code style guidelines (as defined in `code_styleguides/`)
- [ ] All public functions/methods are documented (e.g., docstrings, JSDoc, GoDoc)
- [ ] Type safety is enforced (e.g., type hints, TypeScript types, Go types)
- [ ] No linting or static analysis errors (using the project's configured tools)
- [ ] Works correctly on mobile (if applicable)
- [ ] Documentation updated if needed
- [ ] No security vulnerabilities introduced

## Development Commands

### Setup
```bash
npm install                      # Install Node dependencies
cp .env.local.example .env.local  # Seed local environment template
npm run db:start                 # Boot local Supabase container stack
npm run db:populate              # Populate local database with wineries
```

### Daily Development
```bash
npm run dev                      # Next.js dev server (Turbopack) at http://localhost:3000
npm run dev:real                 # Dev server connected to local Supabase (http://127.0.0.1:54321)
npm run test                     # Run Jest unit test suite
npm run test:integration         # Run PostgreSQL integration test suite
npm run test:functions           # Run Deno Edge Function tests
npm run lint                     # Run ESLint across codebase
```

### Before Committing
```bash
npm run lint                     # Run ESLint checks
npm run type-check               # Run TypeScript compiler checks
npm run test                     # Run Jest unit tests
npm run db:lint                  # Validate SQL migrations with Supabase linter
```

## Testing Requirements

### Unit Testing
- Every module must have corresponding tests.
- Use appropriate test setup/teardown mechanisms (e.g., fixtures, beforeEach/afterEach).
- Mock external dependencies.
- Test both success and failure cases.

### Integration Testing
- Test complete user flows
- Verify database transactions
- Test authentication and authorization
- Check form submissions

### Mobile Testing
- Test on actual iPhone when possible
- Use Safari developer tools
- Test touch interactions
- Verify responsive layouts
- Check performance on 3G/4G

## Code Review Process

### Self-Review Checklist
Before requesting review:

1. **Functionality**
   - Feature works as specified
   - Edge cases handled
   - Error messages are user-friendly

2. **Code Quality**
   - Follows style guide
   - DRY principle applied
   - Clear variable/function names
   - Appropriate comments

3. **Testing**
   - Unit tests comprehensive
   - Integration tests pass
   - Coverage adequate (>80%)

4. **Security**
   - No hardcoded secrets
   - Input validation present
   - SQL injection prevented
   - XSS protection in place

5. **Performance**
   - Database queries optimized
   - Images optimized
   - Caching implemented where needed

6. **Mobile Experience**
   - Touch targets adequate (44x44px)
   - Text readable without zooming
   - Performance acceptable on mobile
   - Interactions feel native

## Commit Guidelines

### Message Format
```
<type>(<scope>): <description>

[optional body]

[optional footer]
```

### Types
- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation only
- `style`: Formatting, missing semicolons, etc.
- `refactor`: Code change that neither fixes a bug nor adds a feature
- `test`: Adding missing tests
- `chore`: Maintenance tasks

### Examples
```bash
git commit -m "feat(auth): Add remember me functionality"
git commit -m "fix(posts): Correct excerpt generation for short posts"
git commit -m "test(comments): Add tests for emoji reaction limits"
git commit -m "style(mobile): Improve button touch targets"
```

## Definition of Done

A task is complete when:

1. All code implemented to specification
2. Unit tests written and passing
3. Code coverage meets project requirements
4. Documentation complete (if applicable)
5. Code passes all configured linting and static analysis checks
6. Works beautifully on mobile (if applicable)
7. Implementation notes added to `plan.md`
8. Changes committed with proper message
9. Git note with task summary attached to the commit

## Emergency Procedures

### Critical Bug in Production
1. Create hotfix branch from main
2. Write failing test for bug
3. Implement minimal fix
4. Test thoroughly including mobile
5. Deploy immediately
6. Document in plan.md

### Data Loss
1. Stop all write operations
2. Restore from latest backup
3. Verify data integrity
4. Document incident
5. Update backup procedures

### Security Breach
1. Rotate all secrets immediately
2. Review access logs
3. Patch vulnerability
4. Notify affected users (if any)
5. Document and update security procedures

## Deployment Workflow

### Pre-Deployment Checklist
- [ ] All tests passing
- [ ] Coverage >80%
- [ ] No linting errors
- [ ] Mobile testing complete
- [ ] Environment variables configured
- [ ] Database migrations ready
- [ ] Backup created

### Deployment Steps
1. Merge feature branch to main
2. Tag release with version
3. Push to deployment service
4. Run database migrations
5. Verify deployment
6. Test critical paths
7. Monitor for errors

### Post-Deployment
1. Monitor analytics
2. Check error logs
3. Gather user feedback
4. Plan next iteration

## Continuous Improvement

- Review workflow weekly
- Update based on pain points
- Document lessons learned
- Optimize for user happiness
- Keep things simple and maintainable
