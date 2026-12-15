/**
 * Wave 3 v2 plugin tests — `petfish-topic-filter` OpenCode v2 adapter.
 *
 * Drives `setup(mockCtx)` and proves the adapter mirrors the v1 behaviour at
 * bd0fc6a (`lib/plugin/topic-context-filter.ts`):
 *   - tri-state enable gate (absent → ON, explicit false → OFF / no hook, no
 *     writes), shadow vs enforce mode resolution per v1.
 *   - shadow mode leaves `ev.messages` byte-identical while logging the set
 *     enforce would remove.
 *   - enforce mode drops off-topic messages outside the safety window, keeps
 *     the last `safetyWindow` messages, and keeps every tool-call/tool-result
 *     pair intact (multi-tool assistant message followed by a tool message).
 *   - archive failure aborts filtering (zero message changes).
 *   - single-topic, low-yield, nuclear and system-pattern guards.
 *   - contract: `export default`, id, no runtime `@opencode` import, mutation
 *     only via `applyPairSafeDropInPlace`, never rebinds `ev.messages`, and
 *     lib <-> .opencode byte parity.
 *
 * Run: npx --yes tsx tests/plugin/v2-topic-filter.test.ts
 */

import plugin from "../../lib/plugin/v2/topic-context-filter/index.ts"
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
const FIXTURES = join(import.meta.dirname, "fixtures")
const ROOT = join(tmpdir(), `v2-topic-filter-${process.pid}-${Date.now()}`)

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

async function runContext(hooks: Hooks, ev: any): Promise<void> {
  const list = hooks.session.context
  if (!list || list.length === 0) throw new Error("session.context hook not registered")
  for (const cb of list) await cb(ev)
}

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function seedTopics(dir: string): void {
  const fishTrail = join(dir, ".petfish", "fish-trail")
  mkdirSync(join(fishTrail, "topics"), { recursive: true })
  writeFileSync(
    join(fishTrail, "topic-registry.json"),
    readFileSync(join(FIXTURES, "topic-registry-multi.json")),
  )
  const topics: Record<string, string> = {
    topic_database_migration: "topic-database.json",
    topic_auth_flow: "topic-auth.json",
    topic_ui_redesign: "topic-ui.json",
  }
  for (const [id, file] of Object.entries(topics)) {
    writeFileSync(join(fishTrail, "topics", `${id}.json`), readFileSync(join(FIXTURES, file)))
  }
}

function readLog(dir: string): Array<Record<string, any>> {
  const path = join(dir, ".petfish", "fish-trail", "filter-debug.log")
  if (!existsSync(path)) return []
  return readFileSync(path, "utf-8")
    .split(/\r?\n/)
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line))
}

function txt(role: string, text: string) {
  return { role, content: [{ type: "text", text }] }
}

interface Endpoint {
  sessionID: string
  model: { id: string; providerID: string }
  system: any[]
  messages: any[]
  options: Record<string, any>
  agent: string
  tools: Record<string, any>
}

function ctxEvent(messages: any[]): Endpoint {
  return {
    sessionID: "v2-topic-filter-session",
    model: { id: "some-model", providerID: "harness" },
    system: [],
    messages,
    options: {},
    agent: "sisyphus",
    tools: {},
  }
}

const LIVE_OPTIONS = { enabled: true, safetyWindow: 3, minMessages: 10 }

/**
 * 20-message mixed conversation, active topic = Database Migration.
 *
 * Indices 0..16 are scored (safetyWindow 3). Off-topic UI/auth messages at
 * 2,3,4,6,7,12,13,15 score 0 (8/20 = 0.40, inside the 20%..50% band). Index
 * 10 is a multi-tool assistant message and index 11 its tool result. Indices
 * 17..19 are the safety window; index 18 is the last user message (database)
 * so the effective-topic switch does not fire.
 */
