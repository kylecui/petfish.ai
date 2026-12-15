/**
 * Wave 3 v2 plugin tests — `petfish-topic-inject` OpenCode v2 adapter.
 *
 * Drives `setup(mockCtx)` and proves the adapter mirrors v1.3 Cache-First:
 *   - tri-state gate: absent → ON (one hook), explicit enabled:false → OFF
 *     (zero hooks, zero files); present-but-not-true is explicit OFF.
 *   - Layer B system block via injectSystemBlockV2("topic-context-inject")
 *     is idempotent across two calls (byte-identical ev.system, no rebind).
 *   - `[Focus: ...]` prefix on the last user message only, only once across
 *     two calls.
 *   - maxTopics / maxSummaryLen options are honoured (truncation visible).
 *   - ctx.session.context throwing fails open (no throw; history logic changes
 *     nothing).
 *   - injected-block-state.json telemetry has the v1 shape (runtime "v2").
 *   - lazy archive restoration inserts the synthetic assistant message once.
 *   - contract: export default, no @opencode import, no child-process import,
 *     lib ↔ .opencode byte parity.
 *
 * Run: npx --yes tsx tests/plugin/v2-topic-inject.test.ts
 */

import topicInjectPlugin from "../../lib/plugin/v2/system-prompt-context-inject/index.ts"
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmdirSync,
  unlinkSync,
  writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"

const REPO = join(import.meta.dirname, "..", "..")
const ROOT = join(tmpdir(), `v2-topic-inject-${process.pid}-${Date.now()}`)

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

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

let dirSeq = 0
function freshDir(): string {
  const dir = join(ROOT, `d${dirSeq++}`)
  mkdirSync(dir, { recursive: true })
  return dir
}

function put(dir: string, relPath: string, content: string): void {
  const path = join(dir, relPath)
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, content)
}

/** Delete a test tree file-by-file (never a recursive rm). */
function removeTreeFileByFile(path: string): void {
  let entries
  try {
    entries = readdirSync(path, { withFileTypes: true })
  } catch {
    return
  }
  for (const entry of entries) {
    const full = join(path, entry.name)
    if (entry.isDirectory()) removeTreeFileByFile(full)
    else {
      try {
        unlinkSync(full)
      } catch {
        // best-effort cleanup
      }
    }
  }
  try {
    rmdirSync(path)
  } catch {
    // already gone
  }
}

let idSeq = 0
function nextId(prefix: string): string {
  return `${prefix}-${idSeq++}-${Date.now()}`
}

type HookFn = (ev: any) => any
interface Hooks {
  session: Record<string, HookFn[]>
  tool: Record<string, HookFn[]>
  shell: Record<string, HookFn[]>
}

interface MockCtx {
  location: { directory: string }
  options?: Record<string, unknown>
  session: {
    hook: (name: string, cb: HookFn) => Promise<{ dispose: () => Promise<void> }>
    context: (input: { sessionID: string }) => Promise<ReadonlyArray<unknown>>
  }
  tool: { hook: (name: string, cb: HookFn) => Promise<{ dispose: () => Promise<void> }> }
  shell: { hook: (name: string, cb: HookFn) => Promise<{ dispose: () => Promise<void> }> }
}

interface MockBehavior {
  history?: ReadonlyArray<unknown>
  throwOnContext?: boolean
}

