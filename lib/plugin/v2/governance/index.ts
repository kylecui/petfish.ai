/**
 * governance — OpenCode v2 adapter.
 *
 * Behavioural mirror of `lib/plugin/governance.ts` (v1 @ bd0fc6a, 159 lines,
 * WITHOUT the uncommitted env-guard WIP): orchestrator policy + stable charter
 * injection. Default ON; only orchestrator agents are scoped by write/bash/read
 * policy.
 *
 * Hooks:
 *   session.prompt   — per-turn budget reset.
 *   session.context  — charter + routing hint for orchestrator agents.
 *   tool.execute.before — write/bash/read policy; strict mode throws,
 *                      warn mode permits + logs, off mode permits.
 *
 * v2 differences from v1 are hook plumbing only:
 *   - `setup(ctx)`; directory from `ctx.location`; options from `ctx.options`.
 *   - native `ev.agent` / `ev.tool` / `ev.input` / `ev.sessionID`.
 *   - `ev.system` mutated in place; never rebound.
 *   - heartbeat records `runtime: "v2"`.
 *
 * Role resolution fails closed to delegate: a missing/unknown agent never
 * matches the orchestrator list, so policy does not restrict it.
 *
 * No runtime import of `@opencode/plugin`.
 */

import {
  injectSystemBlockV2,
  type V2Context,
  type V2SessionContext,
  type V2SessionPrompt,
  type V2ToolExecuteBefore,
} from "../../lib/v2-helpers"
import { CHARTER } from "../../lib/charter"
import { loadProjectConfig, type ProjectConfig } from "../../lib/config"
import { checkPolicy, isReadTool } from "../../lib/policy"
import { buildRoutingHint } from "../../lib/routing"
import { writeHeartbeat } from "../../lib/runtime"
import { getSession, resetTurn } from "../../lib/store"

interface GovernanceOptions {
  enabled?: boolean
}

const CHARTER_BLOCK = "governance-charter"
const ROUTING_BLOCK = "governance-routing"

/**
 * Normalize an agent slug for role matching. OmO names primary agents in the
 * form "Sisyphus - Ultraworker" and may prefix invisible format characters
 * (zero-width space U+200B observed in runtime logs). Strip those, take the
 * segment before " - ", then compare. Compound slugs without the separator
 * (e.g. "sisyphus-junior") are preserved so executor variants never match an
 * orchestrator role.
 */
function normalizeAgentName(agent: string): string {
  const stripped = agent.replace(/\u200B|\u200C|\u200D|\uFEFF|\u2060/g, "")
  const normalized = stripped.toLowerCase().trim()
  const separator = normalized.indexOf(" - ")
  return separator > 0 ? normalized.slice(0, separator).trim() : normalized
}

function isOrchestrator(agent: string | undefined, config: ProjectConfig): boolean {
  if (!agent) return false
  const normalized = normalizeAgentName(agent)
  return config.orchestrator_agents.some((name) => name.toLowerCase() === normalized)
}

function delegationMessage(reason: string): string {
  return `[petfish-governance] ${reason}. Delegate via task(subagent_type="explore") for reads or an authorized implementation subagent for writes; never work around the guard.`
}

export default {
  id: "petfish-governance",

  async setup(ctx: V2Context): Promise<void> {
    const directory = ctx.location?.directory || process.cwd()
    const opts = (ctx.options ?? {}) as GovernanceOptions
    if (opts.enabled === false) return

    // Note: intentionally NO recursive `opencode --version` spawn at startup —
    // spawning opencode inside opencode's own boot is a crash risk.
    await writeHeartbeat(directory, {
      runtime: "v2",
      adapters: ["session.prompt", "session.context", "tool.execute.before"],
    })

    // Per-turn budget reset.
    await ctx.session.hook("prompt", (ev: V2SessionPrompt): void => {
      try {
        resetTurn(ev.sessionID, ev.messageID ?? "")
      } catch {
        // Per-turn budget reset is best-effort.
      }
    })

    // Charter + routing hint for orchestrator agents only.
    await ctx.session.hook("context", async (ev: V2SessionContext): Promise<void> => {
      try {
        const config = await loadProjectConfig(directory)
        if (config.orchestrator_guard === "off") return

        const state = getSession(ev.sessionID)
        const runtimeAgent = ev.agent
        if (runtimeAgent) state.agent = runtimeAgent
        // Fail closed to delegate: missing/unknown agent never matches.
        if (!isOrchestrator(state.agent, config)) return

        // Deterministic order: byte-stable charter, then mode routing hint.
        injectSystemBlockV2(ev.system, CHARTER_BLOCK, CHARTER)

        const routingHint = buildRoutingHint({ depth: config.depth, rigor: config.rigor })
        injectSystemBlockV2(ev.system, ROUTING_BLOCK, routingHint)
      } catch {
        // Graceful degradation — never break the session.
      }
    })

    // Write/bash/read policy for orchestrator agents.
    await ctx.tool.hook("execute.before", async (ev: V2ToolExecuteBefore): Promise<void> => {
      let intentionalBlock: Error | null = null
      try {
        const config = await loadProjectConfig(directory)
        if (config.orchestrator_guard === "off") return

        const state = getSession(ev.sessionID)
        const runtimeAgent = ev.agent
        if (runtimeAgent) state.agent = runtimeAgent
        // Fail closed to delegate: missing/unknown agent never matches.
        if (!isOrchestrator(state.agent, config)) return

        const rawArgs: unknown = ev.input
        const args =
          rawArgs && typeof rawArgs === "object" ? (rawArgs as Record<string, unknown>) : {}
        // Pass the NORMALIZED identity: checkPolicy performs its own raw role
        // comparison, so the raw slug (zero-width prefix + variant suffix)
        // would silently miss the orchestrator list and fail open.
        const decision = checkPolicy(normalizeAgentName(state.agent), ev.tool, args, {
          readCount: state.readCount,
          maxOrchestratorReads: config.max_orchestrator_reads,
          orchestratorAgents: config.orchestrator_agents,
          projectRoot: directory,
        })

        if (decision.allowed) {
          if (isReadTool(ev.tool)) state.readCount += 1
          return
        }

        const message = delegationMessage(decision.reason)
        if (config.orchestrator_guard === "strict") {
          intentionalBlock = new Error(message)
        } else {
          // warn mode detects the same violation but always permits execution.
          console.warn(message)
          if (isReadTool(ev.tool)) state.readCount += 1
        }
      } catch {
        // Operational failures fail open; intentional policy throws happen below.
      }

      if (intentionalBlock) throw intentionalBlock
    })
  },
}
