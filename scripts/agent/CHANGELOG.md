# Agent Tooling Changelog

All notable changes to the Conductor automation shims in `scripts/agent/` and the portable `scripts/conductor-tools/` package are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
* Extracted the zero-dependency `scripts/conductor-tools/` package (`conductor_tools`, `requires-python >= 3.11`) with declarative `conductor/profile.toml` configuration, standalone console entrypoints (`conductor-prompt`, `conductor-auto`), `--review` prompt mode, `-C`/`--repo-root` `.git`-boundary-guarded workspace discovery, and `--brain-dir` / `CONDUCTOR_BRAIN_DIR` override ([#110](https://github.com/jarredb9/finger-lakes-app-57/issues/110)).
* Added self-contained synthetic-fixture unit tests (`npm run test:conductor-tools`) and integrated them into `npm run test:agent:all` ([#110](https://github.com/jarredb9/finger-lakes-app-57/issues/110)).
* Added `scripts/agent/conductor-auto.py` to execute multi-task Conductor track phases unattended via fresh `agy --print` turns with strict flag ordering, POSIX process group isolation, wall-clock turn timeouts, and `--dry-run` preview support ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Added a composable Gemini 4 Hydrogen model matrix (`DEFAULT_MODEL_FAMILY`, `ROLE_EFFORT_MAP`) with three-tier role resolution (per-role CLI flags, `CONDUCTOR_*_MODEL` environment variables, and `--model-family`) to keep automated runs in Pool A while preserving interactive Pool B quota ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Added post-execution supervisor verification enforcing working tree cleanliness (with optional `--auto-recover`), dual-check Red assertion failure validation, Green test and type-check gates, `[exempt: <category>]` checks, Conventional Commits, Git notes metadata, and `plan.md` completion tracking ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Added unattended phase boundary gates executing Gate 1 `--checkpoint --unattended` verification and Gate 2 `/conductor:review` with conversation ID snapshotting, `Critical`/`High` exit-code-2 remediation handoff, and `[exempt: docs]` Tier 1 and Gate 2 fast-path skipping ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Added live `--output-format stream-json` progress parsing, configurable `--heartbeat` status updates, timestamped runner banners and errors, and per-turn transcript logging under `conductor/tracks/<track>/logs/` ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Extended `scripts/agent/generate-prompt.py` with `[exempt: <category>]` annotation parsing, non-TDD verification strategy mapping, `--skip-plan` inline blueprint fallback, and `--unattended` checkpoint prompt generation ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Documented unattended track execution and phase structuring rules in `docs/agents/conductor-auto.md` and `conductor/workflow.md`, backed by unit tests in `scripts/__tests__/test_conductor_auto.py` and `scripts/__tests__/test_generate_prompt.py` ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Added `--review-only` mode to `scripts/agent/conductor-auto.py` to re-run Gate 2 reviews on checkpointed phases, alongside pre-flight working tree cleanliness checks, exact NDJSON conversation ID logging, and TypeScript style-guide guardrails in `scripts/agent/generate-prompt.py` ([#150](https://github.com/jarredb9/finger-lakes-app-57/issues/150), [#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).

### Changed
* Converted `scripts/agent/generate-prompt.py` and `scripts/agent/conductor-auto.py` into thin Python-3.6-safe `os.execvp` CLI shims backed by in-process `templates` and `strategy` calls, slimmed `scripts/__tests__/test_generate_prompt.py` and `scripts/__tests__/test_conductor_auto.py` to integration smoke suites, and added `npm run conductor:auto` ([#110](https://github.com/jarredb9/finger-lakes-app-57/issues/110)).
* Extracted shared Markdown plan parsing into a legacy shared parser module (now consolidated into `conductor_tools.parser` / `conductor_tools.models`) so `conductor-auto` and `generate-prompt` share one parser and SHA-resolution flow without regex or `Review Fixes` divergence ([#150](https://github.com/jarredb9/finger-lakes-app-57/issues/150), [#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Decoupled `scripts/__tests__/test_generate_prompt.py` from live and archived Conductor tracks using self-contained temporary track fixtures ([#150](https://github.com/jarredb9/finger-lakes-app-57/issues/150), [#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).

### Removed
* Retired the legacy standalone Markdown plan parser and shell command parser modules and removed the deprecated composite TDD prompt flag ([#110](https://github.com/jarredb9/finger-lakes-app-57/issues/110)).

### Fixed
* Fixed Red-phase `test(` classification parity, fail-fast undeclared `[exempt]` validation, Red static-analysis stripping, `shell=False` verification command parsing, target-scoped greenfield Red verification with `ast.parse` checks, bounded `--auto-recover` verification repair with `revert_false_task_completion` rollback, non-empty blueprint validation in `check_plan_cache` / `assert_post_plan_invariants`, and `copy_to_clipboard` timeout/`DEVNULL` safety ([#110](https://github.com/jarredb9/finger-lakes-app-57/issues/110)).
* Scoped phase checkpoint git diff ranges in `scripts/agent/generate-prompt.py` to each phase's resolved end commit SHA instead of `HEAD` to prevent subsequent commits from polluting historical phase domain classification ([#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Hardened `conductor-auto.py` and `generate-prompt.py` phase completion and `## Phase: Review Fixes` parsing, backticked SHA regexes, ancestor commit validation, Red-phase test filtering, Deno/error failure detection, headless `--plan`/`--recovery` prompts, `assert_post_plan_invariants()` non-target ephemeral artifact rejection, and ephemeral review/log gitignore rules ([#150](https://github.com/jarredb9/finger-lakes-app-57/issues/150), [#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).
* Fixed `scripts/agent/inspect-session.mjs` to extract the final UUID from nested brain paths, track `read_file`/`write_file`/`edit_file` with compact JSON-quoted arguments and `GENERIC` read correlation, report real token telemetry with character fallback, compute multi-turn prompt histories and active durations, and guard `printReport()` against `null`/`undefined` prompts ([#150](https://github.com/jarredb9/finger-lakes-app-57/issues/150), [#162](https://github.com/jarredb9/finger-lakes-app-57/issues/162)).

[Unreleased]: https://github.com/jarredb9/finger-lakes-app-57/commits/HEAD/scripts/agent
