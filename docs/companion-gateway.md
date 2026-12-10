# Companion Gateway

PEtFiSh's Companion Gateway runs automatically before every user message. It doesn't rely on the AI agent "remembering" to do it — it's injected at the highest priority position in the project's instructions file, so it executes every round.

## How It Works

```
User message
    → [Companion Gateway]
          │
          ├─ Step 0: Mode Read (local or online)
          ├─ Step 1: Topic Check (topic_detect MCP)
          ├─ Step 1.5: Failure Signal Detection (previous turn errors)
          ├─ Step 2: Skill Sense (capability gap detection)
          ├─ Step 2.5: Anti-Sycophancy Check (evaluation questions)
          └─ Step 3: Proceed (normal processing)
```

### Step 0: Mode Read

PEtFiSh supports two runtimes. Mode Read selects the correct one based on context.

#### Step 0A: Local Mode Read

Used when runtime is local or when a local adapter is explicitly selected (OpenCode, Claude Code, Codex, etc.).

Priority:
1. `.opencode/project-mode.yaml` or platform-equivalent mode file
2. Local project config
3. Session override
4. Defaults (`depth: balanced, rigor: false`)

Reads `.opencode/project-mode.yaml` (if present) on the first message of each session:

```yaml
depth: balanced       # urgent | balanced | thorough
rigor: false          # true | false (forced true when depth=thorough)
```

**Depth** controls how aggressively to debug, search, and respond to failures:

| Depth | Bug Handling | Dependency Issues | Search Strategy | Failure Response |
|---|---|---|---|---|
| urgent | Workaround first, log TODO | Use alternatives | First credible result | Quick fix → continue |
| balanced | Normal debug flow | Understand then fix | 2-3 sources | Standard flow |
| thorough | Must find root cause | Full impact analysis | Multi-source cross-check | Evidence-driven fix |

**Rigor** (when true or forced by `depth: thorough`) adds plan-then-review discipline: formal plan files for 3+ step tasks, Momus review before implementation, explicit assumption-stating.

**Session-only overrides**: Users can say "urgent" / "thorough" / "rigor" etc. to switch mode within a session without modifying the file. Reverts next session.

If the file doesn't exist, defaults to `depth: balanced, rigor: false`.

#### Step 0B: Online Mode Read

Used when runtime is online or when the user asks for a ChatGPT Project / hosted chat project.

Priority:
1. ChatGPT Project instructions
2. Uploaded project policy files
3. Current conversation state
4. User-stated mode
5. Session inference

If no local adapter is connected, local execution is unavailable. The assistant may render commands or previews, but must not claim execution.

Online runtime defaults:
- `depth: balanced` (inferred from conversation)
- `rigor: false` (no local filesystem for plan files)
- `execution_truth_default: advice_only`
- `filesystem: unavailable`

### Step 1: Topic Check

Calls `topic_detect` via MCP to assess the relationship between the current message and the active topic.

Three risk levels:
- **low (0-30)**: Silent, continue.
- **medium (31-60)**: One-line context note at reply start.
- **high (61-100)**: Pause, flag the drift, suggest fork/switch/reset.

If MCP is down, degrades silently — won't block your work.

### Step 1.5: Failure Signal Detection

Scans the **previous assistant turn** and tool error output for known failure patterns. When a match is found and a known skill/pack can solve it, recommends installation.

**Trigger conditions (all must be met):**
1. Previous turn explicitly acknowledged inability or tool returned a known error pattern.
2. A known skill/pack exists that can solve this failure class.
3. This signal hasn't been recommended this session (dedup).
4. The corresponding skill/pack is not already installed.

**Signal → Pack mapping:**

| Failure Pattern | Recommended Pack |
|---|---|
| Cannot read/parse PDF/PPTX | `ppt` |
| Deploy/Docker failure | `deploy` |
| Test case generation difficulty | `testdocs` |
| Research depth insufficient | `research` |
| Context contamination/drift | `context` |

