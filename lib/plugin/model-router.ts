/**
 * model-router — V1 epistemic tier classification and provider-aware effort.
 *
 * Two delivery paths for the same decision:
 *   - gateway provider (default `harness`): never touch `chat.params`; add
 *     `X-Harness-*` headers so the gateway owns model/effort routing.
 *   - direct provider (glm/zhipu/bigmodel, kimi/moonshot, deepseek): write a
 *     reasoning effort that is valid for that family into
 *     `output.options.reasoningEffort`.
 *
 * Fail open: no hook throws, and the model/provider/temperature are never
 * touched. `enabled: false` registers nothing.
 *
 * Config via the plugin tuple in opencode.json:
 *   [".../model-router.ts", { "enabled": true, "gatewayProviders": ["harness"],
 *     "mediumFallback": "high", "log": true }]
 */

import type { Plugin } from "@opencode-ai/plugin"
import { appendFile, mkdir } from "node:fs/promises"
import { join } from "node:path"
import { BASE_EFFORT, classifyTier, type Tier, type TierDecision } from "./lib/tier"

interface RouterOptions {
  enabled?: boolean
  gatewayProviders?: string[]
  mediumFallback?: "high" | "low"
  log?: boolean
}

type Effort = "none" | "low" | "medium" | "high" | "max"
type Family = "glm" | "kimi" | "deepseek"

const VALID_EFFORTS: Record<Family, Effort[]> = {
  glm: ["low", "high", "max"],
  kimi: ["low", "high", "max"],
  deepseek: ["none", "low", "high", "max"],
}

const DEFAULT_GATEWAY_PROVIDERS = ["harness"]
const DEFAULT_MEDIUM_FALLBACK: "high" | "low" = "high"

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>
  }
  return null
}

/** Pull the latest user text + attachment count out of a loose message shape. */
function textFrom(value: unknown): { text: string; attachments: number } {
  if (typeof value === "string") return { text: value, attachments: 0 }
  if (Array.isArray(value)) return textFromParts(value)
  const record = asRecord(value)
  if (!record) return { text: "", attachments: 0 }
  if (Array.isArray(record.parts)) return textFromParts(record.parts)
  if (typeof record.text === "string") return { text: record.text, attachments: 0 }
  if (typeof record.content === "string") return { text: record.content, attachments: 0 }
  return { text: "", attachments: 0 }
}

function textFromParts(parts: unknown[]): { text: string; attachments: number } {
  const chunks: string[] = []
  let attachments = 0
  for (const part of parts) {
    const record = asRecord(part)
    if (!record) continue
    if (record.type === "file" || record.type === "image") attachments++
    if (typeof record.text === "string") chunks.push(record.text)
  }
  return { text: chunks.join("\n"), attachments }
}

function familyOf(providerID: string, modelID: string): Family | null {
  const haystack = `${providerID} ${modelID}`.toLowerCase()
  if (/glm|zhipu|bigmodel/.test(haystack)) return "glm"
  if (/kimi|moonshot/.test(haystack)) return "kimi"
  if (/deepseek/.test(haystack)) return "deepseek"
  return null
}

function normalizeFallback(value: unknown): "high" | "low" {
  return value === "low" ? "low" : DEFAULT_MEDIUM_FALLBACK
}

/** Map the tier's base effort into the family's valid set. */
function mapEffort(family: Family, tier: Tier, fallback: "high" | "low"): Effort {
  const base = BASE_EFFORT[tier] as Effort
  const candidate = base === "medium" ? fallback : base
  const valid = VALID_EFFORTS[family]
  return valid.includes(candidate) ? candidate : fallback
}

/** The gateway accepts minimal|low|medium|high; tags map onto that set. */
function gatewayEffort(tier: Tier): "low" | "medium" | "high" {
  if (tier === "system_1_5") return "medium"
  if (tier === "system_2" || tier === "system_2_plus") return "high"
  return "low"
}

type Mode = "gateway" | "direct" | "untouched"

interface Resolved {
  agent: string
  sessionID: string
  providerID: string
  modelID: string
  decision: TierDecision
  mode: Mode
  effort: Effort | null
}

