/**
 * epistemic — OpenCode v2 adapter.
 *
 * Behavioural mirror of `lib/plugin/epistemic.ts` (v1 @ bd0fc6a): opt-in V1
 * provenance, thrashing escalation, and guarded reset.
 *
 * Default OFF: `.opencode/project-mode.yaml` must set `epistemic.enabled: true`
 * (read from `ctx.location.directory`). `ctx.options.enabled` is decorative,
 * exactly like the v1 tuple options; when the gate is off `setup` registers no
 * hooks and writes no files.
 *
 * v2 hook mapping:
 *   chat.message                 -> session.hook("prompt")
 *   tool.execute.after           -> tool.hook("execute.after")
 *   experimental.chat.system.transform    -> session.hook("context")
 *   experimental.chat.messages.transform  -> session.hook("context")
 *
 * v2 differences from v1 are hook plumbing only:
 *   - `setup(ctx)`; directory from `ctx.location`; no runtime import of
 *     `@opencode/plugin`.
 *   - tool args from `ev.input`; tool text from `extractToolResultText(ev, 4000)`.
 *     `status === "completed"` runs the v1 success check; `status === "error"`
 *     records `ok=false` so the thrash `f` streak advances as in v1.
 *   - `ev.messages` adapted to `PluginMessageLike` for `strata.ts`; removals go
 *     only through `applyPairSafeDropInPlace` so tool-call/tool-result pairs
 *     are never orphaned.
 *   - `ev.system` mutated in place via `injectSystemBlockV2` (D57 idempotent);
 *     never rebound.
 *
 * Every live-message mutation fails closed to an unmodified message stream.
 */

import { appendFile, mkdir } from "node:fs/promises"
import { join } from "node:path"
import { loadProjectConfig, type EpistemicProjectConfig } from "../../lib/config"
import { classifyMessage } from "../../lib/provenance"
import { buildEscalationHint } from "../../lib/routing"
import {
  computeReset,
  recordsFromMessages,
  register,
  validateResetApplication,
  type PluginMessageLike,
  type ProvenanceRecord,
} from "../../lib/strata"
import { getSession, resetTurn } from "../../lib/store"
import {
  configureThresholds,
  evaluate,
  markReset,
  update,
} from "../../lib/thrash"
import {
  applyPairSafeDropInPlace,
  extractPromptText,
  extractToolResultText,
  injectSystemBlockV2,
  toPluginMessageLike,
  type V2Context,
  type V2SessionContext,
  type V2SessionPrompt,
  type V2ToolExecuteAfter,
} from "../../lib/v2-helpers"

// Idempotent injection slot (P6), same markers as v1. `injectSystemBlockV2`
// strips the previous marked escalation element, then appends the current one.
const EPISTEMIC_BLOCK = "epistemic"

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

