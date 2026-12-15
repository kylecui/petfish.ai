/**
 * system-prompt-context-inject — OpenCode v2 adapter.
 *
 * Behavioural mirror of `lib/plugin/system-prompt-context-inject.ts`
 * (v1.3 Cache-First, @ bd0fc6a): reads topic state from .petfish/fish-trail/
 * and injects the stable Layer B block (Registry + Related) into the cached
 * system prompt while carrying the volatile Active Focus line as a `[Focus: ...]`
 * prefix on the last user message.
 *
 * Enable gate (tri-state, identical to v1):
 *   enabled: false          → OFF (registers no hook, writes nothing)
 *   enabled: true           → ON
 *   key absent / undefined  → ON (legacy behaviour)
 * A present-but-not-true value (`"false"`, `null`, `0`) is an explicit OFF.
 *
 * v2 differences from v1 are hook plumbing only:
 *   - `setup(ctx)` instead of a plugin factory; directory from `ctx.location`,
 *     options from `ctx.options` (v2 delivers tuple options directly, so the
 *     v1 opencode.json tuple re-parse is not repeated).
 *   - Both v1 transforms map onto one `session.hook("context")` callback:
 *       experimental.chat.system.transform   → ev.system + telemetry
 *       experimental.chat.messages.transform → ev.messages (Focus + archive)
 *   - `ev.system` is mutated in place via `injectSystemBlockV2` under the
 *     `topic-context-inject` slot (D57 idempotent); never rebound.
 *   - `ev.messages` uses the v2 `{ role, content }` shape and is mutated in
 *     place (Focus prefix on the first text part of the last user message);
 *     never rebound.
 *   - History replaces `client.messages(...)` with
 *     `await ctx.session.context({ sessionID })` and fails open.
 *   - Runtime version is the constant `"v2"`; no shell spawn or version-probe
 *     subprocess is used.
 *   - The v1.3 Cache-First main path computes a realtime `detectionResult`
 *     but emits it in no block; the v1 TopicDetector singleton is therefore
 *     not ported here (history extraction is still exercised and fail-open).
 *
 * Note on `maxSummaryLen`: v1 only applied it in the unused verbose Active
 * Focus formatter. The v2 Focus prefix caps scope/summary with
 * min(v1 fixed cap, maxSummaryLen), so the default (200) is byte-identical to
 * v1 while an explicit smaller value produces visible truncation.
 *
 * No runtime import of `@opencode/plugin`.
 */

import { appendFile, mkdir, open, readFile, readdir, rename, stat, writeFile } from "node:fs/promises"
import { join } from "node:path"
import {
  extractMessageText,
  injectSystemBlockV2,
  type V2Context,
  type V2SessionContext,
  type V2SessionRequestMessage,
} from "../../lib/v2-helpers"

// Idempotent injection slot (D57): strip the previous marked system block, then
// append the current Layer B (or cold-start) block.
const CONTEXT_BLOCK = "topic-context-inject"
const FISH_TRAIL_DIR = ".petfish/fish-trail"
const INJECTED_STATE_FILENAME = "injected-block-state.json"
const PATCH_STATE_FILENAME = "opencode-patch-state.json"
const PLUGIN_VERSION = "1.6.0"
const RUNTIME_VERSION = "v2"
const FOCUS_PREFIX_MARKER = "[Focus: "

interface PluginOptions {
  enabled?: boolean
  maxTopics?: number
  maxSummaryLen?: number
  detectionMode?: "disk" | "realtime" | "experimental.realtime"
  compressionLevel?: "compact" | "full"
  debug?: boolean
  reflectiveBriefEnabled?: boolean
  adaptiveCompressionEnabled?: boolean
}

interface AdaptiveSwitch {
  ts: string
  from: string
  to: string
  round: number
}

interface AdaptiveState {
  mode: "compact" | "full" | "unknown"
  roundCounter: number
  cooldownUntil: number
  signalHistory: number[]
  roundsWithHighSignal: number
  roundsWithLowSignal: number
  switchHistory: AdaptiveSwitch[]
  unstable: boolean
  signalCold: boolean
}

interface BriefMetrics {
  total_topics: number
  topics_with_brief: number
  brief_hit_rate: number
  heuristic_ratio: number
  agent_reject_rate: number
  last_updated: string
}

interface InjectedBlockState {
  registryHash?: string
  warmHash?: string
  registryBlock?: string
  warmBlock?: string
  layerBHash?: string
  layerBBlock?: string
  archivedTopicInjected?: string[]
  opencodeVersion: string
  plugin_version: string
  turn_count: number
  adaptiveState?: AdaptiveState
  _brief_metrics?: BriefMetrics
}

interface OpenCodePatchState {
  opencodeVersion: string
  lastUserMessageAvailable: boolean
  lastChecked: string
  patchedBinaryVersion?: string
}