function mixedMessages(): any[] {
  return [
    txt("user", "Let's migrate the database schema from MySQL to PostgreSQL"), // 0 db
    txt("assistant", "I'll inspect the postgres schema and plan the database migration."), // 1 db
    txt("user", "Redesign the React component layout with CSS modules"), // 2 ui (off-topic)
    txt("assistant", "I'll create a Button component with responsive grid styles"), // 3 ui (off-topic)
    txt("user", "Add breakpoints to the component layout"), // 4 ui (off-topic)
    txt("assistant", "The migration script will convert MySQL tables to postgres SQL."), // 5 db
    txt("user", "Set up JWT login and OAuth token refresh"), // 6 auth (off-topic)
    txt("assistant", "Implementing the JWT authentication flow with session tokens"), // 7 auth (off-topic)
    txt("user", "Check the database query and table indexes"), // 8 db
    txt("assistant", "Added B-tree indexes for postgres query performance"), // 9 db
    {
      role: "assistant",
      content: [
        { type: "text", text: "Let me inspect the UI component layout" },
        { type: "tool-call", id: "call-a", name: "read", input: { filePath: "ui/Button.tsx" } },
        { type: "tool-call", id: "call-b", name: "read", input: { filePath: "ui/Grid.tsx" } },
      ],
    }, // 10 multi-tool assistant
    {
      role: "tool",
      content: [
        { type: "tool-result", id: "call-a", name: "read", result: { type: "text", value: "Button component css" } },
        { type: "tool-result", id: "call-b", name: "read", result: { type: "text", value: "Grid layout css" } },
      ],
    }, // 11 tool result
    txt("assistant", "The UI components use CSS modules."), // 12 ui (off-topic)
    txt("user", "Update the layout breakpoints for mobile"), // 13 ui (off-topic)
    txt("assistant", "I'll run the postgres migration schema check."), // 14 db
    txt("user", "Add OAuth session token rotation"), // 15 auth (off-topic)
    txt("assistant", "The database migration is ready for staging."), // 16 db
    txt("assistant", "The layout grid is ready."), // 17 safety
    txt("user", "Now verify the postgres schema after the database migration."), // 18 safety (last user = db)
    txt("assistant", "Schema verification complete."), // 19 safety
  ]
}

const ENFORCE_DROPPED_IDX = [2, 3, 4, 6, 7, 12, 13, 15]

// ===========================================================================
// 1. Enable gate
// ===========================================================================

async function testEnableGate(): Promise<void> {
  console.log("\nTest 1: tri-state enable gate")

  // Option absent -> ON: hook registered, nothing written at setup.
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, {})
    await plugin.setup(ctx as any)
    assert(hooks.session.context?.length === 1, "absent option registers the session.context hook")
    assert(hookCount(hooks) === 1, "exactly one hook registered")
    assert(!existsSync(join(dir, ".petfish")), "setup writes nothing before the hook fires")
  }

  // Explicit enabled:false -> OFF: no hook, no files.
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, { enabled: false })
    await plugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, "enabled:false registers zero hooks")
    assert(!existsSync(join(dir, ".petfish")), "enabled:false writes no .petfish files")
    assert(readdirSync(dir).length === 0, "enabled:false leaves the directory untouched")
  }

  // Explicit mode:off -> inert, same as enabled:false.
  {
    const dir = freshDir()
    const { ctx, hooks } = makeCtx(dir, { enabled: true, mode: "off" })
    await plugin.setup(ctx as any)
    assert(hookCount(hooks) === 0, 'mode:"off" registers zero hooks')
    assert(readdirSync(dir).length === 0, 'mode:"off" writes nothing')
  }
}

// ===========================================================================
// 2. Shadow mode
// ===========================================================================

