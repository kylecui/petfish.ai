/**
 * Wave 2 v2 plugin tests — `petfish-epistemic` OpenCode v2 adapter.
 *
 * Drives `setup(mockCtx)` and proves the adapter mirrors the v1 behaviour at
 * bd0fc6a (Plan §4 `petfish-epistemic`, §5 Wave 2):
 *   - enable gate is `project-mode.yaml` `epistemic.enabled` only; ctx.options
 *     is decorative; gate off registers 0 hooks and writes 0 files.
 *   - completed tool call registers an evidence record and writes strata.jsonl.
 *   - errored tool call records ok=false and advances the thrash `f` streak.
 *   - escalation hint is injected iff v1's condition holds; D57 idempotent.
 *   - compaction preserves every tool-call/tool-result pair; partial/open-group
 *     drops are blocked by validateResetApplication / closed-group planning.
 *   - malformed message shapes fail open (no throw, no message change).
 *   - canonical and mirror copies are byte-identical.
 *
 * Run: npx --yes tsx tests/plugin/v2-epistemic.test.ts
 */

import epistemicPlugin from "../../lib/plugin/v2/epistemic/index.ts"
import {
  recordsFromMessages,
  validateResetApplication,
  type ProvenanceRecord,
  type ResetPlan,
} from "../../lib/plugin/lib/strata.ts"
import { getSession } from "../../lib/plugin/lib/store.ts"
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
const ROOT = join(tmpdir(), `v2-epistemic-${process.pid}-${Date.now()}`)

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

let sidSeq = 0
function sid(label = "s"): string {
  return `v2-epi-${label}-${sidSeq++}-${Date.now()}`
}

async function waitForJsonLines(path: string, minLines: number, timeoutMs = 3000): Promise<any[]> {
  const deadline = Date.now() + timeoutMs
  while (true) {
    try {
      const raw = readFileSync(path, "utf-8")
      const lines = raw.split(/\r?\n/).filter(Boolean)
      if (lines.length >= minLines) return lines.map((line) => JSON.parse(line))
    } catch {
      // file not written yet
    }
    if (Date.now() >= deadline) {
      try {
        return readFileSync(path, "utf-8")
          .split(/\r?\n/)
          .filter(Boolean)
          .map((line) => JSON.parse(line))
      } catch {
        return []
      }
    }
    await sleep(10)
  }
}

function readJsonLines(path: string): any[] {
  if (!existsSync(path)) return []
  return readFileSync(path, "utf-8")
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => JSON.parse(line))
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
  session: {
    hook: (name: string, cb: HookFn) => Promise<{ dispose: () => Promise<void> }>
    context: () => Promise<unknown[]>
  }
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
// Fixtures
// ---------------------------------------------------------------------------

function enableProject(
  dir: string,
  opts: { enforceReset?: boolean; mcpUrl?: string; mcpTimeoutMs?: number } = {},
): void {
  const lines = ["epistemic:", "  enabled: true"]
  if (opts.enforceReset) lines.push("  enforce_reset: true")
  if (opts.mcpUrl) lines.push(`  mcp_url: ${opts.mcpUrl}`)
  if (opts.mcpTimeoutMs !== undefined) lines.push(`  mcp_timeout_ms: ${opts.mcpTimeoutMs}`)
  put(dir, ".opencode/project-mode.yaml", `${lines.join("\n")}\n`)
}

function promptEvent(sessionID: string, messageID: string, text = "work"): any {
  return { sessionID, messageID, prompt: { text }, delivery: "steer" }
}

function ctxEvent(over: Record<string, any> = {}): any {
  return {
    sessionID: sid("ctx"),
    model: { id: "some-model", providerID: "harness" },
    system: [] as any[],
    messages: [] as any[],
    options: {} as Record<string, any>,
    agent: "sisyphus",
    tools: {},
    ...over,
  }
}

