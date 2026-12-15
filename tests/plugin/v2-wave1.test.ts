/**
 * Wave 1 v2 plugin tests — drive `setup(mockCtx)` for all four active Wave 1
 * OpenCode v2 adapters and prove they mirror the v1 behaviour at bd0fc6a.
 *
 * Coverage (Plan §5 Wave 1.4):
 *   - enabled/disabled gates (enabled:false -> 0 hooks, 0 files)
 *   - system-prompt-rules: all / smart / auto modes, empty dir inertness,
 *     smart early-return strips a stale block, D57 double-call idempotency
 *   - companion-gateway: mode / failure-signal / done-gate / retry-guard
 *     sections, execute.after retry counter, dispatch tracking, D57 idempotency
 *   - governance: heartbeat runtime:"v2", orchestrator charter+routing vs
 *     delegate non-injection, read-budget exhaustion throws (strict), write and
 *     mutating-bash blocks throw, warn permits, off permits, unknown/missing
 *     agent fails closed to delegate, D57 idempotency
 *   - model-router: direct glm/kimi/deepseek write reasoningEffort with NO
 *     X-Harness-* headers, gateway provider sets all four X-Harness-* headers,
 *     JSONL telemetry, fail-open on malformed input
 *   - three-copy contract: lib/plugin/v2 mirrors .opencode/plugin/v2, all carry
 *     `export default`, none import @opencode/plugin at runtime
 *
 * Run: npx --yes tsx tests/plugin/v2-wave1.test.ts
 */

import sprPlugin from "../../lib/plugin/v2/system-prompt-rules/index.ts"
import gatewayPlugin from "../../lib/plugin/v2/companion-gateway/index.ts"
import governancePlugin from "../../lib/plugin/v2/governance/index.ts"
import routerPlugin from "../../lib/plugin/v2/model-router/index.ts"
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"

const REPO = join(import.meta.dirname, "..", "..")
const ROOT = join(tmpdir(), `v2-wave1-${process.pid}-${Date.now()}`)

// ---------------------------------------------------------------------------
// Harness
// ---------------------------------------------------------------------------

let passed = 0
let failed = 0

function assert(condition: boolean, message: string): void {
  if (condition) {
    passed++
    console.log(`  ✓ ${message}`)
  } else {
    failed++
    console.error(`  ✗ ${message}`)
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  const ok = JSON.stringify(actual) === JSON.stringify(expected)
  assert(ok, `${message}${ok ? "" : ` (expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)})`}`)
}

let dirSeq = 0
function freshDir(): string {
  const dir = join(ROOT, `d${dirSeq++}`)
  mkdirSync(dir, { recursive: true })
  return dir
}

let sidSeq = 0
function sid(): string {
  return `s-${sidSeq++}`
}

/** Write a file, creating parent directories. */
function put(dir: string, relPath: string, content: string): void {
  const path = join(dir, relPath)
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, content)
}

function readJson(dir: string, relPath: string): any {
  return JSON.parse(readFileSync(join(dir, relPath), "utf-8"))
}

type HookFn = (ev: any) => any
interface Hooks {
  session: Record<string, HookFn[]>
  tool: Record<string, HookFn[]>
  shell: Record<string, HookFn[]>
}

interface MockCtx {
  location: { directory: string }
  options: Record<string, unknown>
  session: { hook: (name: string, cb: HookFn) => Promise<{ dispose: () => Promise<void> }>; context: () => Promise<unknown[]> }
  tool: { hook: (name: string, cb: HookFn) => Promise<{ dispose: () => Promise<void> }> }
  shell: { hook: (name: string, cb: HookFn) => Promise<{ dispose: () => Promise<void> }> }
}

function makeCtx(directory: string, options: Record<string, unknown> = {}): { ctx: MockCtx; hooks: Hooks } {
  const hooks: Hooks = { session: {}, tool: {}, shell: {} }
  const register = (bucket: Record<string, HookFn[]>, name: string, cb: HookFn) => {
    ;(bucket[name] ||= []).push(cb)
    return Promise.resolve({ dispose: async () => {} })
  }
  const ctx: MockCtx = {
    location: { directory },
    options,
    session: {
      hook: (name, cb) => register(hooks.session, name, cb),
      context: async () => [],
    },
    tool: { hook: (name, cb) => register(hooks.tool, name, cb) },
    shell: { hook: (name, cb) => register(hooks.shell, name, cb) },
  }
  return { ctx, hooks }
}

