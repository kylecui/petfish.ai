/**
 * epistemic — opt-in V1 provenance, thrashing escalation, and guarded reset.
 *
 * Default OFF: .opencode/project-mode.yaml must set epistemic.enabled: true.
 * Every live-message mutation fails closed to an unmodified message stream.
 */

import type { Plugin } from "@opencode-ai/plugin"
import { appendFile, mkdir } from "node:fs/promises"
import { join } from "node:path"
import { loadProjectConfig, type EpistemicProjectConfig } from "./lib/config"
import { classifyMessage } from "./lib/provenance"
import { buildEscalationHint } from "./lib/routing"
import {
  computeReset,
  recordsFromMessages,
  register,
  validateResetApplication,
  type PluginMessageLike,
  type ProvenanceRecord,
} from "./lib/strata"
import { getSession, resetTurn } from "./lib/store"
import {
  configureThresholds,
  evaluate,
  markReset,
  update,
} from "./lib/thrash"
import { injectBlock } from "./lib/inject"

// Idempotent injection slot (P6): strip the previous marked escalation block,
// then append the current one. Markers cannot occur in user text.
const EPISTEMIC_START = "<!-- petfish-plugin:epistemic:start -->"
const EPISTEMIC_END = "<!-- petfish-plugin:epistemic:end -->"

async function appendJSONLine(directory: string, filename: string, entry: Record<string, unknown>): Promise<void> {
  try {
    const stateDir = join(directory, ".petfish", "gateway")
    await mkdir(stateDir, { recursive: true })
    await appendFile(join(stateDir, filename), `${JSON.stringify(entry)}\n`, "utf-8")
  } catch {
    // Filesystem telemetry is always best-effort.
  }
}

function filesFromArgs(args: Record<string, unknown>): string[] {
  const files: string[] = []
  const add = (value: unknown): void => {
    if (typeof value === "string") files.push(value)
    else if (Array.isArray(value)) value.forEach(add)
  }
  for (const key of ["filePath", "file_path", "path", "files"]) add(args[key])
  return [...new Set(files)]
}

function lineLength(value: unknown): number {
  if (typeof value === "number" && Number.isFinite(value) && value > 0) return value
  if (typeof value !== "string" || value.length === 0) return 0
  return value.split(/\r?\n/).length
}

function lengthsFromArgs(args: Record<string, unknown>): { oldLen: number; newLen: number } {
  let oldLen = 0
  let newLen = 0
  const pairs: Array<[string, string]> = [
    ["oldString", "newString"],
    ["old_string", "new_string"],
    ["oldText", "newText"],
    ["old", "new"],
  ]
  for (const [oldKey, newKey] of pairs) {
    oldLen = Math.max(oldLen, lineLength(args[oldKey]))
    newLen = Math.max(newLen, lineLength(args[newKey]))
  }
  const edits = args.edits
  if (Array.isArray(edits)) {
    for (const edit of edits) {
      if (!edit || typeof edit !== "object") continue
      const lengths = lengthsFromArgs(edit as Record<string, unknown>)
      oldLen += lengths.oldLen
      newLen += lengths.newLen
    }
  }
  return { oldLen, newLen }
}

function toolSucceeded(output: { output: string; metadata: unknown }): boolean {
  const possibleError = (output as { error?: unknown }).error
  if (possibleError !== undefined && possibleError !== null) return false
  if (!output.metadata || typeof output.metadata !== "object") return true
  const metadata = output.metadata as Record<string, unknown>
  if (metadata.ok === false || metadata.error !== undefined) return false
  const exitCode = metadata.exitCode ?? metadata.exit_code
  return !(typeof exitCode === "number" && exitCode !== 0)
}