async function testShadowLeavesMessagesUntouched(): Promise<void> {
  console.log("\nTest 2: shadow mode leaves ev.messages byte-identical")

  const dir = freshDir()
  seedTopics(dir)
  const { ctx, hooks } = makeCtx(dir, { ...LIVE_OPTIONS, mode: "shadow" })
  await plugin.setup(ctx as any)

  const messages = mixedMessages()
  const before = JSON.stringify(messages)
  const reference = messages
  const ev = ctxEvent(messages)
  await runContext(hooks, ev)

  assert(ev.messages === reference, "ev.messages array reference is never rebound")
  assert(JSON.stringify(ev.messages) === before, "shadow: ev.messages byte-identical before/after")
  assert(messages.length === 20, "shadow: message count unchanged")

  const log = readLog(dir)
  const wouldRemove = log.filter((e) => e.action === "would_remove")
  assert(log.length > 0 && log.every((e) => e.mode === "shadow"), "shadow: every log line tagged mode:shadow")
  assert(wouldRemove.length === ENFORCE_DROPPED_IDX.length, `shadow: logs ${ENFORCE_DROPPED_IDX.length} would-remove entries`)
  assert(
    JSON.stringify(wouldRemove.map((e) => e.idx)) === JSON.stringify(ENFORCE_DROPPED_IDX),
    `shadow: would-remove indices match enforce set (${JSON.stringify(wouldRemove.map((e) => e.idx))})`,
  )
  const summary = log.find((e) => e.action === "shadow")
  assert(!!summary && summary.would_remove === ENFORCE_DROPPED_IDX.length, "shadow: summary counts would_remove")
  assert(!existsSync(join(dir, ".petfish", "fish-trail", "message-archive")), "shadow: no archive written")
}

// ===========================================================================
// 3. Enforce mode
// ===========================================================================

async function testEnforceFiltering(): Promise<void> {
  console.log("\nTest 3: enforce drops off-topic messages and preserves safety window + pairs")

  const dir = freshDir()
  seedTopics(dir)
  const { ctx, hooks } = makeCtx(dir, { ...LIVE_OPTIONS, mode: "enforce" })
  await plugin.setup(ctx as any)

  const original = mixedMessages()
  const safetyTail = original.slice(-3)
  const messages = mixedMessages()
  const reference = messages
  const ev = ctxEvent(messages)
  await runContext(hooks, ev)

  assert(ev.messages === reference, "ev.messages array reference is never rebound")
  assert(messages.length === 20 - ENFORCE_DROPPED_IDX.length, `dropped ${ENFORCE_DROPPED_IDX.length} off-topic messages (len=${messages.length})`)
  assert(
    JSON.stringify(messages.slice(-3)) === JSON.stringify(safetyTail),
    "last safetyWindow messages stay intact",
  )

  const serialized = JSON.stringify(messages)
  for (const text of [
    "Redesign the React component layout",
    "I'll create a Button component",
    "Add breakpoints to the component layout",
    "Set up JWT login and OAuth token refresh",
    "Implementing the JWT authentication flow",
    "The UI components use CSS modules.",
    "Update the layout breakpoints for mobile",
    "Add OAuth session token rotation",
  ]) {
    assert(!serialized.includes(text), `off-topic message dropped: "${text.slice(0, 32)}…"`)
  }
  assert(serialized.includes("Let's migrate the database schema"), "active-topic message kept")

  // Multi-tool assistant message (call-a, call-b) and its tool result survive.
  const callIds: string[] = []
  const resultIds: string[] = []
  for (const message of messages) {
    for (const part of message.content) {
      if (part.type === "tool-call") callIds.push(part.id)
      if (part.type === "tool-result") resultIds.push(part.id)
    }
  }
  assert(
    JSON.stringify(callIds) === JSON.stringify(["call-a", "call-b"]),
    "multi-tool assistant message with both tool-call parts survives",
  )
  assert(
    JSON.stringify(resultIds) === JSON.stringify(["call-a", "call-b"]),
    "tool message with both tool-result parts survives",
  )
  const toolCallMsg = messages.find((m) => (m.content as any[]).some((p) => p.type === "tool-call"))
  const toolResultMsg = messages.find((m) => (m.content as any[]).some((p) => p.type === "tool-result"))
  assert(
    !!toolCallMsg &&
      !!toolResultMsg &&
      messages.indexOf(toolCallMsg) < messages.indexOf(toolResultMsg),
    "tool-call message stays immediately before its tool-result message",
  )
  assert(
    existsSync(join(dir, ".petfish", "fish-trail", "message-archive")),
    "removed messages archived before drop",
  )

  const log = readLog(dir)
  const filtered = log.find((e) => e.action === "filtered")
  assert(!!filtered && filtered.removed === ENFORCE_DROPPED_IDX.length, "filtered log records removed count")
}

// ===========================================================================
// 4. Archive failure aborts
// ===========================================================================