function hookCount(hooks: Hooks): number {
  const count = (bucket: Record<string, HookFn[]>) =>
    Object.values(bucket).reduce((total, list) => total + list.length, 0)
  return count(hooks.session) + count(hooks.tool) + count(hooks.shell)
}

async function runHook(hooks: Hooks, domain: keyof Hooks, name: string, ev: any): Promise<void> {
  const list = hooks[domain][name]
  if (!list || list.length === 0) throw new Error(`hook not registered: ${domain}/${name}`)
  for (const cb of list) await cb(ev)
}

// ---------------------------------------------------------------------------
// Event / directory fixtures
// ---------------------------------------------------------------------------

function textMsg(role: string, text: string) {
  return { role, content: [{ type: "text", text }] }
}

function ctxEvent(over: Record<string, any> = {}): any {
  return {
    sessionID: sid(),
    model: { id: "some-model", providerID: "harness" },
    system: [] as any[],
    messages: [] as any[],
    options: {} as Record<string, any>,
    agent: "sisyphus",
    tools: {},
    ...over,
  }
}

function promptEvent(over: Record<string, any> = {}): any {
  return {
    sessionID: sid(),
    messageID: "m-1",
    prompt: { text: "" },
    delivery: "steer",
    ...over,
  }
}

function modelRequestEvent(over: Record<string, any> = {}): any {
  return {
    sessionID: sid(),
    agent: "sisyphus",
    model: { id: "some-model", providerID: "harness" },
    kind: "primary",
    headers: {} as Record<string, string>,
    ...over,
  }
}

function startWrapper(name: string): string {
  return `<!-- petfish-plugin:${name}:start -->`
}
function endWrapper(name: string): string {
  return `<!-- petfish-plugin:${name}:end -->`
}
function countWrappers(system: any[], name: string): number {
  const start = startWrapper(name)
  const end = endWrapper(name)
  return system.filter(
    (part) => part && part.type === "text" && part.text.startsWith(start) && part.text.endsWith(end),
  ).length
}
function systemText(system: any[]): string {
  return system.map((part) => (part && part.type === "text" ? part.text : "")).join("\n")
}

// ===========================================================================
// 1. Enabled / disabled gates
// ===========================================================================

async function testEnableGates(): Promise<void> {
  console.log("\nTest 1: enabled:false registers zero hooks and writes zero files")

  // system-prompt-rules has no `enabled` option in v1; an empty rules dir is its
  // inertness condition.
  {
    const { ctx, hooks } = makeCtx(freshDir(), {})
    await sprPlugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, "system-prompt-rules: empty rules dir registers no hooks")
  }

  for (const [name, plugin] of [
    ["companion-gateway", gatewayPlugin],
    ["governance", governancePlugin],
    ["model-router", routerPlugin],
  ] as const) {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, { enabled: false })
    await plugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, `${name}: enabled:false registers no hooks`)
    assert(!existsSync(join(dir, ".petfish")), `${name}: enabled:false writes no .petfish files`)
  }
}

// ===========================================================================
// 2. system-prompt-rules
// ===========================================================================

function seedRules(dir: string, files: Record<string, string>): void {
  for (const [name, body] of Object.entries(files)) {
    put(dir, `.opencode/agents-rules/${name}`, body)
  }
}

