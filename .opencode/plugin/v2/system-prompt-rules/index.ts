/**
 * system-prompt-rules — OpenCode v2 adapter.
 *
 * Behavioural mirror of `lib/plugin/system-prompt-rules.ts` (v1 @ bd0fc6a):
 * pre-load `.opencode/agents-rules/*.md`, then on each `session.context`
 * inject the rule block via `injectSystemBlockV2` (D57 element-scoped
 * strip-then-push).
 *
 * Modes (from `ctx.options`, default `"all"`):
 *   "all"   — inject every rules file.
 *   "smart" — inject only rules matching the active fish-trail topic.
 *   "auto"  — like "all", advising "smart" when the rules exceed 30K tokens;
 *             when `autoFallback` is true, switch to "smart" past that size.
 *
 * v2 differences from v1 are hook plumbing only:
 *   - `setup(ctx)` instead of a plugin factory; directory from `ctx.location`.
 *   - options from `ctx.options` (no tuple re-parsing).
 *   - `ev.system` is mutated in place; never rebound.
 *
 * No runtime import of `@opencode/plugin`.
 */

import { readFile, readdir } from "node:fs/promises"
import { join } from "node:path"
import {
  injectSystemBlockV2,
  stripSystemBlockV2,
  type V2Context,
  type V2SessionContext,
  type V2SystemPart,
} from "../../lib/v2-helpers"

type Mode = "all" | "smart" | "auto"

const BLOCK_NAME = "system-prompt-rules"
const RULES_DIR = ".opencode/agents-rules"
const FISH_TRAIL_DIR = ".petfish/fish-trail"
const AUTO_THRESHOLD_TOKENS = 30_000

// CJK regex: CJK Unified Ideographs, Extension A, Hangul, Hiragana/Katakana
const CJK_RE = /[\u4e00-\u9fff\u3400-\u4dbf\uac00-\ud7af\u3040-\u30ff]/g

/**
 * Estimate chars-per-token based on CJK content ratio.
 * Pure English ≈ 4 chars/token; pure CJK ≈ 1 char/token.
 */
function estimateCharsPerToken(text: string): number {
  if (text.length === 0) return 4
  const cjkCount = (text.match(CJK_RE) ?? []).length
  const ratio = cjkCount / text.length
  return Math.max(1, Math.min(4, 4 - 3 * ratio))
}

interface TopicRegistry {
  active_topic: string | null
  topics: Record<string, { title: string; status: string }>
}

interface TopicData {
  title: string
  scope?: string
  tags?: string[]
}

// Maps topic keywords → rule file names for smart mode (verbatim from v1).
const TOPIC_TO_RULES: Record<string, string[]> = {
  course: ["course-skills.md"],
  deploy: ["deploy-ops.md"],
  ops: ["deploy-ops.md"],
  writing: ["petfish-style.md"],
  style: ["petfish-style.md"],
  petfish: ["petfish-companion.md"],
  skill: ["petfish-toolchain.md"],
  review: ["anti-sycophancy.md"],
  calibration: ["anti-sycophancy.md"],
  topic: ["fish-trail.md"],
  context: ["fish-trail.md"],
  safety: ["safety-guard.md"],
  guard: ["safety-guard.md"],
  security: ["safety-guard.md"],
  research: ["research.md"],
  pdf: ["doc-reader.md"],
  docx: ["doc-reader.md"],
  document: ["doc-reader.md"],
  convert: ["doc-reader.md"],
  ppt: ["ppt-skills.md"],
  pptx: ["ppt-skills.md"],
  slides: ["ppt-skills.md"],
  presentation: ["ppt-skills.md"],
  testcase: ["testcases-docs.md"],
  "test case": ["testcases-docs.md"],
  "usage doc": ["testcases-docs.md"],
  readme: ["testcases-docs.md"],
  trust: ["trustskills.md"],
  governance: ["trustskills.md"],
  manifest: ["trustskills.md"],
}

function matchRuleFiles(topic: TopicData): Set<string> {
  const matched = new Set<string>()
  const searchText = [topic.title, topic.scope ?? "", ...(topic.tags ?? [])]
    .join(" ")
    .toLowerCase()

  for (const [keyword, files] of Object.entries(TOPIC_TO_RULES)) {
    if (searchText.includes(keyword)) {
      for (const f of files) matched.add(f)
    }
  }

  return matched
}

async function readJSON<T>(path: string): Promise<T | null> {
  try {
    return JSON.parse(await readFile(path, "utf-8")) as T
  } catch {
    return null
  }
}