function collectL5Marks(value: unknown, marks: Set<string>, depth = 0): void {
  if (depth > 7 || value === null || value === undefined) return
  if (typeof value === "string") {
    const text = value.trim()
    if (!text) return
    if (text.startsWith("{") || text.startsWith("[") || text.startsWith('"')) {
      try {
        collectL5Marks(JSON.parse(text), marks, depth + 1)
        return
      } catch {
        return
      }
    }
    if (!/\s/.test(text) && text.length <= 512) marks.add(text)
    return
  }
  if (Array.isArray(value)) {
    for (const entry of value) collectL5Marks(entry, marks, depth + 1)
    return
  }
  if (typeof value !== "object") return

  const record = value as Record<string, unknown>
  for (const key of ["recordID", "recordId", "messageID", "messageId", "groupID", "groupId", "callID", "callId", "id"]) {
    const id = record[key]
    if (typeof id === "string" && id) marks.add(id)
  }
  for (const key of ["marks", "l5", "records", "result", "content", "data", "text"]) {
    if (record[key] !== undefined) collectL5Marks(record[key], marks, depth + 1)
  }
}

async function queryRemoteL5(config: EpistemicProjectConfig): Promise<Set<string>> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), config.mcp_timeout_ms)
  try {
    const response = await fetch(config.mcp_url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        method: "tools/call",
        params: { name: "query_l5" },
      }),
      signal: controller.signal,
    })
    if (!response.ok) throw new Error(`MCP HTTP ${response.status}`)
    const payload = await response.json() as unknown
    if (payload && typeof payload === "object" && (payload as Record<string, unknown>).error) {
      throw new Error("MCP JSON-RPC error")
    }
    const marks = new Set<string>()
    collectL5Marks(payload, marks)
    return marks
  } finally {
    clearTimeout(timer)
  }
}

function dropMessageIndexes(
  records: ProvenanceRecord[],
  drop: ProvenanceRecord[],
): { indexes: Set<number>; reason: string } {
  const dropping = new Set(drop)
  const indexes = new Set<number>()
  for (const record of drop) {
    if (typeof record.messageIndex !== "number") {
      return { indexes: new Set<number>(), reason: `drop record ${record.id} has no message index` }
    }
    indexes.add(record.messageIndex)
  }
  for (const record of records) {
    if (typeof record.messageIndex !== "number" || !indexes.has(record.messageIndex)) continue
    if (!dropping.has(record)) return { indexes: new Set<number>(), reason: "partial message drop refused" }
  }
  return { indexes, reason: "ok" }
}