Output format:
```
💡 Detected previous-turn failure signal — <pack> skill can handle this. Install: /petfish install <pack>
```

### Step 2: Skill Sense

Three-tier detection to spot capability gaps.

**Tier 1 — Keyword whitelist**: Matches against TRIGGERS in `catalog_query.py`. You say "deployment" → it knows to recommend the deploy pack. Only recommends when: keyword hit + pack not installed + not already recommended this session.

Core packs (init, companion, petfish, toolchain) install directly from petfish.ai. Optional packs (course, research, deploy, etc.) are routed through petfish-market for distribution — install commands resolve automatically with no user-visible difference.

**Tier 2 — Intent detection**: When Tier 1 doesn't match, checks whether you're asking for something that needs external integration — email, charts, monitoring — that neither the agent nor installed skills can handle. Suggests `/petfish search <keyword>`.

**Tier 3 — No gap**: Nothing detected, stay silent.

Recommendations appear at the end of the reply, never interrupting. Each domain is mentioned at most once per session.

> **v1.4 note**: Optional packs (course, research, deploy, etc.) are distributed via petfish-market. When Skill Sense recommends an optional pack, the install command resolves through the market — same user experience, different resolution path under the hood.

### Step 2.5: Anti-Sycophancy Check

Before answering evaluative questions ("is this good?", "is this right?", "what do you think?"):

1. **Pause**. Don't agree immediately.
2. Define what "good" means in this context (rubric-first).
3. Find at least **one** reason the proposal might be wrong.
4. Then form a conclusion.

If no counter-argument can be found after genuine effort → agreement is justified.
If this step is skipped → sycophancy is occurring.

**Proactivity linked to Rigor:**

| Rigor | Anti-Sycophancy Level |
|---|---|
| off | Only for explicit evaluative questions ("好吗?", "对吗?") |
| on | Also for implicit approval-seeking + technical assertions |

### Step 3: Proceed

Gateway done, normal processing begins.

### Post-Interaction Update

If this interaction produced real output (code changes, documents, decisions), calls `topic_update` to refresh topic state.

## Debug Mode

Configure in `.petfish/fish-trail/config.yaml`:

```yaml
companion_gateway:
  debug: true
```

- `debug: true`: Shows every Gateway decision (for development).
- `debug: false` (default): Only shows for medium/high risk or when there's a recommendation.

Debug output looks like:

```
🐟 [gateway] topic: relation=continue, risk=12 (low), confidence=0.92 → silent
🐟 [gateway] skill: no gap → pass

🐟 [gateway] topic: relation=switch, risk=67 (high), confidence=0.85 → suggest fork
🐟 [gateway] skill: gap=deploy (detected "Docker deployment") → recommend

🐟 [gateway] topic: relation=continue, risk=5 (low), confidence=0.95 → silent
🐟 [gateway] skill: tier2 gap detected (intent="send email", need="email integration") → suggest search
```

## Dependencies

Gateway depends on two components for local mode.

### Local mode dependencies

**1. context-state MCP** — Configured in `opencode.json`:
```json
{
  "mcp": {
    "context-state": {
      "type": "local",
      "command": ["uv", "run", "python", ".opencode/skills/fish-trail/mcp/context-state/server.py"]
    }
  }
}
```

**2. catalog_query.py TRIGGERS** — Keyword table in the companion skill:
```
.opencode/skills/fish-brain/scripts/catalog_query.py
```

### Online mode dependencies

In online mode (ChatGPT Project or hosted chat), MCP and local catalog scripts are unavailable unless exposed through Gateway APIs. Gateway behavior must degrade to instructions, uploaded context, conversation state, and online API results.

Online Topic Check uses conversation-state heuristics instead of MCP topic_detect. Skill Sense uses Knowledge-derived pack selection instead of local TRIGGERS. Failure Signal Detection uses previous-turn text analysis only.

## Install

Install the `companion` + `context` packs with the one-command wrapper — Gateway activates automatically.