interface TopicRegistry {
  active_topic: string | null
  version?: string
  topics: Record<string, { title: string; status: string }>
}

interface TopicData {
  title: string
  scope?: string
  tags?: string[]
  summary?: string
  status?: string
  reflective_brief?: string
}

interface TopicGraphNode {
  title: string
  status: string
  summary?: string
  scope?: string
  updated_at?: string
}

interface TopicGraph {
  active_topic?: string
  topics?: Record<string, TopicGraphNode>
  nodes?: Array<{ id: string; title: string; status: string; updated_at?: string }>
  edges?: Array<{ source: string; target: string; relation: string }>
}

const _PREFIX = "[system-prompt-context-inject] "
const _LOG_ROTATE_SIZE = 1_000_000 // 1MB
let _logDir = ""

function _writeLog(msg: string): void {
  if (!_logDir) return
  const logPath = join(_logDir, "plugin-debug.log")
  const ts = new Date().toISOString()
  const line = ts + " " + _PREFIX + msg + "\n"
  appendFile(logPath, line)
    .then(function () {
      return stat(logPath)
    })
    .then(function (s) {
      if (s.size > _LOG_ROTATE_SIZE) {
        return rename(logPath, logPath + ".1").catch(function () {})
      }
    })
    .catch(function () {})
}

function _log(msg: string): void {
  if (!_debugEnabled) return
  _writeLog(msg)
}

function _warn(msg: string): void {
  _writeLog(msg)
  if (_debugEnabled) console.error(_PREFIX + msg)
}

function simpleHash(str: string): string {
  let h = 0
  for (let i = 0; i < str.length; i++) {
    const c = str.charCodeAt(i)
    h = ((h << 5) - h + c) | 0
  }
  return h.toString(36)
}

function truncate(text: string | undefined | null, maxLen: number): string {
  if (!text) return ""
  if (text.length <= maxLen) return text
  return text.slice(0, maxLen - 3) + "..."
}

async function readJSON<T>(path: string): Promise<T | null> {
  try {
    const raw = await readFile(path, "utf-8")
    return JSON.parse(raw) as T
  } catch {
    return null
  }
}

async function resolveActiveTopic(fishTrailDir: string): Promise<string | null> {
  // 1. topic-registry.json.active_topic (v1 layout)
  const registry = await readJSON<TopicRegistry>(join(fishTrailDir, "topic-registry.json"))
  if (registry && registry.active_topic) {
    return registry.active_topic
  }

  // 2-3. topic_graph.json (v2 layout)
  const graph = await readJSON<TopicGraph>(join(fishTrailDir, "topic_graph.json"))
  if (!graph) return null

  if (graph.active_topic) {
    return graph.active_topic
  }

  if (graph.topics) {
    const activeEntries = Object.entries(graph.topics)
      .filter(function (entry) { return entry[1].status === "active" })
      .sort(function (a, b) {
        const aTime = a[1].updated_at || ""
        const bTime = b[1].updated_at || ""
        return bTime.localeCompare(aTime)
      })
    if (activeEntries.length > 0) {
      return activeEntries[0][0]
    }
  }

  if (graph.nodes) {
    const activeNodes = graph.nodes
      .filter(function (n) { return n.status === "active" })
      .sort(function (a, b) {
        const aTime = a.updated_at || ""
        const bTime = b.updated_at || ""
        return bTime.localeCompare(aTime)
      })
    if (activeNodes.length > 0) {
      return activeNodes[0].id
    }
  }

  return null
}

async function buildRegistryView(
  fishTrailDir: string,
  activeTopicId: string,
): Promise<{
  active_topic: string
  topics: Record<string, { title: string; status: string }>
}> {
  const registry = await readJSON<TopicRegistry>(join(fishTrailDir, "topic-registry.json"))
  if (registry && registry.topics && Object.keys(registry.topics).length > 0) {
    return { active_topic: activeTopicId, topics: registry.topics }
  }

  const graph = await readJSON<TopicGraph>(join(fishTrailDir, "topic_graph.json"))
  const topics: Record<string, { title: string; status: string }> = {}

  if (graph && graph.topics) {
    for (const id of Object.keys(graph.topics)) {
      const node = graph.topics[id]
      topics[id] = { title: node.title, status: node.status }
    }
  } else if (graph && graph.nodes) {
    for (const node of graph.nodes) {
      topics[node.id] = { title: node.title, status: node.status }
    }
  }

  return { active_topic: activeTopicId, topics }
}