const plugin: Plugin = async ({ directory }) => {
  const initialConfig = await loadProjectConfig(directory)
  if (!initialConfig.epistemic.enabled) return { name: "epistemic" }

  let lastSessionID = ""

  return {
    name: "epistemic",

    "chat.message": async (input, _output) => {
      try {
        lastSessionID = input.sessionID
        // resetTurn uses messageID as an idempotency key when governance is also on.
        resetTurn(input.sessionID, input.messageID ?? "")
      } catch {
        // Turn accounting is non-critical.
      }
    },

    "tool.execute.after": async (input, output) => {
      try {
        const config = await loadProjectConfig(directory)
        if (!config.epistemic.enabled) return
        lastSessionID = input.sessionID
        configureThresholds(input.sessionID, {
          theta_f: config.thrashing.theta_f,
          theta_d: config.thrashing.theta_d,
          theta_r: config.thrashing.theta_r,
          warmupTurns: config.thrashing.warmup_turns,
          maxResets: config.thrashing.max_resets,
        })

        const args = input.args && typeof input.args === "object"
          ? input.args as Record<string, unknown>
          : {}
        const ok = toolSucceeded(output)
        const files = filesFromArgs(args)
        const lengths = lengthsFromArgs(args)
        const command = typeof args.command === "string" ? args.command : undefined
        const counters = update(input.sessionID, {
          tool: input.tool,
          ok,
          files,
          oldLen: lengths.oldLen,
          newLen: lengths.newLen,
          command,
        })

        const observation = typeof output.output === "string" ? output.output.slice(0, 4000) : ""
        const part = {
          type: "tool_result",
          tool_use_id: input.callID,
          name: input.tool,
          content: observation,
        }
        const stratum = classifyMessage("tool", part)
        const record: ProvenanceRecord = {
          id: `tool:${input.callID}`,
          role: "tool",
          part,
          stratum,
          messageID: `tool:${input.callID}`,
        }
        register(input.sessionID, record)

        const state = getSession(input.sessionID)
        const turn = Math.max(1, state.turnCount)
        const escalation = evaluate(input.sessionID, turn)
        if (escalation.escalate) {
          state.pendingEscalation = { turn, reasons: escalation.reasons }
        }

        const entry = {
          ts: new Date().toISOString(),
          sessionID: input.sessionID,
          tool: input.tool,
          ok,
          strata: stratum,
          f: counters.f,
          d: counters.d,
          r: counters.r,
        }
        void appendJSONLine(directory, "strata.jsonl", entry)
      } catch {
        // Observation and thrashing updates must never break tool execution.
      }
    },

    "experimental.chat.system.transform": async (input, output) => {
      try {
        const config = await loadProjectConfig(directory)
        if (!config.epistemic.enabled) return
        const sessionID = input.sessionID ?? lastSessionID
        const state = getSession(sessionID)
        const pending = state.pendingEscalation
        if (!pending) return
        const hint = buildEscalationHint(pending.reasons)
        injectBlock(output.system, EPISTEMIC_START, EPISTEMIC_END, hint)
        state.pendingEscalation = null
      } catch {
        // Escalation text is advisory; injection failures are non-fatal.
      }
    },

    "experimental.chat.messages.transform": async (input, output) => {
      const sessionID = (input as { sessionID?: string }).sessionID ?? lastSessionID
      try {
        const config = await loadProjectConfig(directory)
        if (!config.epistemic.enabled || !config.epistemic.enforce_reset) return

        const state = getSession(sessionID)
        const turn = Math.max(1, state.turnCount)
        const escalation = evaluate(sessionID, turn)
        if (!escalation.escalate) return
        state.pendingEscalation = { turn, reasons: escalation.reasons }
        state.counters.resetAttempts += 1

        let l5Marks = new Set<string>()
        let remoteStatus = "local-only"
        try {
          l5Marks = await queryRemoteL5(config.epistemic)
          remoteStatus = "merged"
        } catch {
          // Slow-path failure degrades to explicit local markers only.
          remoteStatus = "degraded-local-only"
        }

        const messages = output.messages as unknown as PluginMessageLike[]
        const records = recordsFromMessages(messages, l5Marks)
        const plan = computeReset(records)
        const baseLog: Record<string, unknown> = {
          ts: new Date().toISOString(),
          sessionID,
          turn,
          reasons: escalation.reasons,
          f: state.thrash.f,
          d: state.thrash.d,
          r: state.thrash.r,
          remote: remoteStatus,
          records: records.length,
        }

        if (plan.plan === "noop") {
          await appendJSONLine(directory, "reset-log.jsonl", {
            ...baseLog,
            decision: "noop",
            reason: plan.reason,
          })
          return
        }

        const applicationCheck = validateResetApplication(records, plan)
        const messageSelection = dropMessageIndexes(records, plan.drop)
        if (!applicationCheck.ok || messageSelection.reason !== "ok") {
          await appendJSONLine(directory, "reset-log.jsonl", {
            ...baseLog,
            decision: "noop",
            reason: !applicationCheck.ok ? applicationCheck.reason : messageSelection.reason,
          })
          return
        }
        if (messageSelection.indexes.size === 0) {
          await appendJSONLine(directory, "reset-log.jsonl", {
            ...baseLog,
            decision: "noop",
            reason: "no fully drop-eligible closed groups",
          })
          return
        }

        const filtered = messages.filter((_message, index) => !messageSelection.indexes.has(index))
        if (filtered.length >= messages.length) {
          await appendJSONLine(directory, "reset-log.jsonl", {
            ...baseLog,
            decision: "noop",
            reason: "reset would not reduce messages",
          })
          return
        }

        // Single guarded mutation after all invariant checks. Splice preserves
        // the shared array identity used by OpenCode and other plugins.
        output.messages.splice(0, output.messages.length, ...filtered)
        markReset(sessionID, turn)
        await appendJSONLine(directory, "reset-log.jsonl", {
          ...baseLog,
          decision: "applied",
          kept: plan.keep.length,
          dropped: plan.drop.length,
          deferred: plan.deferred.length,
          messagesBefore: filtered.length + messageSelection.indexes.size,
          messagesAfter: filtered.length,
        })
      } catch (error) {
        await appendJSONLine(directory, "reset-log.jsonl", {
          ts: new Date().toISOString(),
          sessionID,
          decision: "noop",
          reason: `reset failed closed: ${String(error)}`,
        })
      }
    },
  }
}

export default plugin
