/**
 * topic-context-filter — OpenCode v2 adapter.
 *
 * Behavioural mirror of `lib/plugin/topic-context-filter.ts` (v1 @ bd0fc6a):
 * per-request filtering of non-active-topic messages. Targets >=30% input token
 * reduction for multi-topic sessions while guaranteeing zero modification for
 * single-topic ones.
 *
 * Safety invariants:
 *   - Last N messages ALWAYS kept (safety window)
 *   - tool-call/tool-result pairs NEVER split (applyPairSafeDropInPlace)
 *   - Single-topic sessions: no messages removed
 *   - Short conversations (<minMessages): skip entirely
 *   - Archive write failure aborts filtering (no message loss)
 *   - Any failure: return unmodified (never throw)
 *
 * Enable gate (three-state — "key absent = legacy behavior"):
 *   enabled: false  → OFF (inert plugin, no hook registered)
 *   enabled: true   → ON
 *   key absent      → ON. Mirrors v1: before v3.1 a registered plugin was live,
 *                     so an absent key keeps that intent.
 *   A present-but-not-true value is an explicit OFF, as in v1.
 *
 * mode (key absent = "enforce"):
 *   "enforce"  archive off-topic messages, then remove them.
 *   "shadow"   run the full scoring pipeline, log every message that WOULD be
 *              removed (filter-debug.log, "mode":"shadow"), never touch the
 *              message stream — byte-identical to a disabled plugin.
 *   "off"      inert, same as enabled:false.
 *   Any other value resolves to "shadow": a config we cannot honor must not
 *   mutate messages.
 *
 * v2 differences from v1 are hook plumbing only:
 *   - `setup(ctx)` instead of a plugin factory; directory from `ctx.location`.
 *   - options from `ctx.options` (v2 delivers them directly; no opencode.json
 *     tuple re-parsing).
 *   - `experimental.chat.messages.transform` -> `session.hook("context")`.
 *   - message shape is `{ role, content: Part[] }`; removals go ONLY through
 *     applyPairSafeDropInPlace with a drop predicate, so no tool-call /
 *     tool-result pair is orphaned. v2 drops messages directly (no placeholder
 *     messages). `ev.messages` is mutated in place, never rebound.
 *
 * No runtime import of `@opencode/plugin`.
 */

import { readFile, writeFile, stat, mkdir, appendFile } from "node:fs/promises"
import { join } from "node:path"
import {
  applyPairSafeDropInPlace,
  type V2ContentPart,
  type V2Context,
  type V2Message,
  type V2SessionContext,
} from "../../lib/v2-helpers"

interface TopicRegistry {
  active_topic: string | null
  topics: Record<string, { title: string; status: string }>
}

interface TopicData {
  title: string
  scope?: string
  tags?: string[]
  summary?: string
}

/**
 * What a live filter does with the messages it scores as off-topic.
 *   "enforce" — archive them, then remove them (legacy behavior, the default)
 *   "shadow"  — score exactly as enforce would and log what it would remove,
 *               but never touch the message stream
 *   "off"     — inert, identical to enabled:false
 */
type FilterMode = "shadow" | "enforce" | "off"

interface PluginOptions {
  enabled?: boolean
  safetyWindow?: number
  minMessages?: number
  debug?: boolean // When true, also log to console.error
  mode?: FilterMode
}

const FISH_TRAIL_DIR = ".petfish/fish-trail"