async function testSystemPromptRules(): Promise<void> {
  console.log("\nTest 2: system-prompt-rules modes")

  // all (default)
  {
    const dir = freshDir()
    seedRules(dir, { "a.md": "AAA-BODY", "b.md": "BBB-BODY" })
    const { ctx, hooks } = makeCtx(dir, {})
    await sprPlugin.setup(ctx as any)
    const ev = ctxEvent()
    await runHook(hooks, "session", "context", ev)
    const text = systemText(ev.system)
    assert(countWrappers(ev.system, "system-prompt-rules") === 1, "all: exactly one wrapper")
    assert(text.includes("AAA-BODY") && text.includes("BBB-BODY"), "all: both rule files injected")
    assert(text.includes("Pack-Specific Rules (Injected by Plugin)"), "all: canonical heading present")
  }

  // smart: only the topic-matched file
  {
    const dir = freshDir()
    seedRules(dir, { "course-skills.md": "COURSE-BODY", "other.md": "OTHER-BODY" })
    put(dir, ".petfish/fish-trail/topic-registry.json", JSON.stringify({ active_topic: "t1", topics: {} }))
    put(dir, ".petfish/fish-trail/topics/t1.json", JSON.stringify({ title: "course planning" }))
    const { ctx, hooks } = makeCtx(dir, { mode: "smart" })
    await sprPlugin.setup(ctx as any)
    const ev = ctxEvent()
    await runHook(hooks, "session", "context", ev)
    const text = systemText(ev.system)
    assert(countWrappers(ev.system, "system-prompt-rules") === 1, "smart: one wrapper")
    assert(text.includes("COURSE-BODY"), "smart: matching rule injected")
    assert(!text.includes("OTHER-BODY"), "smart: non-matching rule excluded")
    assert(text.includes("Smart-injected for topic: course planning"), "smart: topic heading present")
  }

  // smart early return strips a stale block
  {
    const dir = freshDir()
    seedRules(dir, { "course-skills.md": "COURSE-BODY" })
    // no topic registry on disk -> nothing matches
    const { ctx, hooks } = makeCtx(dir, { mode: "smart" })
    await sprPlugin.setup(ctx as any)
    const stale = `${startWrapper("system-prompt-rules")}STALE${endWrapper("system-prompt-rules")}`
    const ev = ctxEvent({ system: [{ type: "text", text: "BASE" }, { type: "text", text: stale }] })
    await runHook(hooks, "session", "context", ev)
    assert(countWrappers(ev.system, "system-prompt-rules") === 0, "smart: stale block removed on early return")
    assert(ev.system.length === 1 && ev.system[0].text === "BASE", "smart: unrelated part preserved")
  }

  // auto (no fallback) injects all below threshold
  {
    const dir = freshDir()
    seedRules(dir, { "a.md": "AAA-BODY" })
    const { ctx, hooks } = makeCtx(dir, { mode: "auto" })
    await sprPlugin.setup(ctx as any)
    const ev = ctxEvent()
    await runHook(hooks, "session", "context", ev)
    assert(systemText(ev.system).includes("AAA-BODY"), "auto: injects all when below threshold")
  }

  // D57 double-call idempotency
  {
    const dir = freshDir()
    seedRules(dir, { "a.md": "AAA-BODY" })
    const { ctx, hooks } = makeCtx(dir, {})
    await sprPlugin.setup(ctx as any)
    const ev = ctxEvent()
    const reference = ev.system
    await runHook(hooks, "session", "context", ev)
    const once = JSON.stringify(ev.system)
    await runHook(hooks, "session", "context", ev)
    assert(ev.system === reference, "all: system array reference never rebound")
    assert(once === JSON.stringify(ev.system), "all: second call is byte-identical (D57)")
    assert(countWrappers(ev.system, "system-prompt-rules") === 1, "all: still one wrapper after second call")
  }
}

// ===========================================================================
// 3. companion-gateway
// ===========================================================================