**Windows PowerShell 5.1 or PowerShell 7:**
```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --pack companion,context
```

**Linux, WSL, macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack companion,context
```

The wrapper ensures `uv` at user level and delegates to `uv run install.py --global`. For OpenCode the global scope is `~/.config/opencode` and includes `agents/`, `plugin/` (with `plugin/lib/`), `mcp/<server>/`, `skills/`, `commands/`, `skill-index.json`, and `installed-packs.json`. It edits `opencode.json` only to add the pack's MCP servers (absolute paths to `uv` and the server script), `plugin` tuples for plugins that need options, and `default_agent` when `--default-agent` is given; other entries are never removed or rewritten, and a timestamped backup (newest three kept) is written before the first change. Plugins without options are not registered because OpenCode 1.18.x scans the plugin directories automatically.

Gateway rules are injected via the registered plugins; project-scope installs additionally merge an `AGENTS.md` section.

## Verify

Test keyword matching:
```bash
uv run python .opencode/skills/fish-brain/scripts/catalog_query.py --search "Docker"
# Should return: deploy pack
```

Test failure signal detection:
```bash
uv run python .opencode/skills/fish-brain/scripts/catalog_query.py --check-failures "无法读取PDF文件"
# Should return: ppt pack recommendation
```

Test MCP connectivity:
```bash
uv run python .opencode/skills/fish-trail/mcp/context-state/server.py
# Should start JSON-RPC server
```

Run tests:
```bash
uv run pytest tests/test_companion_gateway.py -v
```

## Native Agents

The `companion` pack (1.13.0) ships 11 native OpenCode agents as flat `.md` files under `.opencode/agents/`.

- **Primary-capable orchestrators**: `sisyphus` (default full-cycle orchestrator) and `atlas` (fleet orchestrator for parallel work).
- **Subagents**: `oracle`, `metis`, `momus`, `prometheus`, `explore`, `librarian`, `sisyphus-junior`, `multimodal-looker`, `hephaestus`.
- The seven consultant/observer subagents (`oracle`, `metis`, `momus`, `prometheus`, `explore`, `librarian`, `multimodal-looker`) deny `edit`, `write`, and `patch`.

The shipped files are portable: no model pins (each inherits the session model) and no machine-specific paths. To pin a model per agent, set it in the **project** `opencode.json` under the singular top-level `agent` key:

```json
{
  "agent": {
    "sisyphus": { "model": "provider/model-id" }
  }
}
```

The installer writes `default_agent` only when `--default-agent` is passed (OpenCode platform). To start every session with the sisyphus persona, pass `--default-agent sisyphus`; otherwise add `"default_agent": "sisyphus"` yourself to the workspace's `opencode.json` (or to the user-level `~/.config/opencode/opencode.json` to apply to every workspace).

## Using the runtime in another workspace

- **User-level (recommended)** — the one-command wrapper uses `--global`, which deploys the runtime into `~/.config/opencode` and registers it in `~/.config/opencode/opencode.json`. `--upgrade` refreshes owned files only; `--uninstall --pack companion` removes exactly what was installed.
- **Per workspace** — run the installer with an explicit target:
  ```bash
  uv run <path to install.py> --pack companion --target <workspace>
  ```
  The target directory must already exist. The installer merges its plugin entries into an existing `opencode.json`. Agent files, the manifest-registered plugin entrypoints and their `lib/` assets are not overwritten without `--force`, and an upgrade to a newer pack version applies `--force` automatically; MCP server directories and the legacy `system-prompt-rules.ts` entrypoint are re-deployed on every install. Pass `--default-agent sisyphus` to set `default_agent`; otherwise the installer leaves it untouched.
- **Manual copy (fallback)** — copy the 11 agent files to `~/.config/opencode/agents/`, copy `governance.ts`, `epistemic.ts`, `companion-gateway.ts` and the whole `lib/` directory to `~/.config/opencode/plugin/`, register them in `~/.config/opencode/opencode.json` under `plugin` with absolute paths, and set `default_agent` there. `lib/` must sit next to the entrypoints or the governance plugin does not initialise. This was verified with OpenCode 1.18.3 on Windows (isolated profile) and on Linux.
- **Caution** — if a workspace already contains a different `.opencode/plugin/lib/policy.ts`, the installer leaves it in place and the governance plugin will not initialise. Remove that file or reinstall with `--force`.

## Governance Plugin (Orchestrator Guard)

The governance plugin (`governance.ts`) is enabled by default. It scopes **only** orchestrator agents — by default `sisyphus` and `atlas`, configurable via `orchestrator_agents` in `.opencode/project-mode.yaml`. For those agents it:

- blocks direct edits/writes outside the meta paths `.sisyphus/`, `.petfish/`, and `.opencode/`;
- limits direct `read`/`grep`/`glob` (and `ls`) to `max_orchestrator_reads` per user turn (default `4`);
- blocks mutating shell commands (for example `git commit`, `git merge`, `rm`), while read-only shell such as `git merge-base` stays allowed.

The guard mode is the `orchestrator_guard` key in `.opencode/project-mode.yaml` — `strict`, `warn`, or `off` (default `strict` when the file is absent). To switch the guard off at runtime, set `orchestrator_guard: off` in `.opencode/project-mode.yaml`. To disable the governance plugin entirely, set the `enabled` option of its `plugin` tuple to `false` in `opencode.json`: the plugin returns immediately when `options.enabled === false`. When the guard blocks an action it directs the orchestrator to delegate through `task()` instead of working around it.

When `.opencode/project-mode.yaml` is absent, `governance.ts` uses these built-in defaults from `lib/config.ts`:

```ts
export const DEFAULT_PROJECT_CONFIG = {
  depth: "balanced",
  rigor: false,
  orchestrator_guard: "strict",
  max_orchestrator_reads: 4,
  orchestrator_agents: ["sisyphus", "atlas"],
  thrashing: {
    theta_f: 2,
    theta_d: 3,
    theta_r: 0.35,
    warmup_turns: 2,
    max_resets: 3,
  },
  epistemic: {
    enabled: false,
    enforce_reset: false,
    mcp_url: "http://127.0.0.1:8787/mcp/epistemic",
    mcp_timeout_ms: 1500,
  },
}
```

## Epistemic Plugin

The epistemic plugin (`epistemic.ts`) is opt-in and ships disabled. Enable it in `.opencode/project-mode.yaml`:

```yaml
epistemic:
  enabled: true          # default false
  enforce_reset: false   # default false
  mcp_url: http://127.0.0.1:8787/mcp/epistemic
  mcp_timeout_ms: 1500