function errorEditEvent(sessionID: string, id: string, message = "boom"): any {
  return {
    tool: "edit",
    codemode: false,
    sessionID,
    agent: "sisyphus",
    messageID: "m-edit",
    id,
    input: { filePath: "src/a.ts", oldString: "a", newString: "b" },
    status: "error",
    error: { message },
  }
}

/** Drive two turns + two failed edits so v1's escalation condition holds. */
async function armEscalation(hooks: Hooks, sessionID: string): Promise<void> {
  await runHook(hooks, "session", "prompt", promptEvent(sessionID, `${sessionID}-m1`))
  await runHook(hooks, "session", "prompt", promptEvent(sessionID, `${sessionID}-m2`))
  await runHook(hooks, "tool", "execute.after", errorEditEvent(sessionID, `${sessionID}-e1`, "boom 1"))
  await runHook(hooks, "tool", "execute.after", errorEditEvent(sessionID, `${sessionID}-e2`, "boom 2"))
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

async function withOfflineFetch<T>(fn: () => Promise<T>): Promise<T> {
  const originalFetch = globalThis.fetch
  globalThis.fetch = (async () => {
    throw new Error("offline-test")
  }) as typeof fetch
  try {
    return await fn()
  } finally {
    globalThis.fetch = originalFetch
  }
}

// ===========================================================================
// 1. Enable gate
// ===========================================================================

async function testGateOff(): Promise<void> {
  console.log("\nTest 1: gate off registers zero hooks and writes zero files")

  // project-mode.yaml absent; ctx.options.enabled === true is decorative.
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, { enabled: true })
    await epistemicPlugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, "epistemic absent: zero hooks registered")
    assert(!existsSync(join(dir, ".petfish")), "epistemic absent: zero files written")
    assert(readdirSync(dir).length === 0, "epistemic absent: directory untouched")
  }

  // epistemic.enabled: false; ctx.options.enabled true cannot override.
  {
    const dir = freshDir()
    put(dir, ".opencode/project-mode.yaml", "epistemic:\n  enabled: false\n")
    const { ctx, hooks } = makeCtx(dir, { enabled: true })
    await epistemicPlugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, "epistemic.enabled:false overrides ctx.options.enabled:true")
    assert(!existsSync(join(dir, ".petfish")), "epistemic.enabled:false: zero files written")
  }
}

async function testGateOnPrecedence(): Promise<void> {
  console.log("\nTest 2: gate on ignores ctx.options.enabled:false and registers v2 hooks")

  const dir = freshDir()
  enableProject(dir)
  const { ctx, hooks } = makeCtx(dir, { enabled: false })
  await epistemicPlugin.setup(ctx as any)

  assert(hooks.session.prompt?.length === 1, "session.prompt registered once")
  assert(hooks.session.context?.length === 2, "two session.context callbacks (system + messages)")
  assert(hooks.tool["execute.after"]?.length === 1, "tool execute.after registered once")
  assert(hookCount(hooks) === 4, "four hooks total when enabled")
  assert(!existsSync(join(dir, ".petfish")), "setup writes nothing until a hook fires")
}

// ===========================================================================
// 2. Tool observation + thrash
// ===========================================================================

async function testCompletedToolEvidence(): Promise<void> {
  console.log("\nTest 3: completed tool call registers an evidence record")

  const dir = freshDir()
  enableProject(dir)
  const { ctx, hooks } = makeCtx(dir, {})
  await epistemicPlugin.setup(ctx as any)

  const sessionID = sid("completed")
  await runHook(hooks, "tool", "execute.after", {
    tool: "read",
    codemode: false,
    sessionID,
    agent: "sisyphus",
    messageID: "m1",
    id: "call-42",
    input: { filePath: "src/a.ts" },
    status: "completed",
    result: { output: "hello world" },
  })

  const strataPath = join(dir, ".petfish", "gateway", "strata.jsonl")
  const lines = await waitForJsonLines(strataPath, 1)
  assert(lines.length === 1, "strata.jsonl has one line")
  const entry = lines[0]
  assert(entry.sessionID === sessionID && entry.tool === "read", "strata line carries session + tool")
  assert(entry.ok === true, "completed tool records ok=true")
  assert(entry.strata === "L2", "tool observation classified L2")

  const state = getSession(sessionID)
  const record = state.strata.find((item) => item.id === "tool:call-42")
  assert(!!record, "evidence record registered in session strata")
  assert(record?.role === "tool" && record?.stratum === "L2", "record role=tool, stratum=L2")
  assert(record?.part.content === "hello world", "record content comes from result.output")
}

