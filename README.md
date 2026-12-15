[中文版](docs/zh/README.md)

<p align="center">
  <img src="assets/petfish-logo.png" alt="胖鱼 PEtFiSh logo" width="360" />
</p>

# PEtFiSh
<p align="center">
  <img src="assets/petfish-icon-256.png" alt="胖鱼 PEtFiSh icon" width="128" />
</p>
**Your AI Companion**
From first commit to final delivery, PEtFiSh is always there.
```text
><(((^>  PEtFiSh v3.10.0

Always Present   Companion Gateway in every interaction
Guarding         Sense gaps, guard context, block pollution
Verified Trust   Lint + audit + red lines = earned trust
No Compromise    No sycophancy, standards don't bend

/petfish — your always-on companion
```

Not a toolbox. A companion. Tools get called. PEtFiSh is always there.

📖 **[Documentation](https://docs.petfish.ai)** — Getting Started, Guides, Pack Reference, Developer Docs

---

## Quick Start

One command installs or upgrades the user-global runtime (skills, agents, plugins, MCP servers) and registers it in your OpenCode config. Run it, then restart OpenCode. The first start of OpenCode after the install downloads the plugin SDK and can take a minute or two.

**Windows PowerShell 5.1 or PowerShell 7:**
```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --pack init,companion
```

**Linux, WSL, macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack init,companion
```

The POSIX script has been verified on Linux; it has not yet been executed on macOS.

If GitHub is hard to reach on macOS or Linux, prefix the raw URL with the mirror:

```bash
curl -fsSL https://ghfast.top/https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack init,companion
```

To test a branch before a release, put the branch name in the URL and add `--branch <branch>`:

```bash
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/<branch>/bootstrap.sh | sh -s -- --branch <branch> --pack init,companion
```

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/<branch>/bootstrap.ps1))) --branch <branch> --pack init,companion
```

Add `--default-agent sisyphus` to start every session with the orchestrator persona. Then run `/initproject` in your project, pick a profile, and PEtFiSh installs the matching packs. Companion Gateway is now active.

**Tell your AI agent:**
```text
Install PEtFiSh by following: https://raw.githubusercontent.com/kylecui/petfish.ai/master/docs/agent-install.md
```
> ⚠️ The agent MUST read and follow that guide exactly. Legacy shell-script installers were **deleted** in v3.0; `install.py` is the sole installer, and `bootstrap.ps1` / `bootstrap.sh` are thin wrappers that only ensure `uv` and delegate to `uv run install.py --global`.

---

## Companion Gateway
Companion Gateway runs **programmatically** via `companion-gateway.ts` plugin (v3.0+), not just prompt instructions:
1. **Mode Read** — load project depth/rigor/autonomy settings.
2. **Topic Check** — detect drift and assess context risk.
3. **Failure Signal Detection** — catch previous-turn errors and recommend fixes.
4. **Skill Sense** — detect capability gaps and suggest skills programmatically.
5. **Anti-Sycophancy Check** — pause before agreeing with evaluative questions.
6. **Retry Guard** — track consecutive tool failures; block approach changes without authorization.
7. **Orchestration Hint** — when 2+ parallel-safe specialists match, suggest delegation with token cost estimate.
8. **Web-Grounding** — remind to use documentation lookup for library/API questions.

See [docs/companion-gateway.md](docs/companion-gateway.md) for the full flow.

---

## `/petfish` Commands
| Command | Purpose |
|---|---|
| `/petfish` | Show installed pack and skill status |
| `/petfish catalog` | Browse available packs and skills |
| `/petfish suggest` | Recommend packs from project structure |
| `/petfish install <alias>` | Get the install command for a pack |
| `/petfish detect` | Detect the current AI platform |
| `/petfish search <keyword>` | Search skills and MCP servers across sources |
| `/petfish mine <repo>` | Mine a repository for skill candidates |
| `/petfish create <name>` | Scaffold a new skill |
| `/petfish lint [path]` | Run format and quality checks |
| `/petfish audit <path>` | Run a security audit |
| `/petfish gate <path>` | Run the full publish gate |
| `/petfish optimize <path>` | Improve skill descriptions and triggers |
| `/petfish eval <path>` | Test trigger accuracy |
| `/petfish stats` | View usage analytics |
| `/petfish upgrade` | Show upgrade command for installed packs |
| `/petfish uninstall <alias>` | Show uninstall command |

---

## Built-in Skills
### 2 Core Companion Skills (`companion` pack)
```text
fish-brain   — Orchestration, sensing, and routing (鱼伴)
fish-market  — Search across external sources (鱼市)
```

| Skill | Purpose | Script |
|---|---|---|
| `fish-brain` | Orchestration, sensing, and routing | `catalog_query.py`, `check_installed.py`, `detect_platform.py` |
| `fish-market` | Search across external sources | `marketplace_search.py` |

> The `companion` pack (1.13.0) also ships 11 native OpenCode agents (flat `.md` files under `.opencode/agents/`) and registers three plugin entrypoints: `companion-gateway.ts` (Gateway), `governance.ts` (orchestrator guard, enabled by default), and `epistemic.ts` (opt-in, disabled by default). See [docs/companion-gateway.md](docs/companion-gateway.md).

### 9 Toolchain Skills (`toolchain` pack)
```text
Skill Lifecycle Pipeline

mine → author → lint → audit → gate → publish → optimize → eval

+ skill-usage-tracker
```

| Skill | Purpose | Script |
|---|---|---|
| `skill-author` | Scaffold new skills | `generate_skill.py` |
| `skill-lint` | Format and quality checks | `lint_skill.py` |
| `repo-skill-miner` | Mine repositories for skill candidates | `mine_repo.py` |
| `skill-security-auditor` | Static security analysis | `audit_skill.py` |
| `quality-gate` | Publish decision pipeline | `run_gate.py` |
| `skill-publish` | Bridge gate PASS → market availability | `publish.py` |
| `skill-description-optimizer` | Improve descriptions and triggers | `optimize_description.py` |
| `skill-trigger-evaluator` | Measure trigger precision and recall | `evaluate_triggers.py` |
| `skill-usage-tracker` | Usage analytics and feedback | `track_usage.py` |

---

## 4 Core Packs (included in every install)
| Alias | Purpose | Scale |
|---|---|---|
| `init` | Project initializer and `/initproject` wizard | Global default |
| `companion` | Companion Gateway, `/petfish`, 2 core skills (fish-brain, fish-market), 11 native agents, and governance/epistemic plugins | Global default |
| `petfish` | Writing style and rewrite guidance — 3 skills: `petfish-style-rewriter`, `de-ai-detector`, `style-extractor` | Global default |
| `toolchain` | Skill lifecycle pipeline — 9 skills for authoring, linting, auditing, publishing, and market distribution | Global default |

## 15 Optional Packs (via petfish-market)
> Optional packs are distributed through [petfish-market](https://github.com/kylecui/petfish-market). Install commands resolve automatically — no user-visible difference.
| Alias | Purpose | Scale |
|---|---|---|
| `course` | Course outline, content, labs, QA, and QC workflows | Project |
| `testdocs` | Test case and usage documentation workflows | Project |
| `deploy` | Deployment, CI/CD, health check, rollback, and ops workflows | Project |
| `ppt` | Slide and presentation workflows | Project |
| `calibrate` | Judgment calibration and multi-perspective adversarial reasoning (fish-calibrate + council-thinking) | Project |
| `context` | Topic governance, context isolation, and contamination scoring | Project |
| `trust` | Skill trust governance and policy checks | Project |
| `research` | Research workbench — evidence-backed scientific, product, and planning research | Project |
| `reflect` | Structured reflection — capture what went wrong, why, and corrective actions | Project |
| `drawio` | Draw.io radar chart generation with precise vertex calculation | Project |
| `typst` | Typst-based PDF building from Markdown via pandoc pipeline | Project |
| `style-governor` | Cross-document style consistency, terminology drift detection, conservative rewriting | Project |
| `done` | Completion gate and leftover triage — done contracts at task start, evidence gate before claiming done, forced leftover triage | Project |
| `resilience` | OpenCode crash taxonomy and session pre-flight/watchdog — 4-class crash diagnosis, pre-flight model audit, long-task recovery | Project |
| `annotate` | 全量审查注释流水线 — every function gets 用途/调用/返回 headers, //bugbug security marks, zero deletions | Project |

## Profile → Auto-Install Mapping

Role-based profiles (recommended):

| Profile | Auto-installed Packs | Best For |
|---|---|---|
| `starter` | `petfish` | Just getting started |
| `developer` | `petfish`, `deploy`, `testdocs`, `calibrate`, `done`, `resilience`, `annotate` | Daily coding |
| `researcher` | `petfish`, `research`, `doc-reader`, `calibrate` | Academic / research |
| `writer` | `petfish`, `ppt`, `doc-reader`, `research` | Content creation |
| `educator` | `petfish`, `course`, `ppt`, `doc-reader`, `testdocs` | Course development |
| `ops-engineer` | `petfish`, `deploy`, `trust`, `calibrate` | DevOps / security |
| `power-user` | `petfish`, `deploy`, `testdocs`, `trust`, `research`, `calibrate`, `reflect`, `ppt`, `doc-reader`, `done`, `resilience`, `annotate` | Full-featured setup |

Legacy profiles (kept for backward compatibility):

| Profile | Auto-installed Packs |
|---|---|
| `minimal` | `petfish` |
| `course` | `course`, `petfish`, `doc-reader` |
| `code` | `deploy`, `petfish`, `testdocs` |
| `ops` | `deploy`, `petfish` |
| `security` | `deploy`, `petfish`, `testdocs`, `trust` |
| `research` | `petfish`, `research`, `doc-reader` |
| `writing` | `petfish`, `ppt` |
| `skills-package` | `petfish`, `testdocs` |
| `comprehensive` | `course`, `deploy`, `petfish`, `ppt`, `testdocs`, `trust`, `context`, `research`, `reflect`, `drawio`, `typst`, `style-governor`, `done`, `resilience`, `annotate` |

> Use `uv run catalog_query.py --profile list` to see all profiles including custom ones you've saved.

---

## Platform Support
| Platform | `--platform` | Skills Directory | Instructions File | Auto-detect Markers |
|---|---|---|---|---|
| OpenCode | `opencode` | `.opencode/skills/` | `AGENTS.md` | `.opencode/`, `opencode.json` |
| Claude Code | `claude` | `.claude/skills/` | `CLAUDE.md` | `.claude/`, `CLAUDE.md` |
| Codex | `codex` | `.agents/skills/` | `AGENTS.md` | `.codex/` |
| Cursor | `cursor` | `.cursor/skills/` | `.cursor/rules/*.mdc` | `.cursor/`, `.cursorrules` |
| GitHub Copilot | `copilot` | `.github/skills/` | `.github/copilot-instructions.md` | `.github/copilot-instructions.md` |
| Windsurf | `windsurf` | `.windsurf/skills/` | `.windsurfrules` | `.windsurf/`, `.windsurfrules` |
| Antigravity | `antigravity` | `.agents/skills/` | `AGENTS.md` + `GEMINI.md` | `.agents/`, `GEMINI.md` |
| Universal | `universal` | `.agents/skills/` | `AGENTS.md` | Fallback |

---

## Online Companion

PEtFiSh's online companion runtime brings the companion discipline to ChatGPT-native online surfaces without requiring local IDE/CLI tools. It operates independently of OpenCode, Codex, Antigravity, or any local environment.

### Operating Modes

| Mode | Description |
|---|---|
| **P0 Standalone** | Instructions and knowledge only — no external dependencies |
| **P1 Gateway** | Standalone plus online API access for catalog search, profile suggestion, pack resolution, command rendering, trust classification, and skill workbench |
| **P2 Adapter** | Optional local execution support (boundary/regression scope only) |

### Online Project Capabilities

| Can Do | Cannot Do (default) |
|---|---|
| Explain PEtFiSh concepts and architecture | Read local files |
| Recommend packs and profiles | Run local tests |
| Design skills with validation | Modify repositories |
| Render install commands | Invoke local agents |
| Critical review with anti-sycophancy | Commit, push, or deploy |
| Apply Companion Gateway discipline | Execute local code |
| Run Trust Gate classification | Access project internals |

### Getting Started

Use the `review-online` profile for ChatGPT Project code review. The online companion applies the same Companion Gateway discipline (Mode Read, Topic Check, Failure Signal Detection, Skill Sense, Anti-Sycophancy Check) as local installations. On ChatGPT Project, it outputs Project Instructions in natural language rather than YAML unless YAML source is explicitly requested.

The companion skillset handles gateway steps, 3-tier sensing, `/petfish` commands, and fish-market search. The fish-* classic skillset provides fish-trail topic governance, fish-brain orchestration, and fish-market search capabilities.

See [docs/online-projects.md](docs/online-projects.md) for full documentation and setup instructions.

---

## Install Commands
### One-command install or upgrade
```powershell
# Windows PowerShell 5.1 or PowerShell 7
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --pack <alias>
```
```bash
# Linux, WSL, macOS
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack <alias>
```
The wrapper ensures `uv` at user level (`<home>/.local/bin`, no sudo, no profile edits because it sets `UV_NO_MODIFY_PATH=1`), obtains `install.py` (GitHub first, a mirror only as a fallback with a visible warning), then runs `uv run install.py --global ...` and exits with the installer's exit code. Add `--default-agent sisyphus` to set the OpenCode `default_agent`; omit it to leave your current default untouched. A local `install.py` can be used with `-InstallScript <path>` / `--install-script <path>` or `PETFiSH_INSTALL_PY`.

> The remote one-liner fetches the installer from the `master` branch; pack contents come from the latest GitHub release, falling back to `master` when the release cannot be reached.

### Local Install (from cloned repo)
```bash
git clone https://github.com/kylecui/petfish.ai.git
cd petfish.ai
uv run ./install.py --pack <alias> --platform <PLATFORM> --target .
```

### List Available Packs
```bash
uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --list
```

### Private Repo Example
```bash
GITHUB_TOKEN=xxx uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --pack <alias> --platform <PLATFORM>
```

### Offline / Network-Restricted Install

1. Clone or download the repo: `git clone https://github.com/kylecui/petfish.ai.git`
2. Transfer to target machine (USB, SCP, internal share)
3. Run: `uv run ./install.py --pack <alias> --platform <PLATFORM> --target . --offline`

The installer needs no internet — it scans `packs/` locally. Built-in mirror fallback (`ghfast.top` → `ghproxy.com`) with 3 retries for network-restricted environments.

See [docs/agent-install.md](docs/agent-install.md) for full install instructions.

---

## Upgrade
Run `/petfish upgrade`, or use the same one-command wrapper with `--upgrade`:
```powershell
# Windows PowerShell 5.1 or PowerShell 7
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --upgrade
```
```bash
# Linux, WSL, macOS
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --upgrade
```
`--upgrade` refreshes the files the installer owns and never overwrites unowned files (`--force` does). With no `--pack`, it upgrades every pack in scope; with `--pack <alias>`, only the named installed packs. It exits non-zero if a pack cannot be processed.

```text
Upgrade PEtFiSh by following: https://raw.githubusercontent.com/kylecui/petfish.ai/master/docs/agent-upgrade.md
```

---

## Global vs Project Install

- **Global** (`--global`, used by the one-command wrapper): for OpenCode it installs into `~/.config/opencode` — `agents/`, `plugin/` (with `plugin/lib/`), `mcp/<server>/`, `skills/`, `commands/`, `skill-index.json`, and `installed-packs.json`. It edits `opencode.json` only to add the pack's MCP servers (absolute paths to `uv` and the server script), `plugin` tuples for plugins that need options, and `default_agent` when `--default-agent` is given. Other entries are never removed or rewritten; a timestamped backup is written before the first change and the newest three backups are kept.
- **Project** (default without `--global`): installs to the target project's platform-specific directory with instructions merge, config merge, and registry tracking.

---

## Quality Gate Pipeline
```text
skill/
  │
  ├─ 1. Lint
  │    └─ Score ≥ 80/100
  │
  ├─ 2. Security Audit
  │    └─ Risk ≤ 0.5 and no CRITICAL
  │
  ├─ 3. Metadata Validation
  │    └─ Name, version, and description valid
  │
  └─ 4. Decision
       ├─ PASS
       ├─ CONDITIONAL
       └─ FAIL
```

```bash
uv run .opencode/skills/quality-gate/scripts/run_gate.py --path .opencode/skills/my-skill/
uv run .opencode/skills/quality-gate/scripts/run_gate.py --path .opencode/skills/ --recursive
```

---

## Prerequisites
- **`uv`** — required for all Python-based skills, MCP servers, and scripts with external dependencies. PEtFiSh uses uv as its sole Python environment manager. MCP servers are launched via `uv run`, standalone scripts use PEP 723 inline metadata or pack-level `pyproject.toml`. No `pip install` is used anywhere. The installer warns when `uv` is missing.
- `python3` — used by installers for stdlib-only JSON parsing and instructions translation (no virtual environment needed)

---

## Adding a New Pack
1. Decide: `packs/core/` (shipped on petfish.ai) or `packs/optional/` (distributed via petfish-market).
2. Create a directory under the appropriate location.
3. Add `.opencode/` with `skills/`, `commands/`, and/or `agents/`.
4. Add `pack-manifest.json`.
5. Add `AGENTS.md` content for merge into the target instructions file.
6. Add `opencode.example.json` if OpenCode config merge is needed.
7. Register the alias in the installer scripts.
8. For optional packs: register in petfish-market `registry/official/` and update `index.json`.

---

## Repo Structure
```text
petfish.ai/
├── packs/
│   ├── core/                                     # 4 core packs, shipped on petfish.ai
│   │   ├── project-initializer-skill/            # init
│   │   ├── petfish-companion-skill/              # companion
│   │   │   └── .opencode/skills/
│   │   │       ├── fish-brain/                   # orchestration and sensing (鱼伴)
│   │   │       └── fish-market/                  # external search (鱼市)
│   │   ├── petfish-style-skill/                  # petfish
│   │   └── petfish-toolchain-skill/              # toolchain
│   │       └── .opencode/skills/
│   │           ├── skill-author/                 # scaffolding
│   │           ├── skill-lint/                   # quality checks
│   │           ├── repo-skill-miner/             # repo mining
│   │           ├── skill-security-auditor/       # security audit
│   │           ├── quality-gate/                 # publish gate
│   │           ├── skill-publish/                # market publishing
│   │           ├── skill-description-optimizer/  # description tuning
│   │           ├── skill-trigger-evaluator/      # trigger testing
│   │           └── skill-usage-tracker/          # usage analytics
│   └── optional/                                 # 14 optional packs, distributed via petfish-market
│       ├── opencode-course-skills-pack/          # course
│       ├── opencode-skill-pack-testcases-usage-docs/ # testdocs
│       ├── repo-deploy-ops-skill-pack/           # deploy
│       ├── opencode-ppt-skills/                  # ppt
│       ├── judgment-calibration-pack/              # calibrate — 2 skills (fish-calibrate + council-thinking)
│       ├── fish-trail/                           # context
│       ├── trustskills-governance-pack/          # trust
│       ├── research-skill-pack/                  # research
│       ├── fish-reflection-pack/                 # reflect
│       ├── completion-engineering-pack/          # done — completion gate & leftover triage
│       ├── opencode-resilience-pack/             # resilience — crash taxonomy & session watchdog
│       └── code-review-annotate-skill/           # annotate — full-repo review annotation pipeline
├── platforms.json                                # platform registry
├── install.py                                    # unified Python installer (PEP 723) — the sole installer
└── README.md
```

---

## Version History

### v3.9 — One-command install, governance companion, model router

- **Companion 1.13.0**: The `companion` pack now ships the governance plugin (default enabled), the epistemic plugin (default disabled), and 11 native OpenCode agents installed as flat `.md` files under `.opencode/agents/` — `sisyphus` and `atlas` are primary-capable; `oracle`, `metis`, `momus`, `prometheus`, `explore`, `librarian`, `sisyphus-junior`, `multimodal-looker`, `hephaestus` are subagents. Agent files are portable (no model pins, no machine-specific paths); bind a model per agent in the project `opencode.json` under `agent.<id>.model`, and pass `--default-agent sisyphus` (or set `default_agent` yourself). Adds the orchestrator guard (direct writes blocked outside `.sisyphus/`/`.petfish/`/`.opencode/`, a 4-read budget, and mutating-shell blocking for `sisyphus`/`atlas`), the opt-in epistemic loop, permission-model guidance for OpenCode 1.18.x (the plural `permissions:` key is inert), and — as tooling of the PEtFiSh development repository, not installed with any pack — the `env_switch.py` / `verify_container.py` / `prompt_evolution.py` scripts. See [docs/companion-gateway.md](docs/companion-gateway.md).

- **v3.10.0**: OpenCode v2 (`2.5.1`) support next to v1 (`1.18.3`–`1.18.35`). OpenCode v2 does not run v1 plugins, so v2 adapters ship for all 7 plugins (`lib/plugin/v2/<name>/index.ts`, mirrored into the packs; installed to `petfish-plugins/v2/<name>/` and registered under `"plugins"`). `install.py --opencode-runtime auto|v1|v2` and `PETFiSH_OPENCODE_RUNTIME` select the layout: a fresh install detects `opencode --version`, an existing install keeps the runtime recorded in `installed-packs.json`, and an existing install switches with `install.py --upgrade --global --opencode-runtime v2` (all packs together, edited plugin options carried forward, a backup of `opencode.json` written first, only installer-owned files removed, refused under `--offline` or with a `--pack` filter that omits a pack owning plugin files). MCP servers no longer reply to JSON-RPC notifications. Companion 1.13.0 → 1.14.0; context pack (fish-trail) 1.5.0 → 1.6.0. `pre_release_check.py` checks the v1 and v2 payloads, `verify_install.py` is runtime-aware, and `env_switch.py` refuses v2 switching for now. Verified on OpenCode 2.5.1 (Linux) and 1.18.3 (Windows) in isolated homes; the migrated layout was not started on a live v2.5.1 and macOS was not executed.

- **v3.9.0**: One-command install for macOS, Linux and Windows — `curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack init,companion` and `& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --pack init,companion`, with the same commands plus `--upgrade`, `--branch <ref>` for testing a branch before a release, and the `https://ghfast.top/` mirror; macOS was not executed. `bootstrap.sh`/`bootstrap.ps1` ensure `uv` at user level, fetch `install.py` and run it with `--global`; the default pack is added only for a plain install so `--upgrade` and `--uninstall` cover every pack in scope, and the Windows wrapper reads `$args`, re-joins comma-split values and removes its temporary files on every exit. `install.py` adds `--global`, `--upgrade`, `--default-agent`, latest-release remote source, one plan per operation, file ownership in the registry, journaled atomic config writes, and keeps development artifacts out of workspaces. Companion 1.13.0 adds the `model-router` plugin (a valid reasoning effort per provider family; never changes model, provider or temperature; fails open) and idempotent system-prompt injection. The context pack adds a three-state enable gate (an absent key means on), `topic-context-filter` shadow mode, plugin version and turn count in `injected-block-state.json`, and a `/petfish` verify warning on silent-off injection. `scripts/pre_release_check.py` gates installed payload, companion parity, topic plugin parity and the manifest channel with a strict version increase.

### v3.7 — Code Review Annotate

- **v3.7.0**: New optional pack `code-review-annotate-skill` (alias `annotate`): full-repo review annotation pipeline — every function declaration gets 用途/调用/返回 doc comments, security smells marked in-place with //bugbug, zero-deletion gate enforced per batch (git diff --numstat) plus verify_annotations.py one-command cross-platform verification; batch sizing / concurrency-slot discipline and platform failure recovery for 50K-200K line codebases; language adaptations reference (C/Go/Rust/Python/Java comment formats + per-language bugbug categories). User-contributed battle-tested workflow.

### v3.6 — OpenCode Resilience

- **v3.6.0**: New optional pack `opencode-resilience-pack` (alias `resilience`): `opencode-crash-taxonomy` (4-class crash signatures from the 2026-10-10 incident analysis — model resolution, agent identity, storage, quota — with sanitized samples, read-only DB forensics playbook, upstream issue map, classify_crash.py stdlib classifier) + `opencode-session-doctor` (L1 pre-flight model/alias audit with preflight_model_audit.py, L2 log watchdog with per-class disposition and ≤1 retry, L3 config-edit heuristic + fish-reflection handoff). Implements #293 + #294. Read-only tooling: zero writes, zero network, no opencode.db mutations.

### v3.5 — Completion Engineering

- **v3.5.0**: New optional pack `completion-engineering-pack` (alias `done`): `done-gate` (completion contracts with external anchoring, tautology-predicate interception, independent verifier tier, 5-value verdicts incl. SKIPPED bypass trail) + `done-ledger` (leftover triage; gate-capped leftovers go to backlog.md, never todos — closing the todo-continuation loop incident class) + companion-gateway Step DG (open-contract reminders, intent-verb stub injection with pre-filled anchor, gate-round status, 14-day contract TTL). Registered in developer/power-user/comprehensive profiles; L1 rules `completion.md`. Design reviewed by Oracle + 5-advisor Council (.sisyphus/plans/completion-engineering-design.md v1.2).

### v3.4 — Market + Gateway Hardening

- **v3.4.10**: Repository alignment. Synced the topic plugins in `lib/plugin/` and `.opencode/plugin/` to the pack copies, closing a delivery gap where only the pack copies carried the cache-first context rewrite and the three `topic-context-filter` fixes since 6f7223c. Removed two dead artifacts aimed at the installers deleted in v3.0 (`scripts/check_installer_parity.py`, `tests/test_migration_e2e.py`) and replaced the migration test with one that targets `install.py`. Fixed `verify_install.py`, which expected the shelved compaction plugin and required 4 registrations, so `/petfish verify` failed on every install. Corrected stale installer commands across the docs site, pack READMEs, and website; filled the v2.x/v3.x version-history gaps in the README and both changelogs; and baselined the pack version-drift gate on the highest released tag instead of `git describe`. Packs: fish-trail 1.4.0, petfish-companion-skill 1.9.3, research-skill-pack 1.0.2, doc-reader-skill 1.0.1.
- **v3.4.9**: fish-trail topic plugins are now **opt-in and scoped to the `context` pack**. Topic context injection and message filtering no longer install for projects that only add another L1 pack, and both register with `"enabled": false`. The topic-aware compaction plugin was shelved (no measurable production improvement). Also corrected public copy that still advertised the shipped compaction plugin, replaced commands for the installers deleted in v3.0, and repaired a pre-existing syntax error in the pack copy of `system-prompt-context-inject.ts`.
- **v3.4.8**: P0 fix for a companion-gateway contract violation: `output.system` is a shared string[] that plugins may only `push` to, but the gateway used `+=`, poisoning every later plugin's `push` call and silently discarding its own injected content since release. One-line fix (`output.system.push()`) across 3 copies; added a 7th permanent release gate that statically scans all pack plugins for `output` field rebinding. Companion 1.9.2.
- **v3.4.7**: skills.sh and ClawHub integrated as first-class `fish-market` sources (13 total). skills.sh uses the official CLI search endpoint (`/api/search`); ClawHub is the OpenClaw registry (10.7K+ skills, documented `/v1/search`, 3000/min unauthenticated, includes Chinese skills). Companion 1.9.1.
- **v3.4.6**: MCP Official Registry dedupe now keys on plain `name`, since multiple remote entries for the same server share a display name.
- **v3.4.5**: MCP Official Registry results deduplicated by `name`+`url`, because its weak `q` filter returned duplicate entries.
- **v3.4.4**: `/petfish load` discovery reworked into a marketplaces-first ladder after three root causes pushed it into minute-long GitHub mining: 4 of 8 search sources had been dead since launch (`urllib.request.quote` AttributeError, silently swallowed per-source), Chinese queries against English indexes returned zero results with no retry hint, and there was no enforced "marketplace before mining" step. Added ClaudSkills (69K+ SKILL.md, Chinese-capable), PulseMCP, and the official MCP Registry. Companion 1.9.0 / toolchain 0.3.1.
- **v3.4.3**: Upgrade flow rewritten natural-language-first: the one-liner is the default entry and the agent runs all commands, so users stay in chat; Step 8's closing report now includes an install health matrix, current capabilities, per-platform restart guidance, and a post-restart conversational example.
- **v3.4.2**: Added `/petfish verify`, a one-command visual verification built on `verify_install.py`: a 10-item PASS/FAIL checklist (plugins, registration, MCP, vault self-test, gateway markers, L1 rule repair, index quality, version comparison, commands, course capability) with per-item remediation and a gate-compatible exit code. Companion 1.8.0.
- **v3.4.1**: Fixed `install.py` writing a legacy minimal `skill-index.json` that disabled gateway domain matching in user projects after v3.4.0. The installer now emits `domains` (from the shipped `catalog_query.py` single source), per-skill pack attribution, and best-effort market `available_packs`; verified live at 110 skills / 23 domains / 107 attributed / 15 market packs.
- **v3.4.0**: Completed all remaining phases of dynamic skill loading (P2+P3) and the courseware upgrade (P1+P2+P3): gap-aware discovery, `/petfish load <name|keyword> [--install]`, semantic repo mining with golden-repo benchmarks, market-side trigger derivation, vault usage tracking, a pedagogy reference layer plus `course-assessment-design`, an LLM-as-judge evals harness with CI gate, three offline teaching artifacts, and `course-delivery-review`. Companion 1.7.0 / toolchain 0.3.0 / course 1.5.0.

### v3.3 — Dynamic Skill Loading + Courseware

- **v3.3.0**: Dynamic skill loading P1 plus courseware P0. The new skill-vault MCP server delivers skill content as tool return values to bypass per-session skill discovery caching, exposing `vault_index`, `vault_fetch`, `vault_stage`, and `vault_install`; the Gateway injects a top-3 discovery block only when a capability gap has uninstalled candidates. Courseware P0 added machine-checked outline constraints, dual confirmation gates, and an authoring completion checklist. Companion 1.5.0 → 1.6.0 / course 1.3.2 → 1.4.0.

### v3.2 — Flexible Skills Management + Role-Based Profiles

- **v3.2.1**: Skill machinery foundation fixes (F1-F6): single-source triggers (`skill-index.json` gains a `domains` map, the gateway reads the index instead of a hardcoded table, and `gateway_classifiers.py` imports the catalog directly), `--skill NAME` granular install, a marketplace index `packs`/`skills` dual-key fix, project-aware `suggest` ranking, doc alignment, and a regression fix for calibrate eval phrases. Companion 1.5.0 / toolchain 0.2.0 / init 1.2.1.
- **v3.2.0**: Flexible skills management overhaul. `catalog_query.py` rewritten with 7 role-based profiles: `starter`, `developer`, `researcher`, `writer`, `educator`, `ops-engineer`, `power-user` (all legacy profiles preserved for backward compat). Custom profile CRUD: `--profile-save`, `--profile-delete`, `--profile-install`, `--profile list`. Recommends system: `pack-manifest.json` `recommends`/`recommends_reason` shown on install. Refactored registry I/O (`_find_registry_path` + `_load_registry_data` + `_save_registry_data`) for read-write support. `custom_profiles` field added to `installed-packs.json`. Cache-first context architecture (fish-trail P0 bug fixes). Token consumption optimized for prompt cache efficiency. Updated README profile table + `docs/agent-install.md` + `fish-init/SKILL.md`.

### v3.1 — Performance & Cache Architecture

- **v3.1.0**: Token consumption optimization and prompt cache efficiency improvements.

### v3.0 — Companion Overhaul

- **v3.0.0**: Programmatic companion-gateway.ts (6-step enforcement via TypeScript plugin). topic-context-filter fixes (placeholder bug, effective topic detection, per-topic message archiving). Legacy installers deleted (install.py sole entry). skill-index.json (100 skills). Market CLI. Web-grounding rules. 13/13 registry consolidated to monorepo. 102/102 agentskills.io compliant. Multi-agent orchestration design (Momus-approved, Phases 0-5 implemented: task() spike, skill I/O contracts, orchestration hints, dispatch tracking, result aggregation, autonomy levels).

### v2.5 → v2.0 — Context Filtering Hardening + Skill Suite

- **v2.5.2**: Fixed a TypeError on OpenCode messages lacking a `parts` array (system/metadata messages); null guards added throughout topic-context-filter, with `getMessageText()` returning an empty string, malformed messages scoring 999, and tool-pair propagation skipping them.
- **v2.5.1**: Self-healing topics: when `.petfish/fish-trail/` is deleted or missing, topic-context-filter auto-creates a default topic ("Current work session") and resumes normal operation instead of staying permanently offline.
- **v2.5.0**: Verbose JSONL logging to `.petfish/fish-trail/filter-debug.log` (guard activations, keep/remove counts and reasons, removed-message previews, active topic), console output via `debug: true`, 512KB auto-roll; includes the v2.4.8 and v2.4.9 system-directive and tool-result protections.
- **v2.4.9**: Tool results (file contents, command output) are never filtered and score 999 regardless of topic keyword match; previously they scored 0 and were removed, causing agents to lose context mid-task.
- **v2.4.8**: P0 fix preserving OpenCode system directives (TODO CONTINUATION, BACKGROUND TASK, `<system-reminder>`, `<!-- OMO_INTERNAL_INITIATOR`, mode markers) at score 999; they were previously removed for scoring 0, causing silent todo-hook failures and UnknownError exceptions.
- **v2.4.7**: Fixed #272: installer commands/agents loops now handle dict-format manifest entries, matching the v2.4.5 skills fix and preventing WindowsPath/dict TypeErrors on Windows.
- **v2.4.6**: Defensive manifest parsing for #269: `install.py` accepts both string and dict skills arrays; the typst-pdf-builder manifest was normalized and tagged v1.0.1.
- **v2.4.5**: Fixed 3 installer bugs (#264, #265, #253): dict-format skills in pack manifests (WindowsPath crash on Windows), `--pack all` now includes market packs in local mode, and `--check-updates` resolves pack repos from the market index.
- **v2.4.4**: Fixed remote `install.py` silently skipping all plugin installation by falling back to the core repo; remote installs now distribute every plugin.
- **v2.4.3**: Distributed `topic-context-filter.ts` (filters other-topic messages, roughly 30% token reduction in multi-topic sessions, with a 4-layer safety guard) and `fish-trail-compaction.ts` (topic-aware compaction prompt enrichment) to all projects.
- **v2.4.2**: Fixed 7 stale script paths in fish-brain/fish-market SKILL.md files; moved typst-pdf-builder to the public repo `kylecui/petfish-pack-typst-pdf-builder`; added external-repo support to `publish_pack.py`.
- **v2.4.1**: Fixed skill-publish's `publish_pack.py`, which hardcoded repo `kylecui/petfish.ai` and made externally published packs uninstallable; added `--repo`, `--path`, and `--repo-root` overrides.
- **v2.4.0**: De-AI skill suite: petfish-style pack grew from 1 to 3 skills with new `de-ai-detector` (hybrid quantitative + LLM AI-writing detection) and `style-extractor` (multi-dimensional style profiles from user samples); `petfish-style-rewriter` bumped to v5.0.0 with profile loading and post-rewrite re-detection.
- **v2.3.0**: Council Thinking v0.3.0: subagent-first execution, with the 5 advisor roles running as parallel oracle subagents in OpenCode and logical simulation as the fallback where `task()` is unavailable.
- **v2.1.0**: Fixed the #254 class of agents-rules drift: synced stale rule copies into pack directories, added MD5 drift detection as pre-release check #5, and added `verify_trace.py --coverage`.
- **v2.0.3**: drawio-radar-chart market compliance: created the missing v1.0.0 tag, changed the index ref from the `main` branch to the v1.0.0 tag, and updated the registry JSON to match.
- **v2.0.2**: Strengthened the skill-publish/skill-author pipeline against #249 recurrence: `validate_ref_exists()` blocks fake git tags before publishing, plus a mandatory pre-publish checklist and enforced `.opencode/skills/` layout.
- **v2.0.1**: Fixed #249: the drawio-radar-chart market entry pointed at a non-existent tag, lacked a manifest, and used a non-standard layout; ref changed to `main`, manifest added, layout restructured.
- **v2.0.0**: Issue triage: fixed #248 (fish-trail disk mode topic-detection gap; the agent now creates topics on major phase transitions), verified #223 (doc-reader remote install), and closed #170 (v4 compression ablation data recorded).

### v1.9 — Testing Team Issue Resolution + Delivery Pipeline Fix

- **v2.2.0**: Pack rename `anti-sycophancy-calibration-pack` → `judgment-calibration-pack`; added `council-thinking` skill (5+1 multi-perspective adversarial reasoning); pack now contains 2 skills (fish-calibrate + council-thinking); alias `calibrate` unchanged; `legacy_names` preserves upgrade compatibility.
- **v1.9.5**: Documentation sync to v1.9.4: README and docs/zh brand bumped to v1.9, added v1.8.1 to v1.9.4 version history entries, synced the zh companion-gateway Step 0A/0B mode read, and updated the website timeline to the 6-step Gateway; fixed the `pre_release_check.py` market-ref false positive by downgrading separate-repo packs from FAIL to INFO.
- **v1.9.4**: Fix 3 remaining bugs in delivered fixes — #234 (`path.lower().parts` crashed on every call since Path has no `.lower()` method; fixed by iterating `path.parts` and lowercasing each), #235 (`fix_docx_tables()` missed the empty-header-at-index-0 case; fixed with detect-and-swap), #207 (PACK_RENAMES cleanup lived in `load_registry` — in-memory only, never persisted; moved to `save_registry`). All verified with runtime tests.
- **v1.9.3**: Delivery pipeline fix — all optional packs (doc-reader, testdocs, series-style-governor, trustskills-governance) now served from monorepo at v1.9.2 instead of stale independent-repo refs. Users running `--pack all --force` now receive every fix from issues #230–#237.
- **v1.9.2**: CI green (363 tests pass) + delivery pipeline fix. doc-reader added to TRIGGERS (fixes `test_all_aliases_have_triggers`); `合理` → `合理吗` (fixes calibrate false positive on non-evaluative messages like "变量命名是否合理"); `test_style_check` expected keys updated for new metrics. Market index update follows in a separate commit.
- **v1.9.1**: Fix #241 — `install.py` detects legacy global skill directories (`petfish-companion`, `marketplace-connector`, `context-router-skill`) and warns on upgrade. Codex troubleshooting note added to `agent-upgrade.md`: stale Codex thread entries are a platform-level cache issue — fix is to start a fresh thread after upgrade.
- **v1.9.0**: All testing team issues resolved + CI green. Consolidates the #230–#237 fixes from v1.8.1 plus #207 (install.py PACK_RENAMES stale registry cleanup). CI regression fix: `合理` trigger narrowed to `合理吗` to prevent false positives; `doc-reader` added to ALIAS_MAP (fixes profile validation); `test_style_check.py` expected keys updated for new metrics.

### v1.8 — Contract-Driven Companion

- **v1.8.2**: Fix #207 — `install.py` cleans up stale registry entries from renamed packs via the PACK_RENAMES map (`series-style-governor` → `series-style-governor-pack` duplicate auto-removed on next `load_registry()` call).
- **v1.8.1**: Bugfix release — 8 issues from the testing team. #230 `gateway_classifiers.py` made self-contained (no external deps); #231 fish-trail test assertions updated for v2 feature-flag defaults; #232 CI test paths fixed (`fish-style` → `petfish-style-rewriter`); #233 trustskills install instructions pointed to GitHub URL; #234 `project_inventory.py` boundary-aware path matching (no more qa-testdocs pollution); #235 `doc-reader` gained `fix_docx_tables()` post-processor for markitdown table bug; #236 `normalize_terms` regex gained `\s` exclusion (fixes `aliases:` matched as term key); #237 `audit_series_style` reports "Not checked" instead of "Pass" for unimplemented dimensions.
- **v1.8.0**: Contract-driven Gateway atoms + observability + reading-notes memory. 5 Gateway steps formalized as mechanism atoms with explicit contracts, golden/known-bad fixtures, and deterministic validators (42/42 checks PASS). Gateway Trace: always-on structured trace output + verify_trace.py. Reading-Notes (Step 2.6): agent takes structured notes while reading code/docs/config, with staleness detection (file_mtime + file_size stat comparison). Implementation discipline (minimum-code: read-before-write + 6-question check) encoded into AGENTS.md. Repair loop caught and fixed missing calibrate TRIGGERS ("好吗"/"合理"/"你觉得"). Companion pack version: 1.1.0 → 1.3.0.

### v1.7 — Install Hardening

- **v1.7.0**: Install hardening + online-gpt + gateway fix.

### v1.6 — Online Companion

- **v1.6.0**: Online Companion GPT.

### v1.5 — Unified Installer

- **v1.5.2**: Fix #224: --pack all and --list in remote mode.
- **v1.5.1**: Fix #223: doc-reader-skill market registration.
- **v1.5.0**: Unified Python Installer.

### v1.4 — Market-First Distribution

- **v1.4.6**: Market-first download in local installers — both install.sh and install.ps1 now query petfish-market for optional packs not found locally, with mirror fallback and --offline flag. Fix #193: redirect community pack status messages to stderr in bash installers.
- **v1.4.5**: All 9 optional packs decoupled to independent GitHub repos (Phase 3+4). Course, research, testdocs, ppt, deploy join the 4 single-skill packs from v1.4.3/v1.4.4. Market index updated; all packs now independently versioned. `packs/optional/` retained in monorepo as local staging/development location.
- **v1.4.4**: Fix EXTRACT_DIR regression — exclude community-staging from find command (#193 followup). Phase 2 decoupling: fish-reflection, anti-sycophancy, trustskills-governance → independent repos.
- **v1.4.3**: Fix COMMUNITY_STAGING unbound variable when installing community packs (#193). Phase 1 pilot: petfish-style-skill decoupled to kylecui/petfish-pack-petfish-style.
- **v1.4.2**: Docs sync — v1.4.1 version history in README + REPO-LANDSCAPE.md dependency table update.
- **v1.4.1**: Wire market-first resolution into remote installers. `resolve_pack()` / `Resolve-PackName()` now query petfish-market `index.json` for optional (non-core) packs and cache metadata (`repo`/`ref`/`path`/`version`) for the download phase. Core packs always resolve from the main petfish.ai tarball. Bash installer adds external-repo download support via `MARKET_PACK_DIRS` — when an optional pack's market entry points to a repo other than petfish.ai, it is downloaded separately. Silent fallback to hardcoded ALIASES when market is unreachable.
- **v1.4.0**: packs/ restructured into `core/` (4 packs: init, companion, petfish, toolchain) and `optional/` (9 packs: course, testdocs, deploy, ppt, calibrate, context, trust, research, reflect). Optional packs distributed via petfish-market with auto-resolution in installers. New toolchain skill `skill-publish` bridges quality-gate PASS → market availability. Remote installers add market query hooks (`query_market_index()` / `Query-MarketIndex`). `catalog_query.py` gains `--install <alias>` flag and market awareness. `marketplace_search.py` prioritizes petfish-market source. petfish-market adds `registry/official/` with 9 official pack entries and `index.json` v2.

### v1.3 — Module Decomposition: Companion + Toolchain Split

> Note: v1.3.0 was never tagged or released as a separate version. Versioning went v1.1.0 → v1.4.0, and the work described below shipped as part of v1.4.0.

- **v1.3.0**: Extract 8 toolchain skills from `companion` into new `toolchain` pack (`petfish-toolchain-skill`); rename `petfish-companion` → `fish-brain` (鱼伴) and `marketplace-connector` → `fish-market` (鱼市); `companion` pack now ships 2 core skills only; total packs 12 → 13, total skills unchanged at 96.

### v0.11 — Companion Gateway Enhancement: Proactive Intelligence

- **v0.11.7**: Documentation catchup — companion-gateway docs (EN+ZH), README, website updated to reflect 6-step Gateway flow; Token Cost Engineering blog post published.
- **v0.11.6**: Companion Gateway 6-step implementation complete — all six steps (Mode Read, Topic Check, Failure Signal Detection, Skill Sense, Anti-Sycophancy Check, Proceed) integrated and operational.
- **v0.11.5**: Rigor threshold refinement — only Momus plan+review for 3+ step or 3+ file tasks; simpler tasks get assumption-stating and post-verification without formal plan files.
- **v0.11.4**: Anti-Sycophancy Check (Step 2.5) — rubric-first evaluation, mandatory counter-argument search before agreeing; proactivity level linked to Rigor mode (off=explicit only, on=implicit+assertions).
- **v0.11.3**: Rigor Mode — `rigor: true` in project-mode.yaml adds plan-then-review discipline: formal plan files for complex tasks, Momus review before implementation, explicit assumption-stating. Forced on when `depth: thorough`.
- **v0.11.2**: Project Mode (Step 0) — `depth` (urgent/balanced/thorough) and `rigor` (on/off) axes in `.opencode/project-mode.yaml`; session-only verbal overrides without file writes.
- **v0.11.1**: Failure Signal Detection (Step 1.5) — scan previous assistant turn for known failure patterns (PDF/deploy/test/research/context), recommend matching pack if uninstalled. Implemented via `catalog_query.py --check-failures`.
- **v0.11.0**: Gateway expansion from 3 steps to 6 steps — add Mode Read, Failure Signal Detection, and Anti-Sycophancy Check to the always-on Companion Gateway flow.

### v0.10 — Research Pack Expansion: 7 Domains

- **v0.10.10**: Auto-update capability — `check_installed.py --check-updates` queries GitHub latest release and compares installed pack versions; `catalog_query.py --upgrade` shows OS-appropriate upgrade command; Companion Gateway now checks for updates on session start; `/petfish upgrade` command added. Also fixes missing `research` alias in `KNOWN_PACKS`.
- **v0.10.9**: Systemic trigger keyword coverage fix — align all skill descriptions with body trigger words across all 11 packs (~74 skills updated); add `check_trigger_coverage()` lint rule to `lint_skill.py`; integrate trigger-coverage into `run_gate.py` decision logic; add Description-Body alignment discipline to root AGENTS.md; expand research triggers in `catalog_query.py`. Closes #91, #89, #88.
- **v0.10.7–v0.10.8**: Fix research pack integration — complete 9-touchpoint checklist for research pack (remote installer, companion catalog, README, docs, website). Crystallize "one audit, one fix" development lesson.
- **v0.10.6**: Fix 4 backlog issues — replace duplicate QA script with qa_scan.py (#80), add `--target` to suggest for fixture isolation (#73), document JSONL/Markdown design and improve research pack UX (#79), add hybrid semantic+keyword trigger scoring with `--semantic` flag (#77). Closes #80, #73, #79, #77.
- **v0.10.5**: Adapter skills — 4 lightweight domain adapters (travel-adapter, conference-adapter, training-event-adapter, content-selection-adapter) that enhance main research chains with domain-specific fields and checklists. Trigger evals, smoke test coverage. Pack now has 50 skills.
- **v0.10.4**: Risk-procurement and experience-event research domains — 11 new skills (risk-research-brief, vendor-source-diligence, security-risk-review, compliance-check, tco-operational-risk, adoption-recommendation, experience-brief-framer, venue-destination-research, schedule-itinerary-planner, logistics-risk-planner, event-runbook-writer), trigger evals, smoke test coverage. Pack now has 46 skills.
- **v0.10.3**: Learning and decision research domains — 7 new skills (learning-goal-framer, learning-resource-discovery, learning-path-designer, decision-brief-framer, decision-criteria-builder, option-comparison-matrix, decision-recommendation), trigger evals, smoke test coverage. Pack now has 35 skills.
- **v0.10.2**: Planning research domain — 6 new skills (environment-scanner, stakeholder-analyst, scenario-planner, policy-researcher, technology-assessor, roadmap-developer), trigger evals, smoke test coverage. Pack now has 28 skills.
- **v0.10.1**: SKILL_builder eradication — 10 stale refs fixed across 6 files; catalog_query.py fallback now returns actual counts. Closes #87, #86.
- **v0.10.0**: Product research domain — 5 new skills (user-research, competitor-analysis, opportunity-mapper, validation-planner, decision-brief), trigger evals, smoke test coverage. Pack now has 22 skills.

### v0.9 — Research Skill Pack

- **v0.9.6**: Fix smoke fixture missing adr/ directory (#85); fix trigger eval runner to glob all evals/trigger/*.json (#84).
- **v0.9.5**: Fix SKILL.md schema mismatches in 4 research skills (#83, #82, #78); fix repo_inventory.py node_modules inclusion (#81); fix all 4 installers writing zeroed skill/command/agent counts (#71). Closes 5 issues.
- **v0.9.4**: Research pack scientific domain — 7 new skills (citation-auditor, literature-review, gap-finder, methodology-designer, experiment-planner, paper-writer, review-rebuttal), trigger evals, smoke test coverage. Pack now has 17 skills.
- **v0.9.3**: Research pack installable — pack-manifest, installer registration, companion catalog integration, README and CHANGELOG updates.
- **v0.9.2**: Research pack QA infrastructure — seeded fixtures, E2E smoke tests (15 pytest), trigger-eval harness, local smoke runner, CI gates. Closes #74, #75, #76.
- **v0.9.1**: Research alias added to all 4 installers and companion catalog.
- **v0.9.0**: Research skill pack MVP — 10 core skills, 7 JSON schemas, 9 Python scripts, pack infrastructure.

### v0.8 — Multi-Platform & Agent Discipline

- **v0.8.1**: Universal agent principles (cross-repo protection, network retry); complete ops AGENTS.md template (11 sections); code profile experience crystallization (Development Gotchas, Architecture Decisions); deployment-executor references for private repo access and local patch management. Closes #66, #67, #68, #69.
- **v0.8.0**: Multi-platform instruction file generation (#63) — `detect_all_platforms()`, content condensation for token-limited platforms, Claude Code hook scripts, uv-first Python policy enforced across project.

### v0.7 — Stability & Pack Versioning

- **v0.7.2**: Fix #57 root cause (`grep -qF` replacing `echo | grep`); fix #65 (8 missing QA bilingual terms in topic_detector.py).
- **v0.7.1**: Fix #57 legacy name awareness in merge_agents_md; bump fish-trail and petfish-companion-skill to 1.0.0 (#64); fix corrupted AGENTS.md markers; update all 4 installer scripts.

### v0.6 — Companion Narrative

- **v0.6.4**: Bilingual website and docs; archive outdated v0.2 docs.
- **v0.6.3**: Companion narrative rebrand; fix #57 `--force` upgrade bug.
- **v0.6.2**: Fix companion pack skill sensing, installer dedup, catalog fallback, and universal platform detection.
- **v0.6.1**: Fix `topic_graph` persistence, schema alignment, and intent-aware skill sensing.
- **v0.6.0**: Companion Gateway with always-on topic check, 3-tier skill sense, and debug mode.

### v0.5 — Fish Trail and Repo Rename

- **v0.5.4**: Fix missing `version` field in `topic_graph` and stale detection in `topic_report`.
- **v0.5.3**: Add the agent upgrade guide and web upgrade prompt.
- **v0.5.2**: Add the v0.4.x → v0.5.x upgrade guide.
- **v0.5.1**: Pre-release documentation and test suite updates.
- **v0.5.0**: Rename `SKILL_builder` to `petfish.ai`; rename the context router pack to `fish-trail`; add 31 MCP tools, installer aliases, state directory migration, and topic routing scripts.

### v0.4 — Context Router and Session Management

- **v0.4.0**: Add the context router pack with topic detection, contamination scoring, context isolation, and 18 MCP tools.
- **v0.4.5–v0.4.9**: Fix MCP schema issues, platform-specific restart hints, CJK detection, and trigger evaluation.
- **v0.4.10**: Add topic-aware session management with 10 new MCP tools, cross-session resume, boundary policy, activity query, agent attribution, and topic recommendations.
- **v0.4.11–v0.4.12**: Fix install guidance, trigger extraction scope, and `deploy_dirs` false positives.

### v0.3 — Quality and Platform Hardening

- Anti-sycophancy calibration pack.
- Style v4 AI slop detection.
- Release discipline with auto-resolved latest release tags.
- UTF-8 fixes for PowerShell.
- Comma-separated multi-pack install.

### v0.2 — Skill Lifecycle Management

- **Phase 1**: 8-platform adapter and companion skill with sensing, equip, and governance capabilities.
- **Phase 2**: Marketplace search, skill authoring, and quality linting.
- **Phase 3**: Repo mining, security audit, and publish quality gate.
- **Phase 4**: Description optimization, trigger evaluation, and usage tracking.

### v0.1 — Skill Installer

- Multi-pack installer with remote install support.
- 7 skill packs: `course`, `deploy`, `testdocs`, `petfish`, `ppt`, `init`, and `companion`.

---

## License

Apache-2.0 — see [LICENSE](LICENSE).

The names **胖鱼**, **PEtFiSh**, **petfish**, **petfish.ai**, and the PEtFiSh logo are trademarks not covered by the license. See [TRADEMARKS.md](TRADEMARKS.md).

---

PEtFiSh — your AI companion in every interaction.