function toolSucceeded(ev: V2ToolExecuteAfter): boolean {
  if (ev.status !== "completed") return false
  const result = ev.result as Record<string, unknown> | undefined
  if (!result || typeof result !== "object") return true
  const possibleError = result.error
  if (possibleError !== undefined && possibleError !== null) return false
  const metadata = result.metadata
  if (!metadata || typeof metadata !== "object") return true
  const record = metadata as Record<string, unknown>
  if (record.ok === false || record.error !== undefined) return false
  const exitCode = record.exitCode ?? record.exit_code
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

export default {
  id: "petfish-epistemic",

  async setup(ctx: V2Context): Promise<void> {
    const directory = ctx.location?.directory || process.cwd()
    const initialConfig = await loadProjectConfig(directory)
    if (!initialConfig.epistemic.enabled) return

    let lastSessionID = ""

    // v1 `chat.message`: turn bookkeeping only.
    await ctx.session.hook("prompt", (ev: V2SessionPrompt): void => {
      try {
        lastSessionID = ev.sessionID
        // Prompt text is not used for turn keying; extract safely for shape parity.
        void extractPromptText(ev?.prompt as V2SessionPrompt["prompt"])
        // resetTurn uses messageID as an idempotency key when governance is also on.
        resetTurn(ev.sessionID, ev.messageID ?? "")
      } catch {
        // Turn accounting is non-critical.
      }
    })

    // v1 `tool.execute.after`: provenance record + thrash counters.
    await ctx.tool.hook("execute.after", async (ev: V2ToolExecuteAfter): Promise<void> => {
      try {
        const config = await loadProjectConfig(directory)
        if (!config.epistemic.enabled) return
        lastSessionID = ev.sessionID
        configureThresholds(ev.sessionID, {
          theta_f: config.thrashing.theta_f,
          theta_d: config.thrashing.theta_d,
          theta_r: config.thrashing.theta_r,
          warmupTurns: config.thrashing.warmup_turns,
          maxResets: config.thrashing.max_resets,
        })

        const args = ev.input && typeof ev.input === "object"
          ? ev.input as Record<string, unknown>
          : {}
        const ok = toolSucceeded(ev)
        const files = filesFromArgs(args)
        const lengths = lengthsFromArgs(args)
        const command = typeof args.command === "string" ? args.command : undefined
        const counters = update(ev.sessionID, {
          tool: ev.tool,
          ok,
          files,
          oldLen: lengths.oldLen,
          newLen: lengths.newLen,
          command,
        })

        const observation = extractToolResultText(ev, 4000)
        const part = {
          type: "tool_result",
          tool_use_id: ev.id,
          name: ev.tool,
          content: observation,
        }
        const stratum = classifyMessage("tool", part)
        const record: ProvenanceRecord = {
          id: `tool:${ev.id}`,
          role: "tool",
          part,
          stratum,
          messageID: `tool:${ev.id}`,
        }
        register(ev.sessionID, record)

        const state = getSession(ev.sessionID)
        const turn = Math.max(1, state.turnCount)
        const escalation = evaluate(ev.sessionID, turn)
        if (escalation.escalate) {
          state.pendingEscalation = { turn, reasons: escalation.reasons }
        }

        const entry = {
          ts: new Date().toISOString(),
          sessionID: ev.sessionID,
          tool: ev.tool,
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
    })

    // v1 `experimental.chat.system.transform`: advisory escalation hint.
    await ctx.session.hook("context", async (ev: V2SessionContext): Promise<void> => {
      try {
        const config = await loadProjectConfig(directory)
        if (!config.epistemic.enabled) return
        const sessionID = ev.sessionID ?? lastSessionID
        const state = getSession(sessionID)
        const pending = state.pendingEscalation
        if (!pending) return
        const hint = buildEscalationHint(pending.reasons)
        injectSystemBlockV2(ev.system, EPISTEMIC_BLOCK, hint)
        state.pendingEscalation = null
      } catch {
        // Escalation text is advisory; injection failures are non-fatal.
      }
    })

    // v1 `experimental.chat.messages.transform`: guarded compaction/reset.
    await ctx.session.hook("context", async (ev: V2SessionContext): Promise<void> => {
      const sessionID = ev.sessionID ?? lastSessionID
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

        const messages = ev.messages
        if (!Array.isArray(messages)) {
          throw new TypeError("malformed messages: expected an array")
        }
        const adapted: PluginMessageLike[] = messages.map((message) => toPluginMessageLike(message))
        const records = recordsFromMessages(adapted, l5Marks)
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

        // Only guarded removal: pair-safe drop mutates the shared array in
        // place, never rebinding `ev.messages` and never orphaning a
        // tool-call/tool-result pair.
        const messagesBefore = messages.length
        applyPairSafeDropInPlace(messages, (_message, index) => messageSelection.indexes.has(index))
        const messagesAfter = messages.length
        if (messagesAfter >= messagesBefore) {
          await appendJSONLine(directory, "reset-log.jsonl", {
            ...baseLog,
            decision: "noop",
            reason: "reset would not reduce messages",
          })
          return
        }

        markReset(sessionID, turn)
        await appendJSONLine(directory, "reset-log.jsonl", {
          ...baseLog,
          decision: "applied",
          kept: plan.keep.length,
          dropped: plan.drop.length,
          deferred: plan.deferred.length,
          messagesBefore,
          messagesAfter,
        })
      } catch (error) {
        await appendJSONLine(directory, "reset-log.jsonl", {
          ts: new Date().toISOString(),
          sessionID,
          decision: "noop",
          reason: `reset failed closed: ${String(error)}`,
        })
      }
    })
  },
}