const plugin: Plugin = async ({ directory }, options) => {
  const opts = (options ?? {}) as RouterOptions
  if (opts.enabled === false) return { name: "model-router" }

  const gatewayProviders = new Set(
    (Array.isArray(opts.gatewayProviders) && opts.gatewayProviders.length
      ? opts.gatewayProviders
      : DEFAULT_GATEWAY_PROVIDERS
    ).map((provider) => String(provider).toLowerCase()),
  )
  const mediumFallback = normalizeFallback(opts.mediumFallback)
  const logEnabled = opts.log !== false

  // chat.message gives us the real user parts before chat.params/headers run;
  // chat.params' typed `message` may not carry parts on every OpenCode build.
  const captures = new Map<string, { text: string; attachments: number }>()

  function resolve(input: unknown): Resolved {
    const record = asRecord(input) ?? {}
    const model = asRecord(record.model) ?? {}
    const providerID = String(model.providerID ?? "").toLowerCase()
    const modelID = String(model.id ?? model.modelID ?? "").toLowerCase()
    const agent = typeof record.agent === "string" ? record.agent : ""
    const sessionID = typeof record.sessionID === "string" ? record.sessionID : ""

    const fromMessage = textFrom(record.message)
    const fromParts = textFrom(record.parts)
    const captured = captures.get(sessionID)
    const text = fromMessage.text || fromParts.text || captured?.text || ""
    const attachments = Math.max(
      fromMessage.attachments,
      fromParts.attachments,
      captured?.attachments ?? 0,
    )

    const decision = classifyTier({ agent, text, attachments })
    const family = familyOf(providerID, modelID)

    let mode: Mode = "untouched"
    let effort: Effort | null = null
    if (gatewayProviders.has(providerID)) {
      mode = "gateway"
      effort = decision.source === "tag" ? gatewayEffort(decision.tier) : null
    } else if (family) {
      mode = "direct"
      effort = mapEffort(family, decision.tier, mediumFallback)
    }

    return { agent, sessionID, providerID, modelID, decision, mode, effort }
  }

  async function writeDecision(resolved: Resolved): Promise<void> {
    if (!logEnabled) return
    try {
      const stateDir = join(directory, ".petfish")
      await mkdir(stateDir, { recursive: true })
      const entry = {
        ts: new Date().toISOString(),
        sessionID: resolved.sessionID,
        agent: resolved.agent,
        provider: resolved.providerID,
        model: resolved.modelID,
        tier: resolved.decision.tier,
        source: resolved.decision.source,
        reasons: resolved.decision.reasons,
        mode: resolved.mode,
        effort: resolved.effort,
      }
      await appendFile(join(stateDir, "router-decisions.jsonl"), `${JSON.stringify(entry)}\n`, "utf-8")
    } catch {
      // Telemetry is best-effort; never break the request.
    }
  }

  return {
    name: "model-router",

    "chat.message": async (input, output) => {
      try {
        const record = asRecord(input) ?? {}
        const sessionID = typeof record.sessionID === "string" ? record.sessionID : ""
        const message = asRecord(output) ?? {}
        captures.set(sessionID, textFrom(message.parts))
      } catch {
        // Capture is best-effort.
      }
    },

    "chat.params": async (input, output) => {
      try {
        const resolved = resolve(input)
        if (resolved.mode !== "direct" || resolved.effort === null) return
        const out = asRecord(output)
        if (!out) return
        const optionsRecord = asRecord(out.options)
        if (optionsRecord) {
          optionsRecord.reasoningEffort = resolved.effort
        } else {
          out.options = { reasoningEffort: resolved.effort }
        }
      } catch {
        // Fail open.
      }
    },

    "chat.headers": async (input, output) => {
      try {
        const resolved = resolve(input)
        if (resolved.mode === "gateway") {
          const out = asRecord(output)
          if (out) {
            const headers = asRecord(out.headers)
            const target = headers ?? {}
            target["X-Harness-Tier"] = resolved.decision.tier
            target["X-Harness-Agent-Id"] = resolved.agent
            target["X-Harness-Session-Id"] = resolved.sessionID
            if (resolved.decision.source === "tag") {
              target["X-Harness-Effort"] = gatewayEffort(resolved.decision.tier)
            }
            if (!headers) out.headers = target
          }
        }
        await writeDecision(resolved)
      } catch {
        // Fail open.
      }
    },
  }
}

export default plugin