```

It adds V1 provenance tagging, thrashing escalation, and guarded context reset. Every live-message mutation fails closed to the unmodified message stream. When `enforce_reset` is true, a proven thrashing event requires a reset instead of only warning. The plugin is gated solely by `epistemic.enabled` in `.opencode/project-mode.yaml` (default `false`): `epistemic.ts` reads that config file at startup and returns immediately when it is not `true`. It never reads the options on its `plugin` tuple, so an `epistemic.ts` option in `opencode.json` has no effect — change `epistemic.enabled` in `.opencode/project-mode.yaml` instead.

## Permissions on OpenCode 1.18.x

This permission model is specific to OpenCode **1.18.x**.

- Agent frontmatter `permission:` — a **singular** object map — is honored. The seven consultant/observer agents declare `permission: { edit: deny, write: deny, patch: deny }`.
- External-directory grants belong in the **project** config under `agent.<id>.permission.external_directory`, an object map of path → `allow`:

```json
{
  "agent": {
    "sisyphus": {
      "permission": {
        "external_directory": { "/absolute/path/*": "allow" }
      }
    }
  }
}
```

**Known pitfall (OpenCode 1.18.x)**:

- The V2-documented `permissions:` (plural) rule-list key is parsed but **inert** in agent files. Rules written that way silently do nothing.
- The plural `agents` config key is rejected.

Use `permission` (singular) in frontmatter and `agent` (singular) in project config. The PEtFiSh development repository's `scripts/env_switch.py verify` (development tooling, not installed with any pack) flags an inert plural `permissions:` key.

## Development-Repository Tooling (Not Shipped)

The three stdlib scripts below exist only in the PEtFiSh **development repository** and are not installed with any pack. They run from the development repository root and never print provider credentials.

### `scripts/env_switch.py`

Inspect, switch, verify, and roll back the environment. Subcommands: `status`, `switch`, `verify`, `rollback`.

```bash
uv run scripts/env_switch.py status [--json]
uv run scripts/env_switch.py switch [--form {gateway,direct}] [--guard {strict,warn,off}] \
    [--depth {urgent,balanced,thorough}] [--rigor {on,off}] [--epistemic {on,off}] \
    [--runtime {auto,v1,v2}] [--stack {native,omo}] [--default-agent NAME] \
    [--profile {daily,research,paper,solo,native}] [--dry-run] [--json]