async function computeBriefMetrics(fishTrailDir: string): Promise<BriefMetrics> {
  const now = new Date().toISOString()
  const defaultMetrics: BriefMetrics = {
    total_topics: 0,
    topics_with_brief: 0,
    brief_hit_rate: 0,
    heuristic_ratio: 0,
    agent_reject_rate: 0,
    last_updated: now,
  }

  try {
    const topicsDir = join(fishTrailDir, "topics")
    const files = await readdir(topicsDir)
    const jsonFiles = files.filter(function (f: string) { return f.endsWith(".json") })

    let totalAttempts = 0
    let totalAccepted = 0
    let totalRejected = 0
    let totalHeuristic = 0
    let totalWithBrief = 0

    for (const f of jsonFiles) {
      const data = await readJSON<Record<string, any>>(join(topicsDir, f))
      if (!data) continue
      defaultMetrics.total_topics++

      if (data.reflective_brief) {
        totalWithBrief++
      }

      const stats = data.brief_stats
      if (stats) {
        totalAttempts += (stats.agent_attempts || 0)
        totalAccepted += (stats.agent_accepted || 0)
        totalRejected += (stats.agent_rejected || 0)
        totalHeuristic += (stats.heuristic_count || 0)
      }
    }

    defaultMetrics.topics_with_brief = totalWithBrief
    defaultMetrics.brief_hit_rate = defaultMetrics.total_topics > 0
      ? totalWithBrief / defaultMetrics.total_topics : 0

    const totalGenerated = totalAccepted + totalHeuristic
    defaultMetrics.heuristic_ratio = totalGenerated > 0
      ? totalHeuristic / totalGenerated : 0

    defaultMetrics.agent_reject_rate = totalAttempts > 0
      ? totalRejected / totalAttempts : 0

    defaultMetrics.last_updated = now
  } catch {
    // topics/ dir doesn't exist yet
  }

  return defaultMetrics
}

/**
 * v1.3 Cache-First: merged Layer B block (Registry + Related).
 * Deterministically sorted for byte-identical output across turns.
 */
function formatLayerBBlock(
  registryView: { active_topic: string; topics: Record<string, { title: string; status: string }> },
  graph: TopicGraph | null,
  opts: Required<PluginOptions>,
): string {
  // --- Registry section ---
  const lines: string[] = [
    "## Topics",
    "",
  ]
  const sorted = Object.entries(registryView.topics)
    .sort(function (a, b) { return a[0].localeCompare(b[0]) })
  for (const item of sorted) {
    const marker = item[0] === registryView.active_topic ? "→" : " "
    const statusTag = item[1].status !== "active" ? "/" + item[1].status : ""
    lines.push(marker + " " + item[0] + statusTag + " " + item[1].title)
  }
  lines.push("")

  // --- Warm Brief section ---
  const warmTopics = Object.entries(registryView.topics)
    .filter(function (entry) { return entry[0] !== registryView.active_topic })
    .filter(function (entry) { const s = entry[1].status; return s === "active" || s === "warm" })
    .sort(function (a, b) { return a[0].localeCompare(b[0]) })
    .slice(0, opts.maxTopics)

  if (warmTopics.length === 0) {
    lines.push("## Related")
    lines.push("—")
    lines.push("")
  } else {
    lines.push("## Related")
    lines.push("")
    for (const item of warmTopics) {
      let relation = ""
      if (graph && graph.edges) {
        const edge = graph.edges.find(function (e) {
          return (e.source === registryView.active_topic && e.target === item[0]) ||
                 (e.target === registryView.active_topic && e.source === item[0])
        })
        if (edge) relation = "·" + edge.relation
      }
      const statusTag = (item[1].status !== "active" && item[1].status !== "warm")
        ? "/" + item[1].status : ""
      lines.push("- " + item[0] + statusTag + " " + item[1].title + relation)
    }
    lines.push("")
  }

  return lines.join("\n")
}

function reflectiveBrief(summary: string | undefined, maxLen: number): string {
  if (!summary) return ""
  const trimmed = summary.trim()
  if (trimmed.length === 0) return ""

  // Strategy 1: Look for "At:" or "Progress:" prefixes (common in our summaries)
  const posMatch = trimmed.match(/(?:At|Progress|Status|Current)[:]\s*(.+?)(?:\.|$)/m)
  if (posMatch && posMatch[1]) {
    const brief = posMatch[1].trim()
    return brief.length > maxLen ? brief.substring(0, maxLen) + "…" : brief
  }

  // Strategy 2: First sentence
  const firstSentence = trimmed.match(/^(.+?[.!?])(?:\s|$)/)
  if (firstSentence && firstSentence[1]) {
    const brief = firstSentence[1].trim()
    return brief.length > maxLen ? brief.substring(0, maxLen) + "…" : brief
  }

  // Strategy 3: Hard truncation at maxLen
  return trimmed.length > maxLen ? trimmed.substring(0, maxLen) + "…" : trimmed
}