async function testCompanionGateway(): Promise<void> {
  console.log("\nTest 3: companion-gateway sections and retry counter")

  // mode / failure-signal / done-gate / retry-guard sections
  {
    const dir = freshDir()
    put(dir, ".opencode/project-mode.yaml", "depth: thorough\nrigor: true\n")
    put(dir, ".petfish/done/task1/contract.json", JSON.stringify({ outcome: "ship the feature" }))
    put(dir, ".petfish/gateway/retry-count.json", JSON.stringify({ count: 2, ts: Date.now() }))
    const { ctx, hooks } = makeCtx(dir, {})
    await gatewayPlugin.setup(ctx as any)
    const ev = ctxEvent({
      messages: [textMsg("user", "please implement the thing"), textMsg("assistant", "Docker 部署失败 error")],
    })
    await runHook(hooks, "session", "context", ev)
    const text = systemText(ev.system)
    assert(countWrappers(ev.system, "companion-gateway") === 1, "one gateway wrapper")
    assert(text.includes("**Mode**: depth=thorough, rigor=true"), "mode section reads project-mode.yaml")
    assert(text.includes("Failure Signal") && text.includes("deploy"), "failure signal maps to deploy pack")
    assert(text.includes("[done-gate] 开放契约未过门") && text.includes("task1"), "open done-gate contract surfaced")
    assert(text.includes("RETRY GUARD") && text.includes("2 consecutive"), "retry guard reflects count 2")
    assert(text.includes("Web-Grounding"), "web-grounding reminder always present")
  }

  // execute.after retry counter: error +, error +, completed -> 0
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, {})
    await gatewayPlugin.setup(ctx as any)
    const base = { tool: "read", model: "m", codemode: false, sessionID: sid(), agent: "sisyphus", messageID: "m1", id: "c1", input: {} }
    await runHook(hooks, "tool", "execute.after", { ...base, status: "error", error: { message: "boom" } })
    assert(readJson(dir, ".petfish/gateway/retry-count.json").count === 1, "error increments retry count to 1")
    await runHook(hooks, "tool", "execute.after", { ...base, status: "error", error: { message: "boom" } })
    assert(readJson(dir, ".petfish/gateway/retry-count.json").count === 2, "second error increments to 2")
    await runHook(hooks, "tool", "execute.after", { ...base, status: "completed", result: { output: "ok" } })
    assert(readJson(dir, ".petfish/gateway/retry-count.json").count === 0, "success resets retry count to 0")
  }

  // dispatch tracking: task tool increments then a collected task_id decrements
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, {})
    await gatewayPlugin.setup(ctx as any)
    await runHook(hooks, "tool", "execute.after", {
      tool: "task",
      codemode: false,
      sessionID: sid(),
      agent: "sisyphus",
      messageID: "m1",
      id: "c1",
      input: { subagent_type: "explore" },
      status: "completed",
      result: { output: "background_task_id: abc123" },
    })
    const dispatch = readJson(dir, ".petfish/gateway/active-dispatch.json")
    assert(dispatch.pending === 0 && dispatch.completed === 1, "dispatch: pending decremented, completed incremented")
    assert(dispatch.lastSubagent === "explore", "dispatch: subagent_type tracked from ev.input")
  }

  // D57 double-call idempotency (message without intent verb, empty state)
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, {})
    await gatewayPlugin.setup(ctx as any)
    const ev = ctxEvent({ messages: [textMsg("user", "hello there"), textMsg("assistant", "")] })
    const reference = ev.system
    await runHook(hooks, "session", "context", ev)
    const once = JSON.stringify(ev.system)
    await runHook(hooks, "session", "context", ev)
    assert(ev.system === reference, "gateway: system array reference never rebound")
    assert(once === JSON.stringify(ev.system), "gateway: second call is byte-identical (D57)")
    assert(countWrappers(ev.system, "companion-gateway") === 1, "gateway: one wrapper after second call")
  }
}

// ===========================================================================
// 4. governance
// ===========================================================================

const SISYPHUS = "sisyphus"
const ZWSP = "\u200B"

async function testGovernanceHeartbeat(): Promise<void> {
  console.log("\nTest 4: governance heartbeat records runtime v2")
  const dir = freshDir()
  const { ctx } = makeCtx(dir, {})
  await governancePlugin.setup(ctx as any)
  const heartbeat = readJson(dir, ".petfish/gateway/heartbeat.json")
  assert(heartbeat.runtime === "v2", `heartbeat runtime is v2 (got ${heartbeat.runtime})`)
  assert(Array.isArray(heartbeat.adapters) && heartbeat.adapters.includes("session.context"), "heartbeat lists v2 adapters")
}

async function testGovernanceInjection(): Promise<void> {
  console.log("\nTest 5: governance injects charter+routing for orchestrators only")

  const dir = freshDir()
  put(dir, ".opencode/project-mode.yaml", "orchestrator_guard: strict\n")
  const { ctx, hooks } = makeCtx(dir, {})
  await governancePlugin.setup(ctx as any)

  for (const agent of [SISYPHUS, "Sisyphus - Ultraworker", `${ZWSP}Sisyphus - Ultraworker`]) {
    const ev = ctxEvent({ agent, sessionID: sid() })
    await runHook(hooks, "session", "context", ev)
    const text = systemText(ev.system)
    assert(text.includes("<petfish-governance-charter>"), `orchestrator "${agent}": charter injected`)
    assert(text.includes("<petfish-routing-hint>"), `orchestrator "${agent}": routing hint injected`)
  }

  // delegate: no injection
  {
    const ev = ctxEvent({ agent: "explore", sessionID: sid() })
    await runHook(hooks, "session", "context", ev)
    assert(ev.system.length === 0, "delegate: nothing injected")
  }

  // D57 double-call idempotency for an orchestrator
  {
    const ev = ctxEvent({ agent: SISYPHUS, sessionID: sid() })
    const reference = ev.system
    await runHook(hooks, "session", "context", ev)
    const once = JSON.stringify(ev.system)
    await runHook(hooks, "session", "context", ev)
    assert(ev.system === reference, "governance: system array reference never rebound")
    assert(once === JSON.stringify(ev.system), "governance: second call byte-identical (D57)")
    assert(countWrappers(ev.system, "governance-charter") === 1, "governance: one charter wrapper")
    assert(countWrappers(ev.system, "governance-routing") === 1, "governance: one routing wrapper")
  }
}