async function testErroredToolStreak(): Promise<void> {
  console.log("\nTest 4: errored tool records ok=false and advances thrash f streak")

  const dir = freshDir()
  enableProject(dir)
  const { ctx, hooks } = makeCtx(dir, {})
  await epistemicPlugin.setup(ctx as any)

  const sessionID = sid("errored")
  const strataPath = join(dir, ".petfish", "gateway", "strata.jsonl")
  await runHook(hooks, "tool", "execute.after", errorEditEvent(sessionID, "e-1", "boom one"))
  const firstLines = await waitForJsonLines(strataPath, 1)
  await runHook(hooks, "tool", "execute.after", errorEditEvent(sessionID, "e-2", "boom two"))
  const lines = await waitForJsonLines(strataPath, 2)
  assert(firstLines.length === 1 && lines.length === 2, "two strata lines written")
  assert(firstLines[0].ok === false && lines[1].ok === false, "errored tools record ok=false")
  assert(firstLines[0].f === 1, `first failure advances f to 1 (got ${firstLines[0].f})`)
  assert(lines[1].f === 2, `second failure advances f to 2 (got ${lines[1].f})`)

  const state = getSession(sessionID)
  assert(state.thrash.f === 2, "session thrash f streak is 2")
  const record = state.strata.find((item) => item.id === "tool:e-2")
  assert(record?.part.content === "boom two", "error text from error.message recorded")
}

// ===========================================================================
// 3. Escalation hint + D57
// ===========================================================================

async function testEscalationHintAndIdempotency(): Promise<void> {
  console.log("\nTest 5: escalation hint injected only when v1 condition holds; D57 idempotent")

  const dir = freshDir()
  enableProject(dir)
  const { ctx, hooks } = makeCtx(dir, {})
  await epistemicPlugin.setup(ctx as any)

  // Not otherwise: no pending escalation -> system unchanged.
  {
    const sessionID = sid("no-escalation")
    const ev = ctxEvent({
      sessionID,
      system: [{ type: "text", text: "BASE" }],
    })
    await runHook(hooks, "session", "context", ev)
    assert(ev.system.length === 1 && ev.system[0].text === "BASE", "no escalation: system untouched")
    assert(countWrappers(ev.system, "epistemic") === 0, "no escalation: no wrapper injected")
  }

  // Escalation armed by v1 condition (turn >= warmup, f >= theta_f).
  {
    const sessionID = sid("escalation")
    await armEscalation(hooks, sessionID)

    const ev = ctxEvent({
      sessionID,
      system: [{ type: "text", text: "BASE" }],
    })
    const reference = ev.system
    await runHook(hooks, "session", "context", ev)

    assert(ev.system === reference, "system array reference never rebound")
    assert(countWrappers(ev.system, "epistemic") === 1, "exactly one epistemic wrapper injected")
    const text = systemText(ev.system)
    assert(text.includes("<petfish-epistemic-escalation>"), "escalation hint heading present")
    assert(text.includes("f_t=2>=2"), "escalation reason reflects thrash counters")
    assert(getSession(sessionID).pendingEscalation === null, "pending escalation consumed")

    // Second call without re-arming: byte-identical, still one wrapper.
    const once = JSON.stringify(ev.system)
    await runHook(hooks, "session", "context", ev)
    assert(JSON.stringify(ev.system) === once, "second call byte-identical (D57)")
    assert(countWrappers(ev.system, "epistemic") === 1, "still one wrapper after second call")

    // Re-arm with the same reasons: strip-then-push yields identical bytes.
    getSession(sessionID).pendingEscalation = { turn: 2, reasons: ["f_t=2>=2"] }
    await runHook(hooks, "session", "context", ev)
    assert(JSON.stringify(ev.system) === once, "re-armed same hint replaces wrapper, byte-identical (D57)")
    assert(countWrappers(ev.system, "epistemic") === 1, "still one wrapper after re-armed call")
  }
}