async function testArchiveFailureAborts(): Promise<void> {
  console.log("\nTest 4: archive failure aborts filtering (zero changes)")

  const dir = freshDir()
  seedTopics(dir)
  // Occupy the archive path with a regular file: archive writes cannot succeed.
  put(dir, ".petfish/fish-trail/message-archive", "not a directory")

  const { ctx, hooks } = makeCtx(dir, { ...LIVE_OPTIONS, mode: "enforce" })
  await plugin.setup(ctx as any)

  const messages = mixedMessages()
  const before = JSON.stringify(messages)
  const reference = messages
  const ev = ctxEvent(messages)
  await runContext(hooks, ev)

  assert(ev.messages === reference, "archive failure: array reference unchanged")
  assert(JSON.stringify(ev.messages) === before, "archive failure: zero message changes")
  assert(messages.length === 20, "archive failure: all 20 messages remain")

  const log = readLog(dir)
  const skip = log.find((e) => e.action === "skip" && e.reason === "archive_failed")
  assert(!!skip, "archive failure logged as skip/archive_failed")
  assert(!log.some((e) => e.action === "filtered"), "archive failure: no filtered entry logged")
}

// ===========================================================================
// 5. Guards
// ===========================================================================

async function testSingleTopicGuard(): Promise<void> {
  console.log("\nTest 5: single-topic conversation prevents filtering")

  const dir = freshDir()
  seedTopics(dir)
  const { ctx, hooks } = makeCtx(dir, { ...LIVE_OPTIONS })
  await plugin.setup(ctx as any)

  const messages = Array.from({ length: 15 }, (_, i) =>
    txt(
      i % 2 === 0 ? "user" : "assistant",
      `Step ${i}: check the postgres schema and database migration table query`,
    ),
  )
  const before = JSON.stringify(messages)
  const ev = ctxEvent(messages)
  await runContext(hooks, ev)

  assert(JSON.stringify(ev.messages) === before, "single-topic: messages unchanged")
  assert(messages.length === 15, "single-topic: no messages removed")
  const skip = readLog(dir).find((e) => e.action === "skip")
  assert(!!skip && skip.reason === "single_topic", `single-topic: logged skip/single_topic (got ${skip?.reason})`)
}

async function testLowYieldGuard(): Promise<void> {
  console.log("\nTest 6: low-yield conversation (<20% removable) prevents filtering")

  const dir = freshDir()
  seedTopics(dir)
  const { ctx, hooks } = makeCtx(dir, { ...LIVE_OPTIONS })
  await plugin.setup(ctx as any)

  const messages: any[] = []
  for (let i = 0; i < 20; i++) {
    if (i === 2) messages.push(txt("user", "Redesign the React component layout with CSS modules"))
    else if (i === 3) messages.push(txt("assistant", "I'll create a Button component with responsive grid styles"))
    else if (i === 18) messages.push(txt("user", "Now verify the postgres schema after the database migration."))
    else messages.push(txt(i % 2 === 0 ? "user" : "assistant", `Step ${i}: inspect the postgres schema and database migration table`))
  }
  const before = JSON.stringify(messages)
  const ev = ctxEvent(messages)
  await runContext(hooks, ev)

  assert(JSON.stringify(ev.messages) === before, "low-yield: messages unchanged")
  assert(messages.length === 20, "low-yield: no messages removed")
  const skip = readLog(dir).find((e) => e.action === "skip")
  assert(!!skip && skip.reason === "low_yield", `low-yield: logged skip/low_yield (got ${skip?.reason})`)
}

async function testNuclearGuard(): Promise<void> {
  console.log("\nTest 7: nuclear conversation (>50% removable) prevents filtering")

  const dir = freshDir()
  seedTopics(dir)
  const { ctx, hooks } = makeCtx(dir, { ...LIVE_OPTIONS })
  await plugin.setup(ctx as any)

  const dbIdx = new Set([0, 1, 5, 8, 9, 16])
  const messages: any[] = []
  for (let i = 0; i < 20; i++) {
    if (i < 17) {
      if (dbIdx.has(i)) {
        messages.push(txt(i % 2 === 0 ? "user" : "assistant", `Step ${i}: inspect the postgres schema and database migration table`))
      } else {
        messages.push(txt(i % 2 === 0 ? "user" : "assistant", `Step ${i}: redesign the React component layout with CSS modules`))
      }
    } else if (i === 17) {
      messages.push(txt("assistant", "The layout grid is ready."))
    } else if (i === 18) {
      messages.push(txt("user", "Now verify the postgres schema after the database migration."))
    } else {
      messages.push(txt("assistant", "Schema verification complete."))
    }
  }
  const before = JSON.stringify(messages)
  const ev = ctxEvent(messages)
  await runContext(hooks, ev)

  assert(JSON.stringify(ev.messages) === before, "nuclear: messages unchanged")
  assert(messages.length === 20, "nuclear: no messages removed")
  const skip = readLog(dir).find((e) => e.action === "skip")
  assert(!!skip && skip.reason === "nuclear_guard", `nuclear: logged skip/nuclear_guard (got ${skip?.reason})`)
}

