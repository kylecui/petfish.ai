/**
 * Epistemic tier classifier — pure, dependency-free.
 *
 * Tiers describe how much deliberation a request deserves. An explicit user
 * tag always wins; otherwise the agent profile sets the base; task signals may
 * raise the agent-based tier by exactly one step, never above system_2.
 */

export type Tier =
  | "system_0"
  | "system_1"
  | "system_1_5"
  | "system_2"
  | "system_2_plus"

export type TierSource = "tag" | "agent" | "signal"

/** Lower tiers first; index arithmetic drives one-step escalation. */
export const TIER_ORDER: Tier[] = [
  "system_0",
  "system_1",
  "system_1_5",
  "system_2",
  "system_2_plus",
]

export type BaseEffort = "low" | "medium" | "high"

/** Base reasoning effort per tier (the gateway maps these to its own values). */
export const BASE_EFFORT: Record<Tier, BaseEffort> = {
  system_0: "low",
  system_1: "low",
  system_1_5: "medium",
  system_2: "high",
  system_2_plus: "high",
}

export interface TierInput {
  agent?: string
  text?: string
  /** Number of file attachments on the latest user turn (default 0). */
  attachments?: number
}

export interface TierDecision {
  tier: Tier
  source: TierSource
  reasons: string[]
}

const BRACKET_TAGS: Array<{ pattern: RegExp; tier: Tier; code: string }> = [
  { pattern: /\[R2\+]/i, tier: "system_2_plus", code: "tag:R2+" },
  { pattern: /\[R2]/i, tier: "system_2", code: "tag:R2" },
  { pattern: /\[R1\.5]/i, tier: "system_1_5", code: "tag:R1.5" },
  { pattern: /\[R1]/i, tier: "system_1", code: "tag:R1" },
  { pattern: /\[R0]/i, tier: "system_0", code: "tag:R0" },
]

const AUDIT_WORDS = ["审计", "批判性审查"]
const DEEP_WORDS = ["深度思考", "彻底想", "仔细想"]
const QUICK_WORDS = ["快速", "直接做"]

const RISK_RE =
  /删除|部署|生产|迁移|安全|权限|凭据|delete|deploy|production|migrate|security|credential|irreversible/i
const CONFLICT_RE = /矛盾|冲突|哪个对|contradict|conflicting/i

const AGENT_TIERS: Record<string, Tier> = {
  explore: "system_1",
  librarian: "system_1",
  "multimodal-looker": "system_1",
  oracle: "system_2",
  prometheus: "system_2",
  momus: "system_2",
  metis: "system_2",
}

const DEFAULT_AGENT_TIER: Tier = "system_1_5"
const SIGNAL_CEILING: Tier = "system_2"

function normalizeAgent(agent: string | undefined): string {
  if (typeof agent !== "string") return ""
  const stripped = agent.replace(/\u200B|\u200C|\u200D|\uFEFF|\u2060/g, "")
  const normalized = stripped.toLowerCase().trim()
  const separator = normalized.indexOf(" - ")
  return separator > 0 ? normalized.slice(0, separator).trim() : normalized
}

function tierIndex(tier: Tier): number {
  return TIER_ORDER.indexOf(tier)
}

interface TagMatch {
  tier: Tier
  code: string
}

function detectTag(text: string): TagMatch | null {
  let best: TagMatch | null = null
  const consider = (match: TagMatch): void => {
    best = best === null || tierIndex(match.tier) > tierIndex(best.tier) ? match : best
  }

  for (const tag of BRACKET_TAGS) {
    if (tag.pattern.test(text)) consider({ tier: tag.tier, code: tag.code })
  }
  if (AUDIT_WORDS.some((word) => text.includes(word))) {
    consider({ tier: "system_2_plus", code: "tag:audit" })
  }
  if (DEEP_WORDS.some((word) => text.includes(word))) {
    consider({ tier: "system_2", code: "tag:deep" })
  }
  if (QUICK_WORDS.every((word) => text.includes(word))) {
    consider({ tier: "system_0", code: "tag:quick" })
  }
  return best
}

function agentTier(agent: string): Tier {
  return AGENT_TIERS[agent] ?? DEFAULT_AGENT_TIER
}

export function classifyTier(input: TierInput = {}): TierDecision {
  const text = typeof input.text === "string" ? input.text : ""
  const agent = normalizeAgent(input.agent)

  // 1. Explicit tag wins outright.
  const tag = detectTag(text)
  if (tag) {
    return { tier: tag.tier, source: "tag", reasons: [tag.code] }
  }

  // 2. Agent profile sets the base tier.
  const base = agentTier(agent)
  const agentCode = `agent:${base}`

  // 3. Signals may raise by one step, never above the ceiling.
  if (tierIndex(base) >= tierIndex(SIGNAL_CEILING)) {
    return { tier: base, source: "agent", reasons: [agentCode] }
  }

  const reasons: string[] = []
  if (RISK_RE.test(text)) reasons.push("risk")
  if (CONFLICT_RE.test(text)) reasons.push("conflict")
  if (text.length > 1500) reasons.push("length")
  const attachments = typeof input.attachments === "number" && Number.isFinite(input.attachments)
    ? input.attachments
    : 0
  if (attachments >= 3) reasons.push("attachments")

  if (reasons.length === 0) {
    return { tier: base, source: "agent", reasons: [agentCode] }
  }

  // base is strictly below the ceiling here, so one step can never overshoot it.
  const tier = TIER_ORDER[tierIndex(base) + 1]
  return { tier, source: "signal", reasons }
}