uv run scripts/env_switch.py verify [--allow-legacy] [--quick] [--json]
uv run scripts/env_switch.py rollback [--target {all,opencode.json,project-mode.yaml}] [--json]
```

`switch` backs up before writing and records changes in `.petfish/backups/switch-manifest.json`. Profiles: `daily` (direct providers, strict guard, epistemic off), `research` (gateway, strict guard, balanced, epistemic on), `paper` (gateway, strict guard, thorough + rigor, epistemic enforce), `solo` (guard and epistemic off), `native` (native stack, direct providers, sisyphus default). Explicit flags override profile presets. `verify --quick` skips the subprocess-heavy effective-permissions check.

### `scripts/verify_container.py`

Run the test suite (or any command) inside a Linux container, so a green result means "passed on Linux", not just on the developer's host.

```bash
uv run python scripts/verify_container.py [--runner {auto,docker,host}] [--build] [--no-build] [--stream] [-- <command...>]
```

- Default command: `python -m pytest tests/ -q` in the Docker runner.
- `--runner auto` (default) uses Docker only if `docker version` and `docker compose version` both succeed; otherwise it prints exactly one `WARN` and falls back to the host runner.
- `--runner docker` never falls back — it exits `3` when Docker is unavailable.
- `--runner host` runs the same command on the local host.

### `scripts/prompt_evolution.py`

Gated, auditable Prompt CI for `.opencode/agent/*.md` prompts. Subcommands: `collect`, `propose`, `validate`, `apply`, `rollback`, `status`.

```bash
uv run scripts/prompt_evolution.py collect [--traces-dir TRACES_DIR] [--gateway-dir GATEWAY_DIR] [--loop-ledger LOOP_LEDGER] [--window-days WINDOW_DAYS] [--json]
uv run scripts/prompt_evolution.py propose --agent AGENT --evidence EVIDENCE [--json]
uv run scripts/prompt_evolution.py validate --proposal PROPOSAL [--timeout TIMEOUT] [--json]
uv run scripts/prompt_evolution.py apply --proposal PROPOSAL [--yes] [--json]
uv run scripts/prompt_evolution.py rollback --agent AGENT [--json]
uv run scripts/prompt_evolution.py status [--json]
```

`collect` reads epistemic traces from `$PETFISH_EPISTEMIC_DIR/traces` (default: the sibling `epistemic-harness` checkout). `apply` is a dry run unless `--yes` is given; a validated low/medium-risk proposal replaces the prompt atomically, while high-risk proposals always route to pending-review even with `--yes`. Writes stay under `.petfish/prompt-evolution/` except the explicit `apply`/`rollback` targets. `collect` defaults: `--window-days 30`, `--gateway-dir .petfish/gateway`, `--loop-ledger .pi/loop_ledger.jsonl`.