function makeCtx(
  directory: string,
  options?: Record<string, unknown>,
  behavior: MockBehavior = {},
): { ctx: MockCtx; hooks: Hooks; contextCalls: string[] } {
  const hooks: Hooks = { session: {}, tool: {}, shell: {} }
  const contextCalls: string[] = []
  const register = (bucket: Record<string, HookFn[]>, name: string, cb: HookFn) => {
    ;(bucket[name] ||= []).push(cb)
    return Promise.resolve({ dispose: async () => {} })
  }
  const ctx: MockCtx = {
    location: { directory },
    options,
    session: {
      hook: (name, cb) => register(hooks.session, name, cb),
      context: async (input) => {
        contextCalls.push(input?.sessionID ?? "")
        if (behavior.throwOnContext) throw new Error("history unavailable")
        return behavior.history ?? []
      },
    },
    tool: { hook: (name, cb) => register(hooks.tool, name, cb) },
    shell: { hook: (name, cb) => register(hooks.shell, name, cb) },
  }
  return { ctx, hooks, contextCalls }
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

function ctxEvent(over: Record<string, any> = {}): any {
  return {
    sessionID: nextId("session"),
    model: { id: "some-model", providerID: "harness" },
    system: [] as any[],
    messages: [] as any[],
    options: {} as Record<string, any>,
    agent: "sisyphus",
    tools: {},
    ...over,
  }
}

function userMessage(text: string): any {
  return { role: "user", content: [{ type: "text", text }] }
}

function assistantMessage(text: string): any {
  return { role: "assistant", content: [{ type: "text", text }] }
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

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

interface TopicFixtureOptions {
  topicId?: string
  title?: string
  scope?: string
  summary?: string
  reflectiveBrief?: string
  related?: Array<{ id: string; title: string; status?: string }>
}

function writeTopicFixture(dir: string, options: TopicFixtureOptions = {}): string {
  const topicId = options.topicId ?? nextId("topic")
  const title = options.title ?? "Active Topic"
  const topics: Record<string, { title: string; status: string }> = {
    [topicId]: { title, status: "active" },
  }
  for (const rel of options.related ?? []) {
    topics[rel.id] = { title: rel.title, status: rel.status ?? "warm" }
  }
  put(
    dir,
    ".petfish/fish-trail/topic-registry.json",
    JSON.stringify({ active_topic: topicId, topics }, null, 2),
  )
  put(
    dir,
    `.petfish/fish-trail/topics/${topicId}.json`,
    JSON.stringify(
      {
        title,
        scope: options.scope ?? "scope of the active topic",
        summary: options.summary ?? "Status: active work in progress",
        status: "active",
        ...(options.reflectiveBrief ? { reflective_brief: options.reflectiveBrief } : {}),
      },
      null,
      2,
    ),
  )
  return topicId
}

// ===========================================================================
// 1. Enable gate
// ===========================================================================

async function testEnableGate(): Promise<void> {
  console.log("\nTest 1: tri-state enable gate")

  // Absent option (ctx.options undefined) → ON, exactly one context hook.
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, undefined)
    await topicInjectPlugin.setup(ctx as any)
    assert(
      Array.isArray(hooks.session.context) && hooks.session.context.length === 1,
      "absent options: registers one session.context hook",
    )
    assert(hookCount(hooks) === 1, "absent options: exactly one hook total")
    assert(!existsSync(join(dir, ".petfish")), "setup writes no files")
    assert(readdirSync(dir).length === 0, "project directory untouched by setup")
  }

  // Empty options object → ON.
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, {})
    await topicInjectPlugin.setup(ctx as any)
    assert(hooks.session.context?.length === 1, "empty options: registers one hook")
    assert(!existsSync(join(dir, ".petfish")), "empty options: setup writes nothing")
  }

  // Explicit enabled:false → OFF: registers nothing, writes nothing.
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, { enabled: false })
    await topicInjectPlugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, "enabled:false registers zero hooks")
    assert(!existsSync(join(dir, ".petfish")), "enabled:false writes no .petfish files")
    assert(readdirSync(dir).length === 0, "enabled:false leaves directory untouched")
  }

  // Present-but-not-true is explicit OFF (mirrors v1 gate test 4).
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, { enabled: "false" })
    await topicInjectPlugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, "enabled:\"false\" registers zero hooks")
    assert(!existsSync(join(dir, ".petfish")), "enabled:\"false\" writes nothing")
  }
}

// ===========================================================================
// 2. Layer B injection + idempotency
// ===========================================================================