async function measureRecallSignal(
  fishTrailDir: string,
  windowSize: number,
): Promise<number | null> {
  const logPath = join(fishTrailDir, "mcp-call-log.jsonl")
  let fh: Awaited<ReturnType<typeof open>> | null = null
  try {
    fh = await open(logPath, "r")
    const fstat = await fh.stat()
    if (fstat.size === 0) return null

    const readStart = Math.max(0, fstat.size - 65536)
    const buf = Buffer.allocUnsafe(fstat.size - readStart)
    await fh.read(buf, 0, buf.length, readStart)
    const text = buf.toString("utf-8")
    const lines = text.split("\n").filter(function (l) { return l.trim().length > 0 })

    const recent = lines.slice(-windowSize)
    if (recent.length === 0) return null

    let topicShowCount = 0
    for (const line of recent) {
      try {
        const entry = JSON.parse(line)
        if (entry.tool === "topic_show") {
          topicShowCount++
        }
      } catch {
        // skip malformed
      }
    }

    return topicShowCount / recent.length
  } catch {
    return null
  } finally {
    if (fh) await fh.close()
  }
}

function resolveAdaptiveMode(
  current: AdaptiveState,
  signal: number | null,
  totalRounds: number,
): AdaptiveState {
  const next: AdaptiveState = {
    mode: current.mode,
    roundCounter: totalRounds,
    cooldownUntil: current.cooldownUntil,
    signalHistory: (current.signalHistory || []).concat([signal || 0]).slice(-5),
    roundsWithHighSignal: current.roundsWithHighSignal,
    roundsWithLowSignal: current.roundsWithLowSignal,
    switchHistory: current.switchHistory || [],
    unstable: current.unstable,
    signalCold: current.signalCold,
  }

  if (signal === null) {
    next.signalCold = true
    return next
  }
  next.signalCold = false

  if (current.mode === "unknown") {
    next.mode = signal > 0.3 ? "full" : "compact"
    next.switchHistory = next.switchHistory.concat([{
      ts: new Date().toISOString(),
      from: "unknown",
      to: next.mode,
      round: totalRounds,
    }])
    next.cooldownUntil = totalRounds + 10
    return next
  }

  if (totalRounds < (current.cooldownUntil || 0)) {
    return next
  }

  if (current.unstable) {
    const history = next.signalHistory
    const stable = history.length >= 5 && history.every(function (s) {
      return s <= 0.1 || s >= 0.3
    })
    if (stable) {
      next.unstable = false
    } else {
      return next
    }
  }

  if (signal > 0.3) {
    next.roundsWithHighSignal = (current.roundsWithHighSignal || 0) + 1
    next.roundsWithLowSignal = 0
  } else if (signal <= 0.1) {
    next.roundsWithLowSignal = (current.roundsWithLowSignal || 0) + 1
    next.roundsWithHighSignal = 0
  } else {
    next.roundsWithHighSignal = 0
    next.roundsWithLowSignal = 0
  }

  if (current.mode === "compact" && next.roundsWithHighSignal >= 3) {
    next.mode = "full"
    next.roundsWithHighSignal = 0
    next.roundsWithLowSignal = 0
    next.cooldownUntil = totalRounds + 10
    next.switchHistory = next.switchHistory.concat([{
      ts: new Date().toISOString(),
      from: "compact",
      to: "full",
      round: totalRounds,
    }])
  } else if (current.mode === "full" && next.roundsWithLowSignal >= 3) {
    next.mode = "compact"
    next.roundsWithHighSignal = 0
    next.roundsWithLowSignal = 0
    next.cooldownUntil = totalRounds + 10
    next.switchHistory = next.switchHistory.concat([{
      ts: new Date().toISOString(),
      from: "full",
      to: "compact",
      round: totalRounds,
    }])
  }

  const recentSw = next.switchHistory.slice(-5)
  if (recentSw.length >= 5) {
    const span = totalRounds - recentSw[0].round
    if (span < 65) {
      next.unstable = true
      next.mode = "full"
      next.cooldownUntil = totalRounds + 20
    }
  }

  return next
}

async function readInjectedState(fishTrailDir: string): Promise<InjectedBlockState | null> {
  try {
    const raw = await readFile(join(fishTrailDir, INJECTED_STATE_FILENAME), "utf-8")
    return JSON.parse(raw) as InjectedBlockState
  } catch {
    return null
  }
}

async function writeInjectedState(fishTrailDir: string, state: InjectedBlockState): Promise<void> {
  try {
    await mkdir(fishTrailDir, { recursive: true })
    await writeFile(
      join(fishTrailDir, INJECTED_STATE_FILENAME),
      JSON.stringify(state, null, 2),
      "utf-8",
    )
  } catch (e) {
    _warn("Failed to write injected state: " + String(e))
  }
}

// ── Version tracking (v2: constant, no child process) ───────────────────────

let _patchStateLogged = false
let _cachedOpenCodeVersion: string | null = null

function getOpenCodeVersion(): string {
  if (_cachedOpenCodeVersion !== null) return _cachedOpenCodeVersion
  _cachedOpenCodeVersion = RUNTIME_VERSION
  return _cachedOpenCodeVersion
}