async function testSystemPatternGuard(): Promise<void> {
  console.log("\nTest 8: system-pattern message is never filtered")

  const dir = freshDir()
  seedTopics(dir)
  const { ctx, hooks } = makeCtx(dir, { ...LIVE_OPTIONS, mode: "enforce" })
  await plugin.setup(ctx as any)

  const messages = mixedMessages()
  messages[2] = txt(
    "user",
    "Redesign the React component layout with CSS modules <system-reminder> keep this system note",
  )
  const systemNoteMsg = messages[2]
  const ev = ctxEvent(messages)
  await runContext(hooks, ev)

  assert(messages.includes(systemNoteMsg), "system-pattern off-topic message survives enforcement")
  assert(
    JSON.stringify(messages).includes("<system-reminder> keep this system note"),
    "system-pattern text remains in the stream",
  )
  assert(
    messages.length === 20 - (ENFORCE_DROPPED_IDX.length - 1),
    `only the non-system off-topic messages dropped (len=${messages.length})`,
  )
  const filtered = readLog(dir).find((e) => e.action === "filtered")
  assert(
    !!filtered &&
      Array.isArray(filtered.removed_messages) &&
      !filtered.removed_messages.some((m: any) => m.idx === 2),
    "system-pattern message index 2 absent from removed list",
  )
}

// ===========================================================================
// 6. Contract + parity
// ===========================================================================

function testContractAndParity(): void {
  console.log("\nTest 9: contract and lib <-> .opencode parity")

  const canonicalPath = join(REPO, "lib", "plugin", "v2", "topic-context-filter", "index.ts")
  const mirrorPath = join(REPO, ".opencode", "plugin", "v2", "topic-context-filter", "index.ts")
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
    assert(canonical.includes('id: "petfish-topic-filter"'), "id is petfish-topic-filter")
    // Guarded removal contract (also catches a naive splice regression).
    assert(
      /applyPairSafeDropInPlace\s*\(\s*messages\s*,/.test(canonical),
      "adapter mutates messages only via applyPairSafeDropInPlace(messages, ...)",
    )
    assert(
      !/\bmessages\.splice\s*\(/.test(canonical),
      "adapter does not splice messages directly (uses applyPairSafeDropInPlace)",
    )
    assert(!/\b(?:ev|output)\.(?:messages|system)\s*\+?=/.test(canonical), "adapter never rebinds ev.messages or ev.system")
  }

  assert((plugin as any).id === "petfish-topic-filter", "default export carries id")
  assert(typeof (plugin as any).setup === "function", "default export carries setup")

  // No placeholder-message injection in v2: drops happen through the helper.
  const canonicalText = existsSync(canonicalPath) ? readFileSync(canonicalPath, "utf-8") : ""
  assert(
    !canonicalText.includes("output.messages.splice"),
    "adapter does not splice a rebuilt array (uses applyPairSafeDropInPlace)",
  )
}

// ===========================================================================
// Run
// ===========================================================================

async function main(): Promise<void> {
  console.log("=== v2 topic-context-filter plugin tests ===")
  mkdirSync(ROOT, { recursive: true })

  try {
    await testEnableGate()
    await testShadowLeavesMessagesUntouched()
    await testEnforceFiltering()
    await testArchiveFailureAborts()
    await testSingleTopicGuard()
    await testLowYieldGuard()
    await testNuclearGuard()
    await testSystemPatternGuard()
    testContractAndParity()
  } finally {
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
