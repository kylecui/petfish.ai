/**
 * model-router — OpenCode v2 adapter.
 *
 * Behavioural mirror of `lib/plugin/model-router.ts` (v1 @ bd0fc6a): epistemic
 * tier classification with two delivery paths for the same decision:
 *   - gateway provider (default `harness`): never touch request options; set
 *     `X-Harness-*` headers on `model.request` so the gateway owns routing.
 *   - direct provider (glm/zhipu/bigmodel, kimi/moonshot, deepseek): write a
 *     family-valid effort into `ev.options.reasoningEffort` on `context`.
 *
 * Fail open: no hook throws. `enabled: false` registers nothing.
 *
 * v2 differences from v1 are hook plumbing only:
 *   - `setup(ctx)`; directory from `ctx.location`; options from `ctx.options`.
 *   - user text captured on `session.prompt` (`ev.prompt`), keyed by sessionID.
 *   - `context` reads `ev.model.providerID` / `ev.model.id` (NOT `modelID`).
 *   - `model.request` mutates `ev.headers`; never rebinds.
 *
 * No runtime import of `@opencode/plugin`.
 */

import { appendFile, mkdir } from "node:fs/promises"
import { join } from "node:path"
import {
  extractPromptText,
  type V2Context,
  type V2ModelRef,
  type V2SessionContext,
  type V2SessionModelRequest,
  type V2SessionPrompt,
} from "../../lib/v2-helpers"
import { BASE_EFFORT, classifyTier, type Tier, type TierDecision } from "../../lib/tier"

interface RouterOptions {
  enabled?: boolean
  gatewayProviders?: string[]
  mediumFallback?: "high" | "low"
  log?: boolean
}

type Effort = "none" | "low" | "medium" | "high" | "max"
type Family = "glm" | "kimi" | "deepseek"
type Mode = "gateway" | "direct" | "untouched"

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

interface Resolved {
  agent: string
  sessionID: string
  providerID: string
  modelID: string
  decision: TierDecision
  mode: Mode
  effort: Effort | null
}

export default {
  id: "petfish-model-router",

  async setup(ctx: V2Context): Promise<void> {
    const directory = ctx.location?.directory || process.cwd()
    const opts = (ctx.options ?? {}) as RouterOptions
    if (opts.enabled === false) return

    const gatewayProviders = new Set(
      (Array.isArray(opts.gatewayProviders) && opts.gatewayProviders.length
        ? opts.gatewayProviders
        : DEFAULT_GATEWAY_PROVIDERS
      ).map((provider) => String(provider).toLowerCase()),
    )
    const mediumFallback = normalizeFallback(opts.mediumFallback)
    const logEnabled = opts.log !== false

    // `session.prompt` gives us the real user text before the request is built.
    const captures = new Map<string, { text: string; attachments: number }>()

    function resolve(model: V2ModelRef | undefined, agent: string, sessionID: string): Resolved {
      const providerID = String(model?.providerID ?? "").toLowerCase()
      const modelID = String(model?.id ?? "").toLowerCase()
      const captured = captures.get(sessionID)
      const text = captured?.text ?? ""
      const attachments = captured?.attachments ?? 0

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
        const stateDir = join(directory, ".petfish")
        await mkdir(stateDir, { recursive: true })
        await appendFile(join(stateDir, "router-decisions.jsonl"), `${JSON.stringify(entry)}\n`, "utf-8")
      } catch {
        // Telemetry is best-effort; never break the request.
      }
    }

    // Capture user text per session.
    await ctx.session.hook("prompt", (ev: V2SessionPrompt): void => {
      try {
        captures.set(ev?.sessionID ?? "", {
          text: extractPromptText(ev?.prompt as V2SessionPrompt["prompt"]),
          attachments: ev?.prompt?.files?.length ?? 0,
        })
      } catch {
        // Capture is best-effort.
      }
    })

    // Direct providers: write a family-valid reasoning effort into options.
    await ctx.session.hook("context", async (ev: V2SessionContext): Promise<void> => {
      try {
        const resolved = resolve(ev.model, ev.agent, ev.sessionID)
        if (resolved.mode === "direct" && resolved.effort !== null) {
          ev.options["reasoningEffort"] = resolved.effort
        }
        await writeDecision(resolved)
      } catch {
        // Fail open.
      }
    })

    // Gateway providers: emit tier headers. Direct providers get nothing here.
    await ctx.session.hook("model.request", (ev: V2SessionModelRequest): void => {
      try {
        const resolved = resolve(ev.model, ev.agent, ev.sessionID)
        if (resolved.mode !== "gateway") return
        const headers = ev.headers ?? (ev.headers = {})
        headers["X-Harness-Tier"] = resolved.decision.tier
        headers["X-Harness-Agent-Id"] = resolved.agent
        headers["X-Harness-Session-Id"] = resolved.sessionID
        if (resolved.decision.source === "tag" && resolved.effort) {
          headers["X-Harness-Effort"] = resolved.effort
        }
      } catch {
        // Fail open.
      }
    })
  },
}