async function readPatchState(fishTrailDir: string): Promise<OpenCodePatchState | null> {
  try {
    const raw = await readFile(join(fishTrailDir, PATCH_STATE_FILENAME), "utf-8")
    return JSON.parse(raw) as OpenCodePatchState
  } catch {
    return null
  }
}

async function writePatchState(fishTrailDir: string, state: OpenCodePatchState): Promise<void> {
  try {
    await mkdir(fishTrailDir, { recursive: true })
    await writeFile(
      join(fishTrailDir, PATCH_STATE_FILENAME),
      JSON.stringify(state, null, 2),
      "utf-8",
    )
  } catch (e) {
    _warn("Failed to write patch state: " + String(e))
  }
}

async function checkAutoPatch(
  fishTrailDir: string,
  lastUserMessageAvailable: boolean,
): Promise<void> {
  if (_patchStateLogged) return
  _patchStateLogged = true

  const currentVersion = getOpenCodeVersion()
  const prevState = await readPatchState(fishTrailDir)

  const currentState: OpenCodePatchState = {
    opencodeVersion: currentVersion,
    lastUserMessageAvailable,
    lastChecked: new Date().toISOString(),
  }

  if (prevState && prevState.opencodeVersion !== currentVersion) {
    _warn(
      "OpenCode version changed: " +
      prevState.opencodeVersion + " -> " + currentVersion,
    )
    if (prevState.patchedBinaryVersion && !lastUserMessageAvailable) {
      _warn(
        "Patched OpenCode was replaced by upgrade. " +
        "Disk mode will continue to work. For realtime, see: " +
        "uv run scripts/patch_opencode.py --check",
      )
    }
  }

  if (!lastUserMessageAvailable && (!prevState || !prevState.lastUserMessageAvailable)) {
    _warn(
      "Disk mode is active (one-turn delay, zero overhead). " +
      "Realtime detection requires upstream OpenCode support — " +
      "follow PR https://github.com/anomalyco/opencode/pull/28993",
    )
  }

  if (prevState) {
    currentState.patchedBinaryVersion = prevState.patchedBinaryVersion
  }
  await writePatchState(fishTrailDir, currentState)
}

// ── Module-level state (process lifetime, mirrors v1) ───────────────────────

let _optionsLogged = false
let _inputShapeLogged = false
let _clientProbeLogged = false
let _noTopicWarned = false
let _realtimeFallbackWarned = false
let _debugEnabled = false
const _archiveInjectedTopics = new Set<string>()
const _turnCounts = new Map<string, number>()
let _currentAdaptiveState: AdaptiveState | undefined = undefined

function resolvePluginOptions(fnOptions: unknown): Required<PluginOptions> {
  const defaults: Required<PluginOptions> = {
    enabled: true,
    maxTopics: 5,
    maxSummaryLen: 200,
    detectionMode: "disk",
    compressionLevel: "compact",
    debug: false,
    reflectiveBriefEnabled: false,
    adaptiveCompressionEnabled: false,
  }

  const layer1: Record<string, unknown> | null =
    fnOptions && typeof fnOptions === "object" && !Array.isArray(fnOptions) &&
    Object.keys(fnOptions as Record<string, unknown>).length > 0
      ? (fnOptions as Record<string, unknown>)
      : null

  let enabled: boolean | undefined
  if (layer1 && Object.hasOwn(layer1, "enabled")) {
    enabled = layer1.enabled === true
  }

  if (layer1) {
    const rawMode = layer1.detectionMode as string | undefined
    const rawCompress = layer1.compressionLevel as string | undefined
    return {
      enabled: enabled ?? defaults.enabled,
      maxTopics: (layer1.maxTopics as number) ?? defaults.maxTopics,
      maxSummaryLen: (layer1.maxSummaryLen as number) ?? defaults.maxSummaryLen,
      detectionMode: rawMode === "realtime" || rawMode === "experimental.realtime" ? "realtime" : "disk",
      compressionLevel: rawCompress === "full" ? "full" : "compact",
      debug: layer1.debug === true,
      reflectiveBriefEnabled: layer1.reflectiveBriefEnabled === true,
      adaptiveCompressionEnabled: layer1.adaptiveCompressionEnabled === true,
    }
  }

  // Layer 3: environment variable (v1 fallback)
  const envMode = process.env.FISH_TRAIL_DETECTION_MODE
  if (envMode === "realtime" || envMode === "experimental.realtime") {
    return { ...defaults, detectionMode: "realtime" }
  }

  return defaults
}

// ── History (v2 replaces v1 client.messages) ────────────────────────────────

/**
 * Fetch stored session history via `ctx.session.context`. Fails open: any
 * throw or missing API yields an empty history and never propagates.
 */
async function loadStoredHistory(ctx: V2Context, sessionID: string): Promise<ReadonlyArray<unknown>> {
  try {
    if (!sessionID) return []
    if (typeof ctx.session?.context !== "function") return []
    const history = await ctx.session.context({ sessionID })
    return Array.isArray(history) ? history : []
  } catch {
    return []
  }
}