function toolEvent(over: Record<string, any> = {}): any {
  return {
    tool: "read",
    codemode: false,
    sessionID: sid(),
    agent: SISYPHUS,
    messageID: "m1",
    id: "c1",
    input: {},
    ...over,
  }
}

async function expectThrow(fn: () => Promise<void>, contains: string, message: string): Promise<void> {
  let error: unknown = null
  try {
    await fn()
  } catch (caught) {
    error = caught
  }
  const text = error instanceof Error ? error.message : String(error)
  assert(error instanceof Error && text.includes(contains), `${message} (got: ${text.slice(0, 80)})`)
}

async function expectNoThrow(fn: () => Promise<void>, message: string): Promise<void> {
  let threw = false
  try {
    await fn()
  } catch {
    threw = true
  }
  assert(!threw, message)
}

async function testGovernancePolicy(): Promise<void> {
  console.log("\nTest 6: governance write/bash/read policy")

  const strictDir = freshDir()
  put(strictDir, ".opencode/project-mode.yaml", "orchestrator_guard: strict\n")
  const strict = makeCtx(strictDir, {})
  await governancePlugin.setup(strict.ctx as any)

  // read-budget exhaustion: 4 reads allowed, the 5th throws
  {
    const sessionID = sid()
    for (let i = 0; i < 4; i++) {
      await expectNoThrow(
        () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ sessionID, tool: "read", input: { filePath: "src/a.ts" } })),
        `read ${i + 1}/4 within budget`,
      )
    }
    await expectThrow(
      () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ sessionID, tool: "read", input: { filePath: "src/a.ts" } })),
      "read budget exhausted",
      "5th read throws in strict mode",
    )
  }

  // write outside metadata whitelist throws
  await expectThrow(
    () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ tool: "write", input: { filePath: "src/app.ts" } })),
    "metadata whitelist",
    "orchestrator write to source throws",
  )

  // mutating bash throws
  await expectThrow(
    () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ tool: "bash", input: { command: "rm -f build/out" } })),
    "mutating shell",
    "orchestrator mutating bash throws",
  )

  // read-only bash allowed
  await expectNoThrow(
    () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ tool: "bash", input: { command: "ls -la" } })),
    "read-only bash permitted",
  )

  // metadata write allowed
  await expectNoThrow(
    () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ tool: "write", input: { filePath: ".petfish/done/x/contract.json" } })),
    "metadata write permitted",
  )

  // unknown / missing agent fails closed to delegate (no throw)
  await expectNoThrow(
    () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ agent: "", tool: "write", input: { filePath: "src/app.ts" } })),
    "missing agent fails closed to delegate",
  )
  await expectNoThrow(
    () => runHook(strict.hooks, "tool", "execute.before", toolEvent({ agent: "some-delegate", tool: "write", input: { filePath: "src/app.ts" } })),
    "unknown agent fails closed to delegate",
  )
}

async function testGovernanceWarnOff(): Promise<void> {
  console.log("\nTest 7: governance warn and off modes permit")

  for (const [guard, label] of [
    ["warn", "warn"],
    ["off", "off"],
  ] as const) {
    const dir = freshDir()
    put(dir, ".opencode/project-mode.yaml", `orchestrator_guard: ${guard}\n`)
    const { ctx, hooks } = makeCtx(dir, {})
    await governancePlugin.setup(ctx as any)
    await expectNoThrow(
      () => runHook(hooks, "tool", "execute.before", toolEvent({ tool: "write", input: { filePath: "src/app.ts" } })),
      `${label} mode permits an orchestrator write`,
    )
  }
}

// ===========================================================================
// 5. model-router
// ===========================================================================