// Topic domain keywords — reuses same structure as system-prompt-rules.ts TOPIC_TO_RULES
const DOMAIN_KEYWORDS: Record<string, string[]> = {
  course: ["course", "课程", "教学", "大纲", "实验", "lesson", "curriculum", "syllabus", "lab", "learner", "instructor"],
  deploy: ["deploy", "部署", "docker", "container", "systemd", "nginx", "ci/cd", "rollback", "回滚", "运维", "ops"],
  writing: ["润色", "说人话", "去ai味", "rewrite", "polish", "style", "风格"],
  petfish: ["petfish", "skill", "companion", "pack", "install", "marketplace"],
  review: ["review", "评审", "critique", "calibration", "sycophancy", "评价"],
  topic: ["topic", "话题", "上下文", "context", "污染", "contamination", "fish-trail"],
  research: ["research", "研究", "调研", "文献", "evidence", "综述", "论文", "literature", "synthesis"],
  database: ["database", "数据库", "postgres", "mysql", "migration", "schema", "sql", "query", "table"],
  auth: ["auth", "认证", "login", "jwt", "token", "session", "oauth", "password", "credential"],
  frontend: ["frontend", "前端", "react", "vue", "css", "component", "ui", "ux", "layout", "style"],
  testing: ["test", "测试", "jest", "vitest", "pytest", "coverage", "mock", "fixture", "assertion"],
}

function buildKeywordSet(topic: TopicData): Set<string> {
  const keywords = new Set<string>()

  // Extract keywords from topic title, scope, tags, summary
  const text = [topic.title, topic.scope ?? "", topic.summary ?? "", ...(topic.tags ?? [])].join(" ").toLowerCase()

  // Add direct tags
  for (const tag of topic.tags ?? []) {
    keywords.add(tag.toLowerCase())
  }

  // Add words from title (split on spaces and common separators)
  for (const word of topic.title.toLowerCase().split(/[\s\-_/]+/)) {
    if (word.length > 2) keywords.add(word)
  }

  // Match against domain keywords to find relevant domain and add all its keywords
  for (const [_domain, domainWords] of Object.entries(DOMAIN_KEYWORDS)) {
    if (domainWords.some((w) => text.includes(w))) {
      for (const w of domainWords) keywords.add(w)
    }
  }

  return keywords
}

function extractPartText(part: V2ContentPart): string {
  if (!part || typeof part !== "object") return ""
  const p = part as Record<string, unknown>
  if (p.type === "text" && typeof p.text === "string") return p.text
  // Extract tool-call parameters (tool name + input JSON)
  if (p.type === "tool-call" || p.type === "tool_use" || p.type === "tool-use") {
    const input = p.input || p.params || {}
    return `${(p.name as string) ?? ""} ${JSON.stringify(input)}`
  }
  // Extract tool-result content
  if (p.type === "tool-result" || p.type === "tool_result") {
    if (typeof p.content === "string") return p.content
    if (Array.isArray(p.content)) {
      return p.content.map((c: any) => c?.text ?? "").join(" ")
    }
    const result = p.result
    if (result && typeof result === "object") {
      const r = result as Record<string, unknown>
      if (typeof r.value === "string") return r.value
      if (Array.isArray(r.value)) {
        return r.value
          .map((c: any) => (c && typeof c === "object" && typeof c.text === "string" ? c.text : ""))
          .join(" ")
      }
      if (r.value !== undefined) return JSON.stringify(r.value)
    }
    return typeof p.text === "string" ? p.text : ""
  }
  return ""
}

function getMessageText(msg: V2Message): string {
  const parts = msg?.content
  if (!parts || !Array.isArray(parts)) return ""
  return parts
    .map(extractPartText)
    .join(" ")
    .toLowerCase()
}

function getRole(msg: V2Message): string {
  return typeof msg?.role === "string" ? msg.role : ""
}

function getContentParts(msg: V2Message): ReadonlyArray<V2ContentPart> | null {
  const parts = msg?.content
  return Array.isArray(parts) ? parts : null
}

function scoreMessage(text: string, keywords: Set<string>): number {
  let score = 0
  for (const kw of keywords) {
    if (text.includes(kw)) score++
  }
  return score
}

function getMatchedDomains(text: string): Set<string> {
  const domains = new Set<string>()
  for (const [domain, words] of Object.entries(DOMAIN_KEYWORDS)) {
    if (words.some((w) => text.includes(w))) {
      domains.add(domain)
    }
  }
  return domains
}

async function readJSON<T>(path: string): Promise<T | null> {
  try {
    return JSON.parse(await readFile(path, "utf-8")) as T
  } catch {
    return null
  }
}

