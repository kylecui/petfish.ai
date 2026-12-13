/**
 * governance — V1 orchestrator policy and stable charter injection.
 *
 * Default ON. Only orchestrator agents are scoped by write/bash/read policy.
 * output.system is shared: push only, never rebind (v3.4.8 P0 discipline).
 */

import type { Plugin } from "@opencode-ai/plugin"
import { CHARTER } from "./lib/charter"
import { loadProjectConfig, type ProjectConfig } from "./lib/config"
import { checkPolicy, isReadTool } from "./lib/policy"
import { buildRoutingHint } from "./lib/routing"
import { writeHeartbeat } from "./lib/runtime"
import { getSession, resetTurn } from "./lib/store"
import { injectBlock } from "./lib/inject"

interface GovernanceOptions {
  enabled?: boolean
}

// Idempotent injection slots (D57): strip the previous marked block, then
// append the current one. Markers cannot occur in user text.
const CHARTER_START = "<!-- petfish-plugin:governance-charter:start -->"
const CHARTER_END = "<!-- petfish-plugin:governance-charter:end -->"
const ROUTING_START = "<!-- petfish-plugin:governance-routing:start -->"
const ROUTING_END = "<!-- petfish-plugin:governance-routing:end -->"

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

const plugin: Plugin = async ({ directory }, options) => {
  const opts = (options ?? {}) as GovernanceOptions
  if (opts.enabled === false) return { name: "governance" }

  // Note: intentionally NO recursive `opencode --version` spawn at startup —
  // spawning opencode inside opencode's own boot is a crash risk (bun panic).
  // Runtime version detection lives in scripts/env_switch.py instead.
  await writeHeartbeat(directory, {
    runtime: "v1",
    adapters: [
      "chat.params",
      "chat.message",
      "experimental.chat.system.transform",
      "tool.execute.before",
    ],
  })

  return {
    name: "governance",

    // Observe only. No model parameter is modified by this plugin.
    "chat.params": async (input, _output) => {
      try {
        getSession(input.sessionID).agent = input.agent
      } catch {
        // Observation must never affect the request.
      }
    },

    "chat.message": async (input, _output) => {
      try {
        const state = resetTurn(input.sessionID, input.messageID ?? "")
        if (input.agent) state.agent = input.agent
      } catch {
        // Per-turn budget reset is best-effort.
      }
    },

    "experimental.chat.system.transform": async (input, output) => {
      try {
        const config = await loadProjectConfig(directory)
        if (config.orchestrator_guard === "off") return
        const sessionID = input.sessionID ?? ""
        const runtimeAgent = (input as { agent?: string }).agent
        const state = getSession(sessionID)
        if (runtimeAgent) state.agent = runtimeAgent
        if (!isOrchestrator(state.agent, config)) return

        // Deterministic order: byte-stable charter, then mode routing hint.
        injectBlock(output.system, CHARTER_START, CHARTER_END, CHARTER)

        const routingHint = buildRoutingHint({ depth: config.depth, rigor: config.rigor })
        injectBlock(output.system, ROUTING_START, ROUTING_END, routingHint)
      } catch {
        // Graceful degradation — never break the session.
      }
    },

    "tool.execute.before": async (input, output) => {
      let intentionalBlock: Error | null = null
      try {
        const config = await loadProjectConfig(directory)
        if (config.orchestrator_guard === "off") return

        const state = getSession(input.sessionID)
        const runtimeAgent = (input as { agent?: string }).agent
        if (runtimeAgent) state.agent = runtimeAgent
        if (!isOrchestrator(state.agent, config)) return

        const rawArgs: unknown = output.args
        const args =
          rawArgs && typeof rawArgs === "object"
            ? (rawArgs as Record<string, unknown>)
            : {}
        // Pass the NORMALIZED identity: checkPolicy performs its own raw role
        // comparison, so the raw slug (zero-width prefix + variant suffix)
        // would silently miss the orchestrator list and fail open.
        const decision = checkPolicy(normalizeAgentName(state.agent), input.tool, args, {
          readCount: state.readCount,
          maxOrchestratorReads: config.max_orchestrator_reads,
          orchestratorAgents: config.orchestrator_agents,
          projectRoot: directory,
        })

        if (decision.allowed) {
          if (isReadTool(input.tool)) state.readCount += 1
          return
        }

        const message = delegationMessage(decision.reason)
        if (config.orchestrator_guard === "strict") {
          intentionalBlock = new Error(message)
        } else {
          // warn mode detects the same violation but always permits execution.
          console.warn(message)
          if (isReadTool(input.tool)) state.readCount += 1
        }
      } catch {
        // Operational failures fail open; intentional policy throws happen below.
      }

      if (intentionalBlock) throw intentionalBlock
    },
  }
}

export default plugin