async function setupRouter(dir: string, options: Record<string, unknown> = {}) {
  const { ctx, hooks } = makeCtx(dir, options)
  await routerPlugin.setup(ctx as any)
  return hooks
}

async function testModelRouterDirect(): Promise<void> {
  console.log("\nTest 8: direct providers write reasoningEffort and leave headers untouched")

  const cases: Array<[string, string]> = [
    ["zhipu", "glm-5"],
    ["moonshot", "kimi-k3"],
    ["deepseek", "deepseek-v4.1-flash"],
  ]

  for (const [providerID, modelID] of cases) {
    const dir = freshDir()
    const hooks = await setupRouter(dir, {})
    const sessionID = sid()
    await runHook(hooks, "session", "prompt", promptEvent({ sessionID, prompt: { text: "[R2] analyze" } }))

    const ctx = ctxEvent({ sessionID, model: { id: modelID, providerID } })
    await runHook(hooks, "session", "context", ctx)
    const effort = ctx.options.reasoningEffort
    assert(effort === "high", `${providerID}/${modelID}: reasoningEffort=high for [R2] (got ${effort})`)

    const req = modelRequestEvent({ sessionID, model: { id: modelID, providerID } })
    await runHook(hooks, "session", "model.request", req)
    assert(Object.keys(req.headers).length === 0, `${providerID}/${modelID}: no X-Harness-* headers for direct providers`)
  }
}

async function testModelRouterGateway(): Promise<void> {
  console.log("\nTest 9: gateway provider sets tier headers and leaves options untouched")

  const dir = freshDir()
  const hooks = await setupRouter(dir, {})
  const sessionID = sid()
  await runHook(hooks, "session", "prompt", promptEvent({ sessionID, prompt: { text: "[R2] 深入分析" } }))

  const ctx = ctxEvent({ sessionID, agent: "sisyphus", model: { id: "auto", providerID: "harness" } })
  await runHook(hooks, "session", "context", ctx)
  assert(!("reasoningEffort" in ctx.options), "gateway: context leaves options untouched")

  const req = modelRequestEvent({ sessionID, agent: "sisyphus", model: { id: "auto", providerID: "harness" } })
  await runHook(hooks, "session", "model.request", req)
  assert(req.headers["X-Harness-Tier"] === "system_2", `gateway: X-Harness-Tier=system_2 (got ${req.headers["X-Harness-Tier"]})`)
  assert(req.headers["X-Harness-Agent-Id"] === "sisyphus", "gateway: X-Harness-Agent-Id set")
  assert(req.headers["X-Harness-Session-Id"] === sessionID, "gateway: X-Harness-Session-Id set")
  assert(req.headers["X-Harness-Effort"] === "high", `gateway: tag tier -> X-Harness-Effort=high (got ${req.headers["X-Harness-Effort"]})`)

  // agent-based tier (no tag): tier set, no effort header
  const s2 = sid()
  await runHook(hooks, "session", "prompt", promptEvent({ sessionID: s2, prompt: { text: "普通分析" } }))
  const req2 = modelRequestEvent({ sessionID: s2, agent: "oracle", model: { id: "auto", providerID: "harness" } })
  await runHook(hooks, "session", "model.request", req2)
  assert(req2.headers["X-Harness-Tier"] === "system_2", "gateway agent-based tier: X-Harness-Tier set")
  assert(!("X-Harness-Effort" in req2.headers), "gateway agent-based tier: no X-Harness-Effort header")
}

async function testModelRouterTelemetry(): Promise<void> {
  console.log("\nTest 10: model-router writes one JSONL telemetry line per context")

  const dir = freshDir()
  const hooks = await setupRouter(dir, {})
  const sessionID = sid()
  await runHook(hooks, "session", "prompt", promptEvent({ sessionID, prompt: { text: "[R1.5] 方案" } }))
  await runHook(hooks, "session", "context", ctxEvent({ sessionID, model: { id: "auto", providerID: "harness" } }))

  const path = join(dir, ".petfish", "router-decisions.jsonl")
  assert(existsSync(path), "telemetry file created")
  const lines = readFileSync(path, "utf-8").trim().split(/\r?\n/).filter(Boolean)
  assert(lines.length === 1, `one JSON line (got ${lines.length})`)
  const entry = JSON.parse(lines[0])
  assert(entry.mode === "gateway" && entry.tier === "system_1_5", `telemetry fields correct: ${JSON.stringify(entry)}`)
  assert(entry.effort === "medium", `telemetry effort=medium (got ${entry.effort})`)
}