/**
 * Resolve plugin options from `ctx.options`.
 *
 * `enabled` is tri-state — "key absent = legacy behavior":
 * explicit false → OFF · explicit true → ON · absent → ON. A present value
 * other than `true` is an explicit OFF (v1 gate semantics).
 *
 * `mode` follows the same rule: absent → "enforce", an explicit
 * "shadow" | "enforce" | "off" wins, and any other value → "shadow" (an
 * unrecognized config must not mutate messages).
 */
function resolvePluginOptions(fnOptions: unknown): Required<PluginOptions> {
  const defaults: Required<PluginOptions> = {
    enabled: true,
    safetyWindow: 3,
    minMessages: 10,
    debug: false,
    mode: "enforce",
  }

  const layer: Record<string, unknown> | null =
    fnOptions && typeof fnOptions === "object" && Object.keys(fnOptions as Record<string, unknown>).length > 0
      ? (fnOptions as Record<string, unknown>)
      : null

  // Gate: an explicit `enabled` key decides (true → ON, anything else → OFF);
  // absent → default (ON). `raw.enabled === true` alone could not tell an
  // explicit false from absent.
  let enabled: boolean | undefined
  if (layer && Object.hasOwn(layer, "enabled")) {
    enabled = layer.enabled === true
  }

  // Mode: an explicit non-null `mode` decides; null/undefined counts as absent;
  // a value we do not recognize resolves to "shadow".
  let mode: FilterMode | undefined
  if (layer && layer.mode !== undefined && layer.mode !== null) {
    const raw = layer.mode
    mode = raw === "shadow" || raw === "enforce" || raw === "off" ? raw : "shadow"
  }

  const base = layer ?? {}

  return {
    enabled: enabled ?? defaults.enabled,
    safetyWindow: (base.safetyWindow as number) ?? defaults.safetyWindow,
    minMessages: (base.minMessages as number) ?? defaults.minMessages,
    debug: base.debug === true,
    mode: mode ?? defaults.mode,
  }
}