async function testLayerBIdempotency(): Promise<void> {
  console.log("\nTest 2: Layer B block present and byte-identical after two calls")

  const dir = freshDir()
  const topicId = writeTopicFixture(dir, {
    related: [{ id: "rel-1", title: "Related One", status: "warm" }],
  })
  const { ctx, hooks } = makeCtx(dir, {})
  await topicInjectPlugin.setup(ctx as any)

  const ev = ctxEvent({
    system: [{ type: "text", text: "BASE" }],
    messages: [userMessage("hello")],
  })
  const systemRef = ev.system
  await runHook(hooks, "session", "context", ev)

  assert(ev.system === systemRef, "ev.system array reference never rebound")
  assert(countWrappers(ev.system, "topic-context-inject") === 1, "one topic-context-inject wrapper")
  const text = systemText(ev.system)
  assert(text.includes("## Topics"), "Layer B has ## Topics section")
  assert(text.includes(topicId) && text.includes("Active Topic"), "Layer B lists active topic id + title")
  assert(text.includes("## Related") && text.includes("rel-1"), "Layer B has ## Related entry")
  assert(ev.system[0]?.text === "BASE", "pre-existing system part preserved")

  const once = JSON.stringify(ev.system)
  await runHook(hooks, "session", "context", ev)
  assert(JSON.stringify(ev.system) === once, "second call yields byte-identical ev.system")
  assert(ev.system === systemRef, "system array reference still not rebound")
  assert(countWrappers(ev.system, "topic-context-inject") === 1, "still one wrapper after second call")
}

// ===========================================================================
// 3. Focus prefix
// ===========================================================================

async function testFocusPrefixOnce(): Promise<void> {
  console.log("\nTest 3: [Focus: ...] prefix only on last user message, only once")

  const dir = freshDir()
  const topicId = writeTopicFixture(dir, { title: "Focus Topic" })
  const { ctx, hooks } = makeCtx(dir, {})
  await topicInjectPlugin.setup(ctx as any)

  const ev = ctxEvent({
    messages: [
      userMessage("OLD QUESTION"),
      assistantMessage("ASSISTANT REPLY"),
      userMessage("LATEST QUESTION"),
    ],
  })
  await runHook(hooks, "session", "context", ev)

  const first = ev.messages[0].content[0].text as string
  const reply = ev.messages[1].content[0].text as string
  const last = ev.messages[2].content[0].text as string
  assert(first === "OLD QUESTION", "earlier user message untouched")
  assert(reply === "ASSISTANT REPLY", "assistant message untouched")
  assert(last.startsWith("[Focus: "), "last user message starts with [Focus: ...]")
  assert(last.includes(topicId) && last.includes("Focus Topic"), "focus prefix carries topic id + title")
  assert(last.endsWith("\n\nLATEST QUESTION"), "focus prefix prepends to existing text")

  const occurrences = (value: string) => value.split("[Focus: ").length - 1
  assert(occurrences(last) === 1, "exactly one [Focus: prefix after first call")

  const once = JSON.stringify(ev.messages)
  await runHook(hooks, "session", "context", ev)
  const lastAgain = ev.messages[2].content[0].text as string
  assert(JSON.stringify(ev.messages) === once, "second call leaves ev.messages byte-identical")
  assert(occurrences(lastAgain) === 1, "prefix still applied exactly once after second call")
  assert(ev.messages.length === 3, "no extra messages injected without an archive")
}

// ===========================================================================
// 4. Option honouring: maxTopics / maxSummaryLen
// ===========================================================================