/** Extract the last user message's text from stored history (`type`/`text`). */
function extractHistoryUserText(history: ReadonlyArray<unknown>): string {
  for (let i = history.length - 1; i >= 0; i--) {
    const entry = history[i]
    if (!entry || typeof entry !== "object") continue
    const record = entry as Record<string, unknown>
    const tag = record.type ?? record.role
    if (tag !== "user") continue
    if (typeof record.text === "string") return record.text
    if (Array.isArray(record.parts)) {
      const textParts = record.parts
        .filter(function (part) {
          return part && typeof part === "object" && (part as Record<string, unknown>).type === "text"
        })
        .map(function (part) { return String((part as Record<string, unknown>).text || "") })
      return textParts.join("\n")
    }
    return ""
  }
  return ""
}

/** Extract the last user message's text from v2 request messages. */
function extractRequestUserText(messages: ReadonlyArray<unknown>): string {
  if (!Array.isArray(messages)) return ""
  for (let i = messages.length - 1; i >= 0; i--) {
    const message = messages[i]
    if (!message || typeof message !== "object") continue
    if ((message as { role?: unknown }).role !== "user") continue
    return extractMessageText(message as Parameters<typeof extractMessageText>[0])
  }
  return ""
}

// ── Archive restoration ─────────────────────────────────────────────────────

async function restoreArchiveOnce(
  fishTrailDir: string,
  activeTopicId: string,
  messages: V2SessionRequestMessage[],
): Promise<void> {
  const alreadyInjected = _archiveInjectedTopics.has(activeTopicId)
  if (alreadyInjected) return

  // Lazy archive restoration: inject archive summary only on first visit
  // to this topic this session to avoid re-injecting every turn.
  try {
    const archivePath = join(fishTrailDir, "message-archive", `${activeTopicId}.jsonl`)
    const archiveContent = await readFile(archivePath, "utf-8")
    if (archiveContent.trim()) {
      const lines = archiveContent.trim().split("\n")
      const totalArchived = lines.length
      const recent = lines.slice(-5)
      const previews: string[] = []
      for (const line of recent) {
        try {
          const entry = JSON.parse(line) as { text?: string; role?: string }
          const preview = (entry.text ?? "").slice(0, 120)
          previews.push("  [" + entry.role + "] " + preview + "...")
        } catch { /* skip invalid */ }
      }
      if (previews.length > 0) {
        const archiveSummary = "## Archived Context (restored — shown once)\n" +
          totalArchived + " messages from this topic were previously filtered out " +
          "when another topic was active. Recent " + previews.length + ":\n" +
          previews.join("\n")
        for (let i = messages.length - 1; i >= 0; i--) {
          if (messages[i]?.role === "user") {
            messages.splice(i, 0, {
              role: "assistant",
              content: [{ type: "text", text: archiveSummary }],
            } as V2SessionRequestMessage)
            break
          }
        }
      }
    }
  } catch { /* no archive — normal */ }
  // Mark as injected for this session regardless of whether archive existed
  _archiveInjectedTopics.add(activeTopicId)
}

// ── Focus prefix (v1 messages.transform) ────────────────────────────────────

function applyFocusPrefix(
  messages: V2SessionRequestMessage[],
  focusPrefix: string,
): void {
  for (let i = messages.length - 1; i >= 0; i--) {
    const message = messages[i]
    if (!message || message.role !== "user") continue
    const content = (message as unknown as {
      content?: Array<{ type?: string; text?: string; [key: string]: unknown }>
    }).content
    if (Array.isArray(content) && content.length > 0) {
      const firstText = content.find(function (p) { return p && p.type === "text" })
      if (firstText) {
        const current = typeof firstText.text === "string" ? firstText.text : ""
        // Idempotent across repeated calls on the same message object.
        if (!current.startsWith(FOCUS_PREFIX_MARKER)) {
          firstText.text = focusPrefix + "\n\n" + current
        }
      } else {
        content.unshift({ type: "text", text: focusPrefix + "\n\n" })
      }
    }
    break
  }
}