export default {
  id: "petfish-topic-filter",

  async setup(ctx: V2Context): Promise<void> {
    const directory = ctx.location?.directory ?? process.cwd()
    const opts = resolvePluginOptions(ctx.options ?? {})
    const safetyWindow = opts.safetyWindow
    const minMessages = opts.minMessages
    const debugMode = opts.debug
    const filterMode = opts.mode

    // Gate: explicit enabled:false or mode:"off" → inert plugin, no hook registered.
    // An absent key resolves to ON / "enforce" (legacy), see resolvePluginOptions.
    if (!opts.enabled || filterMode === "off") {
      return
    }

    // --- Debug logging ---
    const logPath = join(directory, FISH_TRAIL_DIR, "filter-debug.log")
    const MAX_LOG_SIZE = 512 * 1024 // 512KB rolling cap

    async function logFilter(entry: Record<string, unknown>) {
      // Shadow runs tag every line: nothing was removed, these are would-have
      // decisions. Enforce keeps its historical line format.
      const stamped: Record<string, unknown> = filterMode === "shadow" ? { mode: "shadow", ...entry } : entry
      const line = JSON.stringify({ ts: new Date().toISOString(), ...stamped }) + "\n"
      if (debugMode) console.error("[topic-context-filter]", line.trim())
      try {
        await mkdir(join(directory, FISH_TRAIL_DIR), { recursive: true })
        // Check log size for rolling
        try {
          const s = await stat(logPath)
          if (s.size > MAX_LOG_SIZE) {
            // Truncate: keep last half
            const old = await readFile(logPath, "utf-8")
            const lines = old.split("\n").filter(Boolean)
            const keep = lines.slice(-Math.floor(lines.length / 2))
            await writeFile(logPath, keep.join("\n") + "\n")
          }
        } catch {
          /* file doesn't exist yet */
        }
        const { appendFile } = await import("node:fs/promises")
        await appendFile(logPath, line)
      } catch {
        /* logging is best-effort */
      }
    }

    // Cache topic registry path
    const registryPath = join(directory, FISH_TRAIL_DIR, "topic-registry.json")
    const registryDir = join(directory, FISH_TRAIL_DIR)
    const topicsDir = join(directory, FISH_TRAIL_DIR, "topics")
    let cachedRegistry: TopicRegistry | null = null
    let cachedRegistryMtime = 0

    // --- Auto-bootstrap: create minimal topic when registry is missing ---
    async function bootstrapRegistry(): Promise<TopicRegistry | null> {
      try {
        // Create directories
        await mkdir(registryDir, { recursive: true })
        await mkdir(topicsDir, { recursive: true })

        // Generate a default topic ID
        const now = new Date()
        const dateStr = now.toISOString().slice(0, 10).replace(/-/g, "")
        const randomSuffix = Math.random().toString(36).slice(2, 6)
        const topicId = `topic_${dateStr}_${randomSuffix}`

        // Create topic data file
        const topicData = {
          id: topicId,
          title: "Current work session",
          scope: "Auto-created topic — rename via /fish-trail or topic_update",
          tags: [] as string[],
          summary: "",
          status: "active",
          created_at: now.toISOString(),
        }
        const { writeFile: wf } = await import("node:fs/promises")
        await wf(join(topicsDir, `${topicId}.json`), JSON.stringify(topicData, null, 2))

        // Create registry
        const registry: TopicRegistry = {
          active_topic: topicId,
          topics: {
            [topicId]: { title: topicData.title, status: "active" },
          },
        }
        await wf(registryPath, JSON.stringify(registry, null, 2))

        // Log bootstrap
        await logFilter({ action: "bootstrap", topic_id: topicId, reason: "registry_missing" })

        return registry
      } catch (e) {
        // Bootstrap failure is non-fatal — filter will skip
        if (debugMode) console.error("[topic-context-filter] bootstrap failed:", e)
        return null
      }
    }

    async function getRegistry(): Promise<TopicRegistry | null> {
      try {
        const s = await stat(registryPath)
        const mtime = s.mtimeMs
        if (mtime === cachedRegistryMtime && cachedRegistry) {
          return cachedRegistry
        }
        cachedRegistry = await readJSON<TopicRegistry>(registryPath)
        cachedRegistryMtime = mtime
        return cachedRegistry
      } catch {
        return null
      }
    }

    await ctx.session.hook("context", async (ev: V2SessionContext): Promise<void> => {
      try {
        const messages = ev.messages
        if (!Array.isArray(messages)) return

        // Short conversation guard
        if (messages.length < minMessages) {
          await logFilter({ action: "skip", reason: "short_conversation", messages: messages.length, minMessages })
          return
        }

        // Read active topic (with auto-bootstrap if missing)
        let registry = await getRegistry()
        if (!registry?.active_topic) {
          // Auto-bootstrap: create a default topic if registry is missing
          const bootstrapped = await bootstrapRegistry()
          if (!bootstrapped?.active_topic) {
            await logFilter({ action: "skip", reason: "no_active_topic_bootstrap_failed", messages: messages.length })
            return
          }
          cachedRegistry = bootstrapped
          try {
            cachedRegistryMtime = (await stat(registryPath)).mtimeMs
          } catch {
            /* ok */
          }
          registry = bootstrapped
        }
        const registryTopicId = registry!.active_topic!

        // Read topic data
        const topicPath = join(directory, FISH_TRAIL_DIR, "topics", `${registryTopicId}.json`)
        const registryTopic = await readJSON<TopicData>(topicPath)
        if (!registryTopic?.title) {
          await logFilter({ action: "skip", reason: "topic_data_missing", active_topic: registryTopicId })
          return
        }

        // Build keyword set for registry active topic
        const registryKeywords = buildKeywordSet(registryTopic)
        if (registryKeywords.size === 0) {
          await logFilter({ action: "skip", reason: "no_keywords", active_topic: registryTopicId })
          return
        }

        // Load ALL topics for categorization and effective-topic detection.
        // P2 perf: read all topic files in parallel instead of serially.
        const allTopicKeywords: Map<string, { keywords: Set<string>; title: string }> = new Map()
        allTopicKeywords.set(registryTopicId, { keywords: registryKeywords, title: registryTopic.title })
        const otherTopicEntries = Object.entries(registry!.topics).filter(function ([topicId, topicInfo]) {
          return topicId !== registryTopicId && topicInfo.status !== "archived"
        })
        const otherTopicResults = await Promise.all(
          otherTopicEntries.map(function ([topicId]) {
            return readJSON<TopicData>(join(directory, FISH_TRAIL_DIR, "topics", topicId + ".json")).then(
              function (data) {
                return { topicId, data }
              },
            )
          }),
        )
        for (const { topicId, data } of otherTopicResults) {
          if (data?.title) {
            allTopicKeywords.set(topicId, {
              keywords: buildKeywordSet(data),
              title: data.title,
            })
          }
        }

        // Determine EFFECTIVE active topic from latest user message.
        // Disk mode has one-turn lag: registry may still say "deploy" when
        // the user just switched to "course". If the latest user message
        // matches a different topic better, use THAT as the effective topic
        // for filtering — so we keep the new topic's messages and archive
        // the old topic's messages (not the other way around).
        let activeTopicId = registryTopicId
        let keywords = registryKeywords
        let topic = registryTopic

        if (allTopicKeywords.size > 1) {
          let lastUserText = ""
          for (let i = messages.length - 1; i >= 0; i--) {
            if (getRole(messages[i]) === "user") {
              lastUserText = getMessageText(messages[i])
              break
            }
          }
          if (lastUserText) {
            const regScore = scoreMessage(lastUserText, registryKeywords)
            let bestAltId: string | null = null
            let bestAltScore = regScore
            for (const [tid, { keywords: kw }] of allTopicKeywords) {
              if (tid === registryTopicId) continue
              const s = scoreMessage(lastUserText, kw)
              if (s > bestAltScore) {
                bestAltScore = s
                bestAltId = tid
              }
            }
            if (bestAltId && bestAltScore > regScore) {
              const alt = allTopicKeywords.get(bestAltId)!
              activeTopicId = bestAltId
              keywords = alt.keywords
              const altTopicPath = join(directory, FISH_TRAIL_DIR, "topics", `${bestAltId}.json`)
              const altTopic = await readJSON<TopicData>(altTopicPath)
              if (altTopic?.title) topic = altTopic
              await logFilter({
                action: "effective_topic_switch",
                registry_topic: registryTopicId,
                effective_topic: activeTopicId,
                reason: "latest_user_message_matches_different_topic",
                registry_score: regScore,
                effective_score: bestAltScore,
              })
            }
          }
        }

        // Score all messages (except safety window)
        const safetyStart = Math.max(0, messages.length - safetyWindow)
        const scores: number[] = new Array(messages.length).fill(0)
        const allMatchedDomains = new Set<string>()

        // System directive patterns that must NEVER be filtered
        const SYSTEM_PATTERNS = [
          "[SYSTEM DIRECTIVE",
          "[SYSTEM REMINDER",
          "[BACKGROUND TASK",
          "[ALL BACKGROUND TASKS",
          "[SEARCH-MODE]",
          "[ANALYZE-MODE]",
          "<system-reminder>",
          "<!-- OMO_INTERNAL_INITIATOR",
          "messages from other topics omitted", // Prevent placeholder re-filtering accumulation bug
        ]

        for (let i = 0; i < safetyStart; i++) {
          const text = getMessageText(messages[i])

          // System directives are always kept regardless of topic relevance
          if (SYSTEM_PATTERNS.some((p) => text.includes(p))) {
            scores[i] = 999
            continue
          }

          // Tool results (file contents, command output, search results) are
          // always kept — the agent requested them, so they're relevant to
          // current work regardless of topic keywords.
          const msg = messages[i]
          const parts = getContentParts(msg)
          if (!parts) {
            // Malformed message (no content array) — keep it to be safe
            scores[i] = 999
            continue
          }
          const hasToolResult = parts.some((p) => p.type === "tool_result" || p.type === "tool-result")
          const hasToolUse = parts.some(
            (p) => p.type === "tool_use" || p.type === "tool-use" || p.type === "tool-call",
          )
          if (hasToolResult || hasToolUse || getRole(msg) === "tool") {
            scores[i] = 999
            continue
          }

          scores[i] = scoreMessage(text, keywords)

          // Track domains for single-topic guard.
          // We collect matched domains from ALL messages (not just off-topic ones).
          // The guard fires when ALL messages share <=1 domain — meaning there's
          // no meaningful cross-topic pollution to filter.
          const domains = getMatchedDomains(text)
          for (const d of domains) allMatchedDomains.add(d)
        }

        // Single-topic guard: if the whole conversation spans <=1 domain,
        // there is nothing cross-topic to filter — skip.
        if (allMatchedDomains.size <= 1) {
          await logFilter({ action: "skip", reason: "single_topic", domains: [...allMatchedDomains] })
          return
        }

        // Count how many messages would be removed
        let removeCount = 0
        for (let i = 0; i < safetyStart; i++) {
          if (scores[i] === 0) removeCount++
        }

        // Low-yield guard: if <20% would be removed, skip
        const removeRatio = removeCount / messages.length
        if (removeRatio < 0.2) {
          await logFilter({ action: "skip", reason: "low_yield", removeRatio: removeRatio.toFixed(3) })
          return
        }

        // Nuclear guard: if >50% would be removed, the active topic keywords
        // are likely stale (user switched topics without updating registry).
        // Removing most of the conversation is more harmful than not filtering.
        if (removeRatio > 0.5) {
          await logFilter({
            action: "skip",
            reason: "nuclear_guard",
            removeRatio: removeRatio.toFixed(3),
            active_topic: registry.active_topic,
            topic_title: topic.title,
          })
          return
        }

        // Build keep/remove map, respecting tool-call/tool-result pairs
        const keep = new Array<boolean>(messages.length).fill(false)

        // Safety window always kept
        for (let i = safetyStart; i < messages.length; i++) {
          keep[i] = true
        }

        // Mark scored messages
        for (let i = 0; i < safetyStart; i++) {
          if (scores[i] > 0) keep[i] = true
        }

        // Ensure tool-call/tool-result pairs stay together
        for (let i = 0; i < messages.length; i++) {
          if (!keep[i]) continue
          const msg = messages[i]
          const parts = getContentParts(msg)
          if (!parts) continue
          // If this is a tool-call, keep next message (tool-result)
          if (parts.some((p) => p.type === "tool_use" || p.type === "tool-use" || p.type === "tool-call")) {
            if (i + 1 < messages.length) keep[i + 1] = true
          }
          // If this is a tool-result, keep previous message (tool-call)
          if (parts.some((p) => p.type === "tool_result" || p.type === "tool-result")) {
            if (i - 1 >= 0) keep[i - 1] = true
          }
        }

        // Also: if a tool message is kept, its preceding tool-call must be kept
        for (let i = 1; i < messages.length; i++) {
          if (keep[i] && getRole(messages[i]) === "tool") {
            keep[i - 1] = true
          }
        }

        // Shadow mode: everything above ran exactly as enforce would (scoring,
        // system/tool protections, every guard). Stop here — nothing is
        // archived or removed — and report what enforce WOULD have removed.
        if (filterMode === "shadow") {
          let wouldRemove = 0
          for (let i = 0; i < messages.length; i++) {
            if (keep[i]) continue
            wouldRemove++
            await logFilter({
              action: "would_remove",
              idx: i,
              role: getRole(messages[i]) || "unknown",
              score: scores[i],
              reason: "other_topic",
              preview: getMessageText(messages[i]).slice(0, 80),
              active_topic: activeTopicId,
            })
          }
          await logFilter({
            action: "shadow",
            total: messages.length,
            would_remove: wouldRemove,
            remove_ratio: removeRatio.toFixed(3),
            active_topic: registry.active_topic,
            effective_topic: activeTopicId,
            topic_title: topic.title,
            keywords_count: keywords.size,
          })
          return
        }

        // Only archive/drop when at least one message is excluded.
        const keptCount = keep.reduce((count, flag) => count + (flag ? 1 : 0), 0)
        if (keptCount >= messages.length) return

        // Archive removed messages BEFORE dropping to prevent information loss.
        // If archiving fails, abort filtering so the messages stay in the
        // conversation unfiltered.
        let archiveOk = true
        try {
          const archiveDir = join(directory, ".petfish", "fish-trail", "message-archive")
          await mkdir(archiveDir, { recursive: true }).catch(() => {})
          // Group removed messages by best-matching topic
          const byTopic: Map<string, string[]> = new Map()
          for (let i = 0; i < messages.length; i++) {
            if (!keep[i]) {
              const text = getMessageText(messages[i])
              // Categorize: find which topic this message actually belongs to
              let bestTopicId = "_uncategorized"
              let bestScore = 0
              for (const [topicId, { keywords: kw }] of allTopicKeywords) {
                const s = scoreMessage(text, kw)
                if (s > bestScore) {
                  bestScore = s
                  bestTopicId = topicId
                }
              }
              const entry = JSON.stringify({
                archived_ts: new Date().toISOString(),
                role: getRole(messages[i]) || "unknown",
                owning_topic: bestTopicId,
                removed_by_topic: activeTopicId,
                original_index: i,
                match_score: bestScore,
                text_length: text.length,
                text: text,
              })
              if (!byTopic.has(bestTopicId)) byTopic.set(bestTopicId, [])
              byTopic.get(bestTopicId)!.push(entry)
            }
          }
          // Write each topic's messages to its own file
          for (const [topicId, entries] of byTopic) {
            const topicArchivePath = join(archiveDir, `${topicId}.jsonl`)
            await appendFile(topicArchivePath, entries.join("\n") + "\n", "utf-8")
          }
        } catch (archiveErr) {
          // Archive failed — abort filtering to prevent message loss.
          // The messages stay in the conversation unfiltered.
          archiveOk = false
          await logFilter({ action: "skip", reason: "archive_failed", error: String(archiveErr) })
        }

        if (!archiveOk) return

        const originalMessages = messages.slice()

        // Only guarded removal: pair-safe drop mutates the shared array in
        // place, never rebinding `ev.messages` and never orphaning a
        // tool-call/tool-result pair.
        applyPairSafeDropInPlace(messages, (_msg, index) => !keep[index])

        // Log final result with removed message previews
        const removedPreviews: Array<{ idx: number; role: string; preview: string }> = []
        for (let i = 0; i < originalMessages.length; i++) {
          if (!keep[i]) {
            const text = getMessageText(originalMessages[i]).slice(0, 80)
            removedPreviews.push({ idx: i, role: getRole(originalMessages[i]) || "unknown", preview: text })
          }
        }

        // Count keep reasons
        let keptByScore = 0,
          keptByTool = 0,
          keptBySystem = 0,
          keptBySafety = 0
        for (let i = 0; i < safetyStart; i++) {
          if (!keep[i]) continue
          if (scores[i] === 999) {
            // Distinguish tool vs system
            const text = getMessageText(originalMessages[i])
            if (SYSTEM_PATTERNS.some((p) => text.includes(p))) keptBySystem++
            else keptByTool++
          } else {
            keptByScore++
          }
        }
        for (let i = safetyStart; i < originalMessages.length; i++) {
          if (keep[i]) keptBySafety++
        }

        await logFilter({
          action: "filtered",
          total: originalMessages.length,
          output_count: messages.length,
          removed: originalMessages.length - messages.length,
          remove_ratio: removeRatio.toFixed(3),
          active_topic: registry.active_topic,
          topic_title: topic.title,
          keywords_count: keywords.size,
          keep_breakdown: {
            score: keptByScore,
            tool: keptByTool,
            system: keptBySystem,
            safety: keptBySafety,
          },
          removed_messages: removedPreviews,
        })
      } catch (e) {
        // Graceful degradation: never throw, never break the session
        console.warn("[topic-context-filter] Error during filtering, returning unmodified:", e)
      }
    })
  },
}