// ===========================================================================
// 4. Compaction + pairing
// ===========================================================================

function pairedMessages(): any[] {
  return [
    { role: "user", content: [{ type: "text", text: "please fix" }] },
    {
      role: "assistant",
      content: [{ type: "text", text: "L3 drop candidate thinking" }],
    },
    {
      role: "assistant",
      content: [
        { type: "tool-call", id: "call-a", name: "read", input: {} },
        { type: "tool-call", id: "call-b", name: "edit", input: {} },
      ],
    },
    {
      role: "tool",
      content: [
        { type: "tool-result", id: "call-a", name: "read", result: { type: "text", value: "ra" } },
        { type: "tool-result", id: "call-b", name: "edit", result: { type: "text", value: "rb" } },
      ],
    },
  ]
}

async function testCompactionPreservesPairs(): Promise<void> {
  console.log("\nTest 6: compaction preserves every tool-call/tool-result pair")

  const dir = freshDir()
  enableProject(dir, {
    enforceReset: true,
    mcpUrl: "http://127.0.0.1:1/mcp/epistemic",
    mcpTimeoutMs: 100,
  })
  const { ctx, hooks } = makeCtx(dir, {})
  await epistemicPlugin.setup(ctx as any)

  const sessionID = sid("compact")
  await armEscalation(hooks, sessionID)

  const messages = pairedMessages()
  const reference = messages
  await withOfflineFetch(async () => {
    const ev = ctxEvent({ sessionID, messages, system: [] })
    await runHook(hooks, "session", "context", ev)
  })

  assert(messages === reference, "ev.messages array reference never rebound")
  assert(messages.length === 3, `dropped only the plain L3 assistant message (len=${messages.length})`)
  assert(!JSON.stringify(messages).includes("drop candidate"), "drop-eligible assistant text removed")

  const calls: string[] = []
  const results: string[] = []
  for (const message of messages) {
    for (const part of message.content) {
      if (part.type === "tool-call") calls.push(part.id)
      if (part.type === "tool-result") results.push(part.id)
    }
  }
  assertEqual(calls, ["call-a", "call-b"], "both tool-call parts preserved on assistant message")
  assertEqual(results, ["call-a", "call-b"], "both tool-result parts preserved on tool message")

  const log = readJsonLines(join(dir, ".petfish", "gateway", "reset-log.jsonl"))
  assert(log.length === 1, "one reset-log line written")
  assert(log[0].decision === "applied", `reset applied (got ${log[0].decision}: ${log[0].reason ?? ""})`)
  assert(log[0].messagesBefore === 4 && log[0].messagesAfter === 3, "applied log counts match")
  assert(log[0].remote === "degraded-local-only", "offline MCP degrades to local-only")
}