async function testOptionsHonoured(): Promise<void> {
  console.log("\nTest 4: maxTopics and maxSummaryLen honoured")

  // maxTopics: 3 related topics exist, maxTopics:1 shows only the first.
  {
    const dir = freshDir()
    const topicId = writeTopicFixture(dir, {
      related: [
        { id: "rel-a", title: "Alpha", status: "warm" },
        { id: "rel-b", title: "Beta", status: "warm" },
        { id: "rel-c", title: "Gamma", status: "warm" },
      ],
    })
    const { ctx, hooks } = makeCtx(dir, { maxTopics: 1 })
    await topicInjectPlugin.setup(ctx as any)

    const ev = ctxEvent({ system: [{ type: "text", text: "BASE" }] })
    await runHook(hooks, "session", "context", ev)
    const text = systemText(ev.system)
    const relatedSection = text.slice(text.indexOf("## Related"))
    const relatedLines = relatedSection
      .split("\n")
      .filter((line) => line.startsWith("- "))
    assert(relatedLines.length === 1, `maxTopics:1 limits Related to one line (got ${relatedLines.length})`)
    assert(relatedSection.includes("rel-a"), "first related topic kept")
    assert(!relatedSection.includes("rel-b") && !relatedSection.includes("rel-c"), "extra related topics truncated")
    assert(text.includes(topicId), "registry still lists all topics")
  }

  // maxSummaryLen: summary/scope under v1's 100/60 default caps but over the
  // configured 20, so truncation is only visible when the option is honoured.
  {
    const summary = "Learning " + "a".repeat(40) + "TAILMARKER"
    const scope = "Scope " + "b".repeat(40) + "SCOPETAIL"
    const topicId = nextId("topic-opt")

    const truncatedDir = freshDir()
    writeTopicFixture(truncatedDir, { topicId, title: "Option Topic", summary, scope })
    const truncated = makeCtx(truncatedDir, { maxSummaryLen: 20 })
    await topicInjectPlugin.setup(truncated.ctx as any)
    const truncatedEv = ctxEvent({ messages: [userMessage("ask")] })
    await runHook(truncated.hooks, "session", "context", truncatedEv)
    const truncatedText = truncatedEv.messages[0].content[0].text as string
    assert(truncatedText.includes("..."), "maxSummaryLen:20 truncates scope with ...")
    assert(truncatedText.includes("…"), "maxSummaryLen:20 truncates brief with …")
    assert(!truncatedText.includes("TAILMARKER"), "maxSummaryLen:20 drops summary tail")
    assert(!truncatedText.includes("SCOPETAIL"), "maxSummaryLen:20 drops scope tail")

    // Control: default maxSummaryLen (200) keeps both tails (v1 fixed caps).
    const controlDir = freshDir()
    writeTopicFixture(controlDir, { topicId, title: "Option Topic", summary, scope })
    const control = makeCtx(controlDir, {})
    await topicInjectPlugin.setup(control.ctx as any)
    const controlEv = ctxEvent({ messages: [userMessage("ask")] })
    await runHook(control.hooks, "session", "context", controlEv)
    const controlText = controlEv.messages[0].content[0].text as string
    assert(controlText.includes("TAILMARKER"), "default maxSummaryLen keeps summary tail")
    assert(controlText.includes("SCOPETAIL"), "default maxSummaryLen keeps scope tail")
  }
}

// ===========================================================================
// 5. History failure fails open
// ===========================================================================

async function testHistoryFailureFailsOpen(): Promise<void> {
  console.log("\nTest 5: ctx.session.context throwing fails open (no throw, no output change)")

  const topicId = nextId("topic-history")

  const throwingDir = freshDir()
  writeTopicFixture(throwingDir, { topicId, title: "History Topic" })
  const throwing = makeCtx(throwingDir, { detectionMode: "realtime" }, { throwOnContext: true })
  await topicInjectPlugin.setup(throwing.ctx as any)

  const throwingMessages = [userMessage("")]
  const throwingEv = ctxEvent({
    system: [{ type: "text", text: "BASE" }],
    messages: throwingMessages,
  })
  const systemRef = throwingEv.system
  const messagesRef = throwingEv.messages
  let threw = false
  try {
    await runHook(throwing.hooks, "session", "context", throwingEv)
  } catch {
    threw = true
  }
  assert(!threw, "throwing ctx.session.context: hook does not throw")
  assert(throwingEv.system === systemRef, "throwing history: system reference never rebound")
  assert(throwingEv.messages === messagesRef, "throwing history: messages reference never rebound")
  assert(throwing.contextCalls.length >= 1, "throwing history: session.context was actually attempted")
  const throwingSnapshot = JSON.stringify({ system: throwingEv.system, messages: throwingEv.messages })

  // Control: same fixture/topic in another dir, history resolves. Output must
  // be byte-identical — history logic changes nothing.
  const controlDir = freshDir()
  writeTopicFixture(controlDir, { topicId, title: "History Topic" })
  const control = makeCtx(controlDir, { detectionMode: "realtime" }, {
    history: [
      { type: "assistant", text: "earlier answer" },
      { type: "user", text: "history user text" },
    ],
  })
  await topicInjectPlugin.setup(control.ctx as any)
  const controlEv = ctxEvent({
    system: [{ type: "text", text: "BASE" }],
    messages: [userMessage("")],
  })
  await runHook(control.hooks, "session", "context", controlEv)
  assert(control.contextCalls.length >= 1, "control history: session.context was called")
  assert(
    JSON.stringify({ system: controlEv.system, messages: controlEv.messages }) === throwingSnapshot,
    "system/messages unchanged by history logic (throwing equals resolving)",
  )
}

