/**
 * model-router: epistemic tier classification, gateway headers, direct-provider
 * reasoning effort, fail-open behavior and three-copy parity.
 *
 * Run: npx tsx tests/plugin/model-router.test.ts
 */

import routerPlugin from "../../.opencode/plugin/model-router.ts"
import { classifyTier } from "../../.opencode/plugin/lib/tier.ts"
import { createHash } from "node:crypto"
import { existsSync, mkdirSync, readFileSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

const REPO = join(import.meta.dirname, "..", "..")
const ROOT = join(tmpdir(), `model-router-${process.pid}-${Date.now()}`)

type Hook = (...args: any[]) => Promise<void>
type Factory = (
  input: { directory: string; agent?: string; sessionID?: string },
  options?: unknown,
) => Promise<Record<string, any>>

const factory = routerPlugin as unknown as Factory

let passed = 0
let failed = 0

function assert(condition: boolean, msg: string) {
  if (condition) {
    passed++
    console.log(`  ✓ ${msg}`)
  } else {
    failed++
    console.error(`  ✗ ${msg}`)
  }
}

let dirSeq = 0
function freshDir(): string {
  const dir = join(ROOT, `p${dirSeq++}`)
  mkdirSync(dir, { recursive: true })
  return dir
}

interface ModelSpec {
  providerID: string
  modelID?: string
}

function hookInput(spec: ModelSpec, opts: { agent?: string; sessionID?: string; text?: string; parts?: unknown[] } = {}) {
  const message = opts.parts
    ? { parts: opts.parts }
    : { parts: [{ type: "text", text: opts.text ?? "" }] }
  return {
    sessionID: opts.sessionID ?? "sess-1",
    agent: opts.agent ?? "sisyphus",
    model: { providerID: spec.providerID, id: spec.modelID ?? "some-model" },
    provider: {},
    message,
  }
}

async function paramsHook(plugin: Record<string, any>, input: unknown) {
  const output: any = { temperature: 0.7, topP: 1, topK: 0, maxOutputTokens: undefined, options: {} }
  await (plugin["chat.params"] as Hook)(input, output)
  return output
}

async function headersHook(plugin: Record<string, any>, input: unknown) {
  const output: any = { headers: {} }
  await (plugin["chat.headers"] as Hook)(input, output)
  return output
}

async function newPlugin(options: unknown = {}) {
  return factory({ directory: freshDir() }, options)
}

// ─── Classifier ───

function testClassifierTags() {
  console.log("\nTest 1: explicit tags map to tiers, source=tag, and beat the agent profile")

  const cases: Array<[string, string]> = [
    ["[R0] 快速处理", "system_0"],
    ["[R1] 看下这个", "system_1"],
    ["[R1.5] 做个方案", "system_1_5"],
    ["[R2] 认真分析", "system_2"],
    ["[R2+] 审计一下", "system_2_plus"],
    ["请 [r2] 小写也可以", "system_2"],
    ["深度思考这个问题", "system_2"],
    ["彻底想清楚", "system_2"],
    ["仔细想再做", "system_2"],
    ["快速直接做，修一下这个 bug", "system_0"],
    ["审计这个设计", "system_2_plus"],
    ["批判性审查这份提案", "system_2_plus"],
  ]
  for (const [text, tier] of cases) {
    const d = classifyTier({ agent: "oracle", text })
    assert(d.source === "tag" && d.tier === tier, `tag "${text}" → ${tier} (got ${d.source}/${d.tier})`)
  }
}

function testClassifierAgents() {
  console.log("\nTest 2: agent profile sets the base tier")

  const cases: Array<[string, string]> = [
    ["explore", "system_1"],
    ["librarian", "system_1"],
    ["multimodal-looker", "system_1"],
    ["oracle", "system_2"],
    ["prometheus", "system_2"],
    ["momus", "system_2"],
    ["metis", "system_2"],
    ["sisyphus", "system_1_5"],
    ["sisyphus-junior", "system_1_5"],
    ["hephaestus", "system_1_5"],
    ["atlas", "system_1_5"],
    ["totally-unknown-agent", "system_1_5"],
  ]
  for (const [agent, tier] of cases) {
    for (const text of ["", "普通请求，没有风险词"]) {
      const d = classifyTier({ agent, text })
      assert(d.source === "agent" && d.tier === tier, `agent ${agent} → ${tier} (got ${d.source}/${d.tier})`)
    }
  }
}

function testClassifierSignals() {
  console.log("\nTest 3: each signal raises the agent tier by exactly one step, capped at system_2")

  const singleSignals: Array<[string, string, Record<string, unknown>]> = [
    ["risk-cn", "risk", { text: "请删除这个文件" }],
    ["risk-en", "risk", { text: "deploy to production" }],
    ["conflict", "conflict", { text: "两份资料互相矛盾，哪个对？" }],
    ["length", "length", { text: "x".repeat(1600) }],
    ["attachments", "attachments", { text: "看一下", attachments: 3 }],
  ]
  for (const [label, code, extra] of singleSignals) {
    const d = classifyTier({ agent: "explore", ...extra })
    assert(d.tier === "system_1_5", `${label}: system_1 raised to system_1_5 (got ${d.tier})`)
    assert(d.source === "signal" && d.reasons.includes(code), `${label}: source=signal, reasons include ${code}`)
  }

  const two = classifyTier({ agent: "explore", text: "删除并部署到生产", attachments: 4 })
  assert(two.tier === "system_1_5", `two signals still raise only one step (got ${two.tier})`)
  assert(two.reasons.length >= 2, `two signals record multiple reason codes (${two.reasons.join(",")})`)

  const atTwo = classifyTier({ agent: "oracle", text: "删除并部署到生产" })
  assert(atTwo.tier === "system_2", `agent already at system_2 is not raised (got ${atTwo.tier})`)
  assert(atTwo.source === "agent", `no raise → source stays agent (got ${atTwo.source})`)

  const mid = classifyTier({ agent: "sisyphus", text: "迁移数据库" })
  assert(mid.tier === "system_2" && mid.source === "signal", `system_1_5 + risk → system_2 (got ${mid.tier}/${mid.source})`)
}

async function testEffortMapping() {
  console.log("\nTest 4: direct-provider effort is always valid for the family")

  const valid: Record<string, string[]> = {
    glm: ["low", "high", "max"],
    kimi: ["low", "high", "max"],
    deepseek: ["none", "low", "high", "max"],
  }
  const specs: Array<[string, string]> = [
    ["zhipu", "glm-5.4"],
    ["bigmodel", "glm-5.3-flash"],
    ["moonshot", "kimi-k3.1-pro"],
    ["kimi", "kimi-k3"],
    ["deepseek", "deepseek-v4.1-flash"],
  ]

  for (const [provider, model] of specs) {
    const family = provider.includes("glm") || provider === "zhipu" || provider === "bigmodel"
      ? "glm"
      : provider.includes("kimi") || provider === "moonshot"
        ? "kimi"
        : "deepseek"
    for (const [agent, expected] of [["explore", "low"], ["oracle", "high"]] as Array<[string, string]>) {
      const plugin = await newPlugin()
      const out = await paramsHook(plugin, hookInput({ providerID: provider, modelID: model }, { agent }))
      const written = out.options.reasoningEffort
      assert(valid[family].includes(written), `${family}: ${agent} writes valid "${written}"`)
      assert(written === expected, `${family}: ${agent} keeps ${expected} (got ${written})`)
      if (family !== "deepseek") assert(written !== "none", `${family}: never produces none`)
    }

    // medium (default agent) → fallback high by default
    const p1 = await newPlugin()
    const o1 = await paramsHook(p1, hookInput({ providerID: provider, modelID: model }))
    assert(o1.options.reasoningEffort === "high", `${family}: medium → high fallback (got ${o1.options.reasoningEffort})`)

    // medium → fallback low when configured
    const p2 = await newPlugin({ mediumFallback: "low" })
    const o2 = await paramsHook(p2, hookInput({ providerID: provider, modelID: model }))
    assert(o2.options.reasoningEffort === "low", `${family}: medium → low fallback when configured (got ${o2.options.reasoningEffort})`)
  }

  for (const spec of [
    { providerID: "anthropic", modelID: "claude-sonnet-5.5" },
    { providerID: "openai", modelID: "gpt-5" },
    { providerID: "other", modelID: "mystery-model" },
  ]) {
    const plugin = await newPlugin()
    const out = await paramsHook(plugin, hookInput(spec))
    assert(!("reasoningEffort" in out.options), `${spec.providerID}/${spec.modelID}: output untouched`)
  }
}

async function testGatewayMode() {
  console.log("\nTest 5: gateway provider gets tier headers and leaves params untouched")

  const plugin = await newPlugin()
  const input = hookInput({ providerID: "Harness", modelID: "auto" }, { agent: "sisyphus", sessionID: "sess-g", text: "[R2] 深入分析" })

  const params = await paramsHook(plugin, input)
  assert(!("reasoningEffort" in params.options), "gateway: chat.params leaves options untouched")

  const headers = await headersHook(plugin, input)
  assert(headers.headers["X-Harness-Tier"] === "system_2", "gateway: X-Harness-Tier set")
  assert(headers.headers["X-Harness-Agent-Id"] === "sisyphus", "gateway: X-Harness-Agent-Id set to agent")
  assert(headers.headers["X-Harness-Session-Id"] === "sess-g", "gateway: X-Harness-Session-Id set")
  assert(headers.headers["X-Harness-Effort"] === "high", "tag tier: X-Harness-Effort present and high")

  const effortCases: Array<[string, string]> = [
    ["[R0] 快速", "low"],
    ["[R1] 看一眼", "low"],
    ["[R1.5] 方案", "medium"],
    ["[R2] 分析", "high"],
    ["[R2+] 审计", "high"],
  ]
  for (const [text, effort] of effortCases) {
    const h = await headersHook(plugin, hookInput({ providerID: "harness", modelID: "auto" }, { text }))
    assert(h.headers["X-Harness-Effort"] === effort, `gateway: ${text} → effort ${effort}`)
  }

  const plain = await headersHook(plugin, hookInput({ providerID: "harness", modelID: "auto" }, { agent: "oracle", text: "普通分析" }))
  assert(!("X-Harness-Effort" in plain.headers), "agent-based tier: no X-Harness-Effort header")
  assert(plain.headers["X-Harness-Tier"] === "system_2", "agent-based tier: X-Harness-Tier still set")
}

async function testDirectHeadersUntouched() {
  console.log("\nTest 6: direct provider leaves headers untouched and writes effort")

  const plugin = await newPlugin()
  const input = hookInput({ providerID: "deepseek", modelID: "deepseek-v4.1-flash" }, { agent: "oracle", text: "[R2+] 审计" })
  const params = await paramsHook(plugin, input)
  const headers = await headersHook(plugin, input)
  assert(params.options.reasoningEffort === "high", "direct: effort written (tag wins, high)")
  assert(Object.keys(headers.headers).length === 0, "direct: headers untouched")
}

async function testDecisionLog() {
  console.log("\nTest 7: one JSON decision line per request; write failures are swallowed")

  const dir = freshDir()
  const plugin = await factory({ directory: dir }, {})
  await headersHook(plugin, hookInput({ providerID: "harness", modelID: "auto" }, { agent: "sisyphus", sessionID: "sess-log", text: "[R1.5] 方案" }))
  const path = join(dir, ".petfish", "router-decisions.jsonl")
  assert(existsSync(path), "decision log file created")
  const lines = readFileSync(path, "utf-8").trim().split(/\r?\n/).filter(Boolean)
  assert(lines.length === 1, `one JSON line per request (got ${lines.length})`)
  const entry = JSON.parse(lines[0])
  assert(entry.tier === "system_1_5" && entry.source === "tag" && entry.mode === "gateway", `log fields correct: ${JSON.stringify(entry)}`)
  assert(entry.effort === "medium", `log effort sent = medium (got ${entry.effort})`)

  // A directory that cannot be created must not throw.
  const plugin2 = await factory({ directory: "\u0000invalid" }, {})
  let threw = false
  try {
    await headersHook(plugin2, hookInput({ providerID: "harness", modelID: "auto" }, { text: "[R2] x" }))
  } catch {
    threw = true
  }
  assert(!threw, "log write failure is swallowed")
}

async function testMalformedNeverThrows() {
  console.log("\nTest 8: malformed input never throws")

  for (const agent of [undefined, "", "sisyphus"]) {
    let threw = false
    try {
      const d = classifyTier({ agent, text: undefined })
      assert(typeof d.tier === "string", `classifyTier({agent:${agent}}) returns a tier`)
    } catch {
      threw = true
    }
    assert(!threw, `classifier tolerates agent=${String(agent)}`)
  }

  const plugin = await newPlugin()
  const cases: unknown[] = [
    {},
    { model: {} },
    { model: null, message: null },
    { sessionID: "x", agent: "explore", model: { providerID: "harness", id: "m" } },
    { sessionID: "x", agent: "explore", model: { providerID: "zhipu", id: "glm-5.4" }, message: { parts: [null, 7, {}] } },
    { message: { parts: "not-an-array" } },
  ]
  for (const input of cases) {
    let threw = false
    try {
      await paramsHook(plugin, input)
      await headersHook(plugin, input)
    } catch {
      threw = true
    }
    assert(!threw, `hooks tolerate malformed input: ${JSON.stringify(input)}`)
  }

  let threw = false
  try {
    await (plugin["chat.message"] as Hook | undefined)?.({ sessionID: "x" }, {})
  } catch {
    threw = true
  }
  assert(!threw, "chat.message tolerates missing parts")
}

function sha256(path: string): string {
  return createHash("sha256").update(readFileSync(path)).digest("hex")
}

function testCopyParity() {
  console.log("\nTest 9: new files are byte-identical across the three plugin trees")

  const entries: Array<{ file: string; roots: string[] }> = [
    {
      file: "model-router.ts",
      roots: [
        join(REPO, "lib", "plugin"),
        join(REPO, ".opencode", "plugin"),
        join(REPO, "packs", "core", "petfish-companion-skill", ".opencode", "plugin"),
      ],
    },
    {
      file: "tier.ts",
      roots: [
        join(REPO, "lib", "plugin", "lib"),
        join(REPO, ".opencode", "plugin", "lib"),
        join(REPO, "packs", "core", "petfish-companion-skill", ".opencode", "plugin", "lib"),
      ],
    },
  ]
  for (const entry of entries) {
    const digests = new Map<string, string>()
    for (const root of entry.roots) {
      const path = join(root, entry.file)
      if (!existsSync(path)) {
        assert(false, `${entry.file}: missing copy at ${path}`)
        continue
      }
      digests.set(path, sha256(path))
    }
    assert(digests.size === 3 && new Set(digests.values()).size === 1, `${entry.file}: all 3 copies identical`)
  }
}

async function main() {
  console.log("=== model-router tests ===")
  mkdirSync(ROOT, { recursive: true })

  testClassifierTags()
  testClassifierAgents()
  testClassifierSignals()
  await testEffortMapping()
  await testGatewayMode()
  await testDirectHeadersUntouched()
  await testDecisionLog()
  await testMalformedNeverThrows()
  testCopyParity()

  rmSync(ROOT, { recursive: true, force: true })

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