async function testOpenGroupAndPartialDropBlocked(): Promise<void> {
  console.log("\nTest 7: open-group reset is noop and validateResetApplication blocks partial drops")

  // Open group through the hook: tool-call without result -> noop, no change.
  {
    const dir = freshDir()
    enableProject(dir, {
      enforceReset: true,
      mcpUrl: "http://127.0.0.1:1/mcp/epistemic",
      mcpTimeoutMs: 100,
    })
    const { ctx, hooks } = makeCtx(dir, {})
    await epistemicPlugin.setup(ctx as any)

    const sessionID = sid("open-group")
    await armEscalation(hooks, sessionID)

    const messages = [
      { role: "user", content: [{ type: "text", text: "u" }] },
      {
        role: "assistant",
        content: [{ type: "tool-call", id: "orphan-1", name: "read", input: {} }],
      },
    ]
    const reference = messages
    const snapshot = JSON.stringify(messages)
    await withOfflineFetch(async () => {
      const ev = ctxEvent({ sessionID, messages, system: [] })
      await runHook(hooks, "session", "context", ev)
    })
    assert(messages === reference, "open group: message array reference unchanged")
    assert(JSON.stringify(messages) === snapshot, "open group: messages unchanged")
    const log = readJsonLines(join(dir, ".petfish", "gateway", "reset-log.jsonl"))
    assert(log.length === 1 && log[0].decision === "noop", "open group: reset logged as noop")
    assert(
      typeof log[0].reason === "string" && /DEFER|tool_use|tool_result/.test(log[0].reason),
      `open group: closed-group guard reason present (got ${log[0]?.reason})`,
    )
  }

  // Direct validateResetApplication checks on records built via strata.
  {
    const records = recordsFromMessages([
      {
        info: { role: "assistant", id: "m-a" },
        parts: [{ type: "tool-call", id: "pair-1", name: "read", input: {} }],
      },
      {
        info: { role: "tool", id: "m-t" },
        parts: [{ type: "tool-result", id: "pair-1", name: "read", result: { type: "text", value: "ok" } }],
      },
    ])
    const callRecord = records.find((record) => record.role === "assistant") as ProvenanceRecord
    const resultRecord = records.find((record) => record.role === "tool") as ProvenanceRecord
    assert(!!callRecord && !!resultRecord, "recordsFromMessages produced call + result records")

    const partialPlan: ResetPlan = {
      plan: "reset",
      keep: [resultRecord],
      drop: [callRecord],
      deferred: [],
    }
    const partialCheck = validateResetApplication(records, partialPlan)
    assert(!partialCheck.ok, "validateResetApplication blocks dropping only the tool-call side")
    assert(
      /DEFER|tool_use|tool_result/.test(partialCheck.reason),
      `partial drop refusal explains closed-group violation (got ${partialCheck.reason})`,
    )

    const protectedPlan: ResetPlan = {
      plan: "reset",
      keep: [callRecord],
      drop: [resultRecord],
      deferred: [],
    }
    const protectedCheck = validateResetApplication(records, protectedPlan)
    assert(!protectedCheck.ok, "validateResetApplication blocks dropping a protected tool-result")
  }
}

// ===========================================================================
// 5. Malformed shapes fail open
// ===========================================================================

async function testMalformedMessagesFailOpen(): Promise<void> {
  console.log("\nTest 8: malformed message shapes fail open (no throw, no change)")

  const dir = freshDir()
  enableProject(dir, {
    enforceReset: true,
    mcpUrl: "http://127.0.0.1:1/mcp/epistemic",
    mcpTimeoutMs: 100,
  })
  const { ctx, hooks } = makeCtx(dir, {})
  await epistemicPlugin.setup(ctx as any)

  const sessionID = sid("malformed")
  await armEscalation(hooks, sessionID)

  const malformedCases: Array<[string, any[]]> = [
    ["missing content", [{ role: "assistant" }]],
    ["unexpected part object", [{ role: "assistant", content: [null] }]],
    ["unexpected part type", [{ role: "assistant", content: [{ type: 42 }] }]],
    ["missing role", [{ content: [] }]],
    ["content not array", [{ role: "assistant", content: "oops" }]],
  ]

  for (const [label, messages] of malformedCases) {
    const reference = messages
    const snapshot = JSON.stringify(messages)
    let threw = false
    await withOfflineFetch(async () => {
      try {
        const ev = ctxEvent({ sessionID, messages, system: [] })
        await runHook(hooks, "session", "context", ev)
      } catch {
        threw = true
      }
    })
    assert(!threw, `${label}: hook does not throw`)
    assert(messages === reference, `${label}: messages array reference unchanged`)
    assert(JSON.stringify(messages) === snapshot, `${label}: messages unchanged`)
  }

  // Non-array ev.messages is also fail-open.
  {
    let threw = false
    await withOfflineFetch(async () => {
      try {
        const ev = ctxEvent({ sessionID, messages: undefined as any, system: [] })
        await runHook(hooks, "session", "context", ev)
      } catch {
        threw = true
      }
    })
    assert(!threw, "missing messages array: hook does not throw")
  }
}