// ===========================================================================
// 6. Telemetry shape
// ===========================================================================

async function testTelemetryShape(): Promise<void> {
  console.log("\nTest 6: injected-block-state.json telemetry shape")

  const dir = freshDir()
  const topicId = writeTopicFixture(dir)
  const { ctx, hooks } = makeCtx(dir, {})
  await topicInjectPlugin.setup(ctx as any)

  const sessionID = nextId("session-telemetry")
  const ev = ctxEvent({ sessionID, messages: [userMessage("hello")] })
  await runHook(hooks, "session", "context", ev)

  const statePath = join(dir, ".petfish", "fish-trail", "injected-block-state.json")
  assert(existsSync(statePath), "injected-block-state.json written")
  const state = JSON.parse(readFileSync(statePath, "utf-8"))
  assertEqual(
    Object.keys(state).sort(),
    [
      "_brief_metrics",
      "archivedTopicInjected",
      "layerBBlock",
      "layerBHash",
      "opencodeVersion",
      "plugin_version",
      "turn_count",
    ],
    "state has the v1 shape (no adaptiveState when disabled)",
  )
  assert(state.opencodeVersion === "v2", "opencodeVersion is constant v2")
  assert(state.plugin_version === "1.6.0", "plugin_version is 1.6.0")
  assert(typeof state.layerBHash === "string" && state.layerBHash.length > 0, "layerBHash present")
  assert(state.layerBBlock.includes("## Topics") && state.layerBBlock.includes(topicId), "layerBBlock persisted")
  assert(state.turn_count === 1, `turn_count is 1 on first call (got ${state.turn_count})`)
  assert(Array.isArray(state.archivedTopicInjected), "archivedTopicInjected is an array")
  assert(!!state._brief_metrics, "_brief_metrics present")
  assert(state._brief_metrics.total_topics === 1, "brief metrics counts topic file")
  assert(typeof state._brief_metrics.brief_hit_rate === "number", "brief_hit_rate numeric")
  assert(typeof state._brief_metrics.heuristic_ratio === "number", "heuristic_ratio numeric")
  assert(typeof state._brief_metrics.agent_reject_rate === "number", "agent_reject_rate numeric")
  assert(typeof state._brief_metrics.last_updated === "string", "last_updated ISO string")

  await runHook(hooks, "session", "context", ev)
  const second = JSON.parse(readFileSync(statePath, "utf-8"))
  assert(second.turn_count === 2, `turn_count increments on second call (got ${second.turn_count})`)
  assert(second.archivedTopicInjected.includes(topicId), "session archive injection recorded in state")
}

// ===========================================================================
// 7. Archive restoration
// ===========================================================================