async function testModelRouterFailOpen(): Promise<void> {
  console.log("\nTest 11: model-router fails open on malformed input")

  const dir = freshDir()
  const hooks = await setupRouter(dir, {})

  await expectNoThrow(
    () => runHook(hooks, "session", "prompt", { sessionID: sid() }),
    "prompt with missing prompt.prompt does not throw",
  )
  await expectNoThrow(
    () => runHook(hooks, "session", "context", { sessionID: sid(), model: undefined, agent: undefined, options: {} }),
    "context with missing model does not throw",
  )
  await expectNoThrow(
    () => runHook(hooks, "session", "model.request", { sessionID: sid(), model: undefined, agent: undefined, headers: {} }),
    "model.request with missing model does not throw",
  )
  await expectNoThrow(
    () => runHook(hooks, "session", "model.request", { sessionID: sid(), model: { providerID: "harness", id: "auto" }, agent: "x", headers: undefined }),
    "model.request with missing headers does not throw",
  )
}

// ===========================================================================
// 6. Three-copy contract
// ===========================================================================

function testParityAndContract(): void {
  console.log("\nTest 12: v2 adapters carry the v2 contract and mirror byte-for-byte")

  const names = ["system-prompt-rules", "companion-gateway", "governance", "model-router"]
  for (const name of names) {
    const canonical = join(REPO, "lib", "plugin", "v2", name, "index.ts")
    const mirror = join(REPO, ".opencode", "plugin", "v2", name, "index.ts")
    if (!existsSync(canonical) || !existsSync(mirror)) {
      assert(false, `${name}: both copies exist`)
      continue
    }
    const a = readFileSync(canonical, "utf-8")
    const b = readFileSync(mirror, "utf-8")
    assert(a === b, `${name}: lib and .opencode copies are byte-identical`)
    assert(a.includes("export default"), `${name}: has export default`)
    // A runtime import of @opencode/plugin is forbidden (a bare mention in a
    // comment is allowed); match import/export/require statements only.
    const importsOpencode =
      /(?:^|\n)\s*(?:import|export)\b[^\n]*["']@opencode(?:-ai)?\/plugin["']/.test(a) ||
      /\brequire\(\s*["']@opencode(?:-ai)?\/plugin["']\s*\)/.test(a)
    assert(!importsOpencode, `${name}: no runtime @opencode/plugin import`)
    assert(a.includes(`id: "petfish-${name}"`), `${name}: id is petfish-${name}`)
  }

  const helperCanonical = join(REPO, "lib", "plugin", "lib", "v2-helpers.ts")
  const helperMirror = join(REPO, ".opencode", "plugin", "lib", "v2-helpers.ts")
  assert(existsSync(helperCanonical) && existsSync(helperMirror), "v2-helpers: both copies exist")
  if (existsSync(helperCanonical) && existsSync(helperMirror)) {
    assert(
      readFileSync(helperCanonical, "utf-8") === readFileSync(helperMirror, "utf-8"),
      "v2-helpers: lib and .opencode copies are byte-identical",
    )
  }

  // The default-export shape is a plain { id, setup } object.
  for (const [id, plugin] of [
    ["petfish-system-prompt-rules", sprPlugin],
    ["petfish-companion-gateway", gatewayPlugin],
    ["petfish-governance", governancePlugin],
    ["petfish-model-router", routerPlugin],
  ] as const) {
    assert((plugin as any).id === id, `${id}: default export carries the id`)
    assert(typeof (plugin as any).setup === "function", `${id}: default export carries a setup function`)
  }
}

// ===========================================================================
// Run
// ===========================================================================

async function main(): Promise<void> {
  console.log("=== v2 Wave 1 plugin tests ===")
  mkdirSync(ROOT, { recursive: true })

  await testEnableGates()
  await testSystemPromptRules()
  await testCompanionGateway()
  await testGovernanceHeartbeat()
  await testGovernanceInjection()
  await testGovernancePolicy()
  await testGovernanceWarnOff()
  await testModelRouterDirect()
  await testModelRouterGateway()
  await testModelRouterTelemetry()
  await testModelRouterFailOpen()
  testParityAndContract()

  rmSync(ROOT, { recursive: true, force: true })

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