// ===========================================================================
// 6. Contract + parity
// ===========================================================================

function testParityAndContract(): void {
  console.log("\nTest 9: copy parity and v2 contract")

  const canonicalPath = join(REPO, "lib", "plugin", "v2", "epistemic", "index.ts")
  const mirrorPath = join(REPO, ".opencode", "plugin", "v2", "epistemic", "index.ts")
  assert(existsSync(canonicalPath) && existsSync(mirrorPath), "canonical and mirror copies exist")
  if (existsSync(canonicalPath) && existsSync(mirrorPath)) {
    const canonical = readFileSync(canonicalPath, "utf-8")
    const mirror = readFileSync(mirrorPath, "utf-8")
    assert(canonical === mirror, "canonical and mirror are byte-identical")
    assert(canonical.includes("export default"), "adapter has export default")
    const importsOpencode =
      /(?:^|\n)\s*(?:import|export)\b[^\n]*["']@opencode(?:-ai)?\/plugin["']/.test(canonical) ||
      /\brequire\(\s*["']@opencode(?:-ai)?\/plugin["']\s*\)/.test(canonical)
    assert(!importsOpencode, "no runtime @opencode/plugin import")
    assert(canonical.includes('id: "petfish-epistemic"'), "id is petfish-epistemic")
    // Guarded removal contract (also catches a naive splice regression).
    assert(
      /applyPairSafeDropInPlace\s*\(\s*messages\s*,/.test(canonical),
      "adapter mutates messages only via applyPairSafeDropInPlace(messages, ...)",
    )
    assert(
      !/\b(?:ev|output)\.(?:messages|system)\s*\+?=/.test(canonical),
      "adapter never rebinds ev.messages or ev.system",
    )
    void mirror
  }

  const oldCanonicalStub = join(REPO, "lib", "plugin", "v2", "epistemic.ts")
  const oldMirrorStub = join(REPO, ".opencode", "plugin", "v2", "epistemic.ts")
  assert(!existsSync(oldCanonicalStub), "old lib/plugin/v2/epistemic.ts stub removed")
  assert(!existsSync(oldMirrorStub), "old .opencode/plugin/v2/epistemic.ts stub removed")

  assert((epistemicPlugin as any).id === "petfish-epistemic", "default export carries id")
  assert(typeof (epistemicPlugin as any).setup === "function", "default export carries setup")

  const helperCanonical = join(REPO, "lib", "plugin", "lib", "v2-helpers.ts")
  const helperMirror = join(REPO, ".opencode", "plugin", "lib", "v2-helpers.ts")
  assert(
    existsSync(helperCanonical) &&
      existsSync(helperMirror) &&
      readFileSync(helperCanonical, "utf-8") === readFileSync(helperMirror, "utf-8"),
    "v2-helpers canonical and mirror byte-identical",
  )
  assert(
    readFileSync(helperCanonical, "utf-8").includes("export function toPluginMessageLike"),
    "v2-helpers exports toPluginMessageLike",
  )
}

// ===========================================================================
// Run
// ===========================================================================

async function main(): Promise<void> {
  console.log("=== v2 epistemic plugin tests ===")
  mkdirSync(ROOT, { recursive: true })

  try {
    await testGateOff()
    await testGateOnPrecedence()
    await testCompletedToolEvidence()
    await testErroredToolStreak()
    await testEscalationHintAndIdempotency()
    await testCompactionPreservesPairs()
    await testOpenGroupAndPartialDropBlocked()
    await testMalformedMessagesFailOpen()
    testParityAndContract()
  } finally {
    // Let fire-and-forget strata telemetry settle before file-by-file cleanup.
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