async function testArchiveRestoredOnce(): Promise<void> {
  console.log("\nTest 7: lazy archive restoration inserts summary once")

  const dir = freshDir()
  const topicId = writeTopicFixture(dir, { title: "Archive Topic" })
  put(
    dir,
    `.petfish/fish-trail/message-archive/${topicId}.jsonl`,
    [
      JSON.stringify({ role: "user", text: "old question one" }),
      JSON.stringify({ role: "assistant", text: "old answer two" }),
    ].join("\n") + "\n",
  )
  const { ctx, hooks } = makeCtx(dir, {})
  await topicInjectPlugin.setup(ctx as any)

  const ev = ctxEvent({ messages: [userMessage("current question")] })
  await runHook(hooks, "session", "context", ev)

  assert(ev.messages.length === 2, `archive inserts one synthetic message (len=${ev.messages.length})`)
  const restored = ev.messages[0]
  assert(restored.role === "assistant", "restored message has assistant role")
  const restoredText = restored.content[0].text as string
  assert(
    restoredText.includes("## Archived Context (restored — shown once)"),
    "archive heading present",
  )
  assert(
    restoredText.includes("2 messages from this topic were previously filtered out"),
    "archive count present",
  )
  assert(
    restoredText.includes("  [user] old question one...") &&
      restoredText.includes("  [assistant] old answer two..."),
    "archive previews match v1 format",
  )
  assert(
    (ev.messages[1].content[0].text as string).startsWith("[Focus: "),
    "current user message still gets Focus prefix after archive splice",
  )

  const once = JSON.stringify(ev.messages)
  await runHook(hooks, "session", "context", ev)
  assert(JSON.stringify(ev.messages) === once, "second call does not re-inject archive")
  assert(ev.messages.length === 2, "still two messages after second call")
  const archiveOccurrences = ev.messages
    .map((m: any) => (m.content?.[0]?.text as string) ?? "")
    .join("\n")
    .split("## Archived Context").length - 1
  assert(archiveOccurrences === 1, "archive summary present exactly once")
}

// ===========================================================================
// 8. Contract + parity
// ===========================================================================

function testParityAndContract(): void {
  console.log("\nTest 8: contract and lib ↔ .opencode parity")

  const canonicalPath = join(REPO, "lib", "plugin", "v2", "system-prompt-context-inject", "index.ts")
  const mirrorPath = join(REPO, ".opencode", "plugin", "v2", "system-prompt-context-inject", "index.ts")
  assert(existsSync(canonicalPath) && existsSync(mirrorPath), "canonical and mirror copies exist")
  if (existsSync(canonicalPath) && existsSync(mirrorPath)) {
    const canonical = readFileSync(canonicalPath, "utf-8")
    const mirror = readFileSync(mirrorPath, "utf-8")
    assert(canonical === mirror, "canonical and mirror are byte-identical")
    assert(canonical.includes("export default"), "adapter has export default")
    assert(!/(?:^|\n)\s*(?:import|export)\b[^\n]*["']@opencode/.test(canonical), "no @opencode import")
    assert(
      !/\brequire\(\s*["']@opencode/.test(canonical),
      "no require of @opencode module",
    )
    assert(
      !/(?:^|\n)\s*import\b[^\n]*["'](?:node:)?child_process["']/.test(canonical),
      "no child_process import",
    )
    assert(
      !/\bexecSync\b|\bexecFileSync\b|\bspawnSync\b/.test(canonical),
      "no synchronous child-process calls",
    )
    assert(
      !/\b(?:ev)\.(?:messages|system)\s*\+?=/.test(canonical),
      "adapter never rebinds ev.messages or ev.system",
    )
    assert(canonical.includes('id: "petfish-topic-inject"'), "id is petfish-topic-inject")
    assert(
      /injectSystemBlockV2\s*\(\s*ev\.system\s*,\s*CONTEXT_BLOCK\s*,/.test(canonical),
      "Layer B injected via injectSystemBlockV2(ev.system, ...)",
    )
  }

  assert((topicInjectPlugin as any).id === "petfish-topic-inject", "default export carries id")
  assert(typeof (topicInjectPlugin as any).setup === "function", "default export carries setup")
}

// ===========================================================================
// Run
// ===========================================================================

async function main(): Promise<void> {
  console.log("=== v2 topic inject plugin tests ===")
  mkdirSync(ROOT, { recursive: true })

  try {
    await testEnableGate()
    await testLayerBIdempotency()
    await testFocusPrefixOnce()
    await testOptionsHonoured()
    await testHistoryFailureFailsOpen()
    await testTelemetryShape()
    await testArchiveRestoredOnce()
    testParityAndContract()
  } finally {
    // Let fire-and-forget debug logging settle before file-by-file cleanup.
    await sleep(150)
    removeTreeFileByFile(ROOT)
  }

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((error) => {
  console.error(error)
  removeTreeFileByFile(ROOT)
  process.exit(1)
})