export default {
  id: "petfish-topic-inject",

  async setup(ctx: V2Context): Promise<void> {
    const directory = ctx.location?.directory || process.cwd()
    const pluginOpts = resolvePluginOptions(ctx.options ?? {})

    // Master switch: explicit enabled:false → inert (nothing registered or
    // written). An absent key resolves to ON (legacy), see resolvePluginOptions.
    if (!pluginOpts.enabled) return

    _debugEnabled = pluginOpts.debug
    const fishTrailDir = join(directory, FISH_TRAIL_DIR)
    _logDir = fishTrailDir

    await ctx.session.hook("context", async (ev: V2SessionContext): Promise<void> => {
      try {
        // ===================================================================
        // v1 `experimental.chat.system.transform` path: Layer B + telemetry
        // ===================================================================
        const sessionKey = ev.sessionID ?? ""
        const turnCount = (_turnCounts.get(sessionKey) ?? 0) + 1
        _turnCounts.set(sessionKey, turnCount)

        if (!_optionsLogged) {
          _optionsLogged = true
          _log(
            "options resolved: " +
            "maxTopics=" + pluginOpts.maxTopics +
            ", maxSummaryLen=" + pluginOpts.maxSummaryLen +
            ", detectionMode=" + pluginOpts.detectionMode +
            ", session.context=" + String(typeof ctx.session?.context === "function"),
          )
        }

        if (!_inputShapeLogged) {
          _inputShapeLogged = true
          const inputKeys = ev && typeof ev === "object"
            ? Object.keys(ev as Record<string, unknown>).join(",")
            : String(typeof ev)
          const msgsLen = ev && typeof ev === "object" && Array.isArray(ev.messages)
            ? String(ev.messages.length)
            : "n/a"
          _log("input shape: keys=[" + inputKeys + "] messages.len=" + msgsLen)
        }

        const hasLastUserMessage = "lastUserMessage" in (ev as unknown as Record<string, unknown>)
        await checkAutoPatch(fishTrailDir, hasLastUserMessage)

        // v1 client probe → v2 stored-history probe (fail-open, once per process)
        if (!_clientProbeLogged && ev.sessionID) {
          _clientProbeLogged = true
          const history = await loadStoredHistory(ctx, ev.sessionID)
          let lastUserText = "(none)"
          const storedUserText = extractHistoryUserText(history)
          if (storedUserText) {
            const preview = storedUserText.length > 60 ? storedUserText.slice(0, 60) + "..." : storedUserText
            lastUserText = JSON.stringify(preview)
          }
          _log("session.context probe: msgs=" + history.length + ", lastUserText=" + lastUserText)
        } else if (!_clientProbeLogged) {
          _clientProbeLogged = true
          _log("session.context probe SKIPPED: sessionID=" + String(ev.sessionID))
        }

        // Resolve active topic with fallback chain
        const activeTopicId = await resolveActiveTopic(fishTrailDir)
        if (!activeTopicId) {
          if (!_noTopicWarned) {
            _noTopicWarned = true
            _log(
              "No active topic found " +
              "(cold start or no topics created yet). Injecting cold-start guidance.",
            )
          }
          injectSystemBlockV2(ev.system, CONTEXT_BLOCK, [
            "## Topics",
            "No active topic. Use `topic_create` to start.",
            "[disk]",
          ].join("\n"))
          return
        }

        const registryView = await buildRegistryView(fishTrailDir, activeTopicId)

        // Read active topic data (v1 #156 exact match + id-field fallback)
        let activeTopic: TopicData | null = null
        try {
          const topicFiles = await readdir(join(fishTrailDir, "topics"))
          let matchFile = topicFiles.find(function (f) {
            return f === activeTopicId + ".json"
          })
          if (!matchFile) {
            for (const f of topicFiles) {
              if (!f.endsWith(".json")) continue
              const data = await readJSON<TopicData & { id?: string }>(join(fishTrailDir, "topics", f))
              if (data && data.id === activeTopicId) {
                matchFile = f
                break
              }
            }
          }
          if (matchFile) {
            activeTopic = await readJSON<TopicData>(join(fishTrailDir, "topics", matchFile))
          }
        } catch {
          _log(
            "topics/ directory not found. " +
            "Injection will contain topic ID only.",
          )
        }

        const graph = await readJSON<TopicGraph>(join(fishTrailDir, "topic_graph.json"))

        // Realtime detection input (v1.3 Cache-First does not emit the result
        // in any block; history fetch is kept for parity and fails open).
        if (pluginOpts.detectionMode === "realtime") {
          const patchedUserMsg = (ev as unknown as Record<string, unknown>).lastUserMessage
          let userMsg = typeof patchedUserMsg === "string" ? patchedUserMsg : ""
          if (!userMsg) userMsg = extractRequestUserText(ev.messages ?? [])
          if (!userMsg && ev.sessionID) {
            const history = await loadStoredHistory(ctx, ev.sessionID)
            userMsg = extractHistoryUserText(history)
          }

          if (!userMsg || userMsg.length === 0) {
            if (!_realtimeFallbackWarned) {
              _realtimeFallbackWarned = true
              _log(
                "Realtime mode configured but no user message available. " +
                "Falling back to disk-mode behavior. " +
                "To enable true realtime detection, follow upstream PR: https://github.com/anomalyco/opencode/pull/28993",
              )
            }
          }

          _log(
            "Realtime detection input: " +
            "userMsg.length=" + (userMsg ? userMsg.length : 0) +
            ", first60=" + (userMsg ? JSON.stringify(userMsg.slice(0, 60)) : "null"),
          )
        }

        // v1.3 Cache-First: only push Layer B when content has changed;
        // otherwise re-push the persisted block to keep system byte-identical.
        const layerBBlock = formatLayerBBlock(registryView, graph, pluginOpts)

        const prevState = await readInjectedState(fishTrailDir)

        if (pluginOpts.adaptiveCompressionEnabled) {
          const signal = await measureRecallSignal(fishTrailDir, 20)
          const prevAdaptive = prevState ? prevState.adaptiveState : undefined
          const defaultAdaptive: AdaptiveState = {
            mode: "compact",
            roundCounter: 0,
            cooldownUntil: 0,
            signalHistory: [],
            roundsWithHighSignal: 0,
            roundsWithLowSignal: 0,
            switchHistory: [],
            unstable: false,
            signalCold: false,
          }
          const adaptiveState = resolveAdaptiveMode(
            prevAdaptive || defaultAdaptive,
            signal,
            (prevAdaptive ? prevAdaptive.roundCounter : 0) + 1,
          )
          _currentAdaptiveState = adaptiveState
          _log("adaptive signal=" + String(signal) + " mode=" + adaptiveState.mode + " round=" + adaptiveState.roundCounter)
        }

        const layerBHash = simpleHash(layerBBlock)
        const layerBChanged = !prevState || (prevState.layerBHash ?? "") !== layerBHash
        if (layerBChanged) {
          injectSystemBlockV2(ev.system, CONTEXT_BLOCK, layerBBlock)
        } else {
          injectSystemBlockV2(ev.system, CONTEXT_BLOCK, prevState!.layerBBlock ?? layerBBlock)
          _log("Layer B cache HIT — skipping push, reusing stored block")
        }

        const prevRoundCount = prevState?.adaptiveState?.roundCounter || 0
        const prevMetrics = prevState?._brief_metrics
        const shouldComputeMetrics = !prevMetrics || prevRoundCount % 10 === 0
        const briefMetrics = shouldComputeMetrics
          ? await computeBriefMetrics(fishTrailDir)
          : prevMetrics

        const diskInjected = prevState?.archivedTopicInjected ?? []
        const allInjected = Array.from(new Set([...diskInjected, ..._archiveInjectedTopics]))

        await writeInjectedState(fishTrailDir, {
          layerBHash,
          layerBBlock,
          opencodeVersion: getOpenCodeVersion(),
          plugin_version: PLUGIN_VERSION,
          turn_count: turnCount,
          adaptiveState: _currentAdaptiveState,
          _brief_metrics: briefMetrics,
          archivedTopicInjected: allInjected,
        })

        const relatedCount = Object.keys(registryView.topics).length - 1
        const modeTag = pluginOpts.detectionMode === "realtime" ? "realtime" : "disk"
        const cacheTag = "layerB=" + (layerBChanged ? "MISS" : "HIT") + ", active=msg-prefix"
        _log(
          "v1.3 cache-first context (" + modeTag + " mode): " +
          "active=" + activeTopicId + ", related=" + relatedCount + ", cache=" + cacheTag,
        )

        // ===================================================================
        // v1 `experimental.chat.messages.transform` path: Focus + archive
        // ===================================================================
        const focusTopicId = await resolveActiveTopic(fishTrailDir)
        if (!focusTopicId) return

        let focusTopic: TopicData | null = null
        try {
          const topicFiles = await readdir(join(fishTrailDir, "topics"))
          const matchFile = topicFiles.find(function (f) { return f === focusTopicId + ".json" })
          if (matchFile) {
            focusTopic = await readJSON<TopicData>(join(fishTrailDir, "topics", matchFile))
          }
        } catch { /* ok */ }

        // Build compact active-focus prefix line. Defaults (200) preserve v1's
        // fixed 60/100 caps; an explicit smaller maxSummaryLen truncates.
        const maxLen = Number.isFinite(pluginOpts.maxSummaryLen) && pluginOpts.maxSummaryLen > 0
          ? pluginOpts.maxSummaryLen
          : 200
        const title = focusTopic?.title || focusTopicId
        const scopeExcerpt = focusTopic?.scope
          ? " · " + truncate(focusTopic.scope, Math.min(60, maxLen))
          : ""
        const brief = (pluginOpts.reflectiveBriefEnabled && focusTopic?.reflective_brief)
          ? focusTopic.reflective_brief
          : reflectiveBrief(focusTopic?.summary, Math.min(100, maxLen))
        const briefLine = brief ? "\n" + brief : ""
        const focusPrefix = "[Focus: " + focusTopicId + " " + title + scopeExcerpt + briefLine + "]"

        applyFocusPrefix(ev.messages, focusPrefix)
        await restoreArchiveOnce(fishTrailDir, focusTopicId, ev.messages)
      } catch (e) {
        // Never break the session
        _warn("context hook error: " + String(e))
      }
    })
  },
}