/**
 * Smart mode: strip the previous block first, then inject only the rules that
 * match the active fish-trail topic. When nothing matches (no topic, no
 * registry, or an empty match set) the stale block stays removed and nothing is
 * pushed — mirroring v1's early-return-after-strip.
 */
async function injectSmartRules(
  directory: string,
  rulesCache: Map<string, string>,
  system: V2SystemPart[],
): Promise<void> {
  stripSystemBlockV2(system, BLOCK_NAME)

  const registryPath = join(directory, FISH_TRAIL_DIR, "topic-registry.json")
  const registry = await readJSON<TopicRegistry>(registryPath)
  if (!registry?.active_topic) return

  const topicPath = join(directory, FISH_TRAIL_DIR, "topics", `${registry.active_topic}.json`)
  const topic = await readJSON<TopicData>(topicPath)
  if (!topic?.title) return

  const matched = matchRuleFiles(topic)
  if (matched.size === 0) return

  const sections: string[] = [
    `## Pack-Specific Rules (Smart-injected for topic: ${topic.title})`,
    "",
  ]

  for (const file of matched) {
    const content = rulesCache.get(file)
    if (content) sections.push(content)
  }

  injectSystemBlockV2(system, BLOCK_NAME, sections.join("\n"))
}

export default {
  id: "petfish-system-prompt-rules",

  async setup(ctx: V2Context): Promise<void> {
    const directory = ctx.location?.directory || process.cwd()
    const opts = (ctx.options ?? {}) as Record<string, unknown>
    const mode: Mode = (opts.mode as Mode) ?? "all"
    const autoFallback: boolean = (opts.autoFallback as boolean) ?? false

    // Pre-load and cache all rule files at init (they don't change during a session).
    const rulesCache = new Map<string, string>()
    const rulesDir = join(directory, RULES_DIR)

    try {
      const files = await readdir(rulesDir)
      for (const file of files.filter((f) => f.endsWith(".md")).sort()) {
        try {
          const content = await readFile(join(rulesDir, file), "utf-8")
          rulesCache.set(
            file,
            `<!-- agents-rules/${file} -->\n${content.trim()}\n<!-- /agents-rules/${file} -->`,
          )
        } catch {
          // Skip unreadable files.
        }
      }
    } catch {
      // agents-rules dir doesn't exist — no-op.
    }

    if (rulesCache.size === 0) return

    // Pre-compute the "all rules" injection block.
    const allRulesContent = [
      "## Pack-Specific Rules (Injected by Plugin)",
      "",
      "The following rules are authoritative for their respective domains.",
      "",
      ...[...rulesCache.values()],
    ].join("\n")

    // Estimate total token count (CJK-aware) for auto mode advisory.
    const totalChars = allRulesContent.length
    const charsPerToken = estimateCharsPerToken(allRulesContent)
    const estimatedTokens = Math.ceil(totalChars / charsPerToken)
    let autoAdvisoryLogged = false

    await ctx.session.hook("context", async (ev: V2SessionContext): Promise<void> => {
      try {
        if (mode === "smart") {
          await injectSmartRules(directory, rulesCache, ev.system)
          return
        }

        // Auto mode with fallback: switch to smart when the threshold is exceeded.
        if (mode === "auto" && autoFallback && estimatedTokens > AUTO_THRESHOLD_TOKENS) {
          if (!autoAdvisoryLogged) {
            autoAdvisoryLogged = true
            console.warn(
              `[system-prompt-rules] Auto fallback: rules total ~${estimatedTokens} tokens ` +
                `(threshold: ${AUTO_THRESHOLD_TOKENS}). Switching to smart mode.`,
            )
          }
          await injectSmartRules(directory, rulesCache, ev.system)
          return
        }

        // "all" and "auto" (no fallback) modes: inject everything.
        injectSystemBlockV2(ev.system, BLOCK_NAME, allRulesContent)

        // Auto mode advisory: warn once when rules exceed the threshold.
        if (mode === "auto" && !autoAdvisoryLogged && estimatedTokens > AUTO_THRESHOLD_TOKENS) {
          autoAdvisoryLogged = true
          console.warn(
            `[system-prompt-rules] Auto advisory: rules total ~${estimatedTokens} tokens ` +
              `(threshold: ${AUTO_THRESHOLD_TOKENS}). Consider switching to "smart" mode.`,
          )
        }
      } catch {
        // Graceful degradation — never break the session.
      }
    })
  },
}
