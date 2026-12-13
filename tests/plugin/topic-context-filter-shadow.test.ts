/**
 * topic-context-filter — mode "shadow" | "enforce" | "off".
 *
 * shadow must leave the message stream byte-identical to a disabled plugin
 * while logging exactly what enforce would have removed; enforce must behave
 * exactly as before `mode` existed (and stays the default when the key is
 * absent); off is inert. Every run gets its own project directory, so each
 * filter-debug.log holds one pipeline run.
 *
 * Run: npx tsx tests/plugin/topic-context-filter-shadow.test.ts
 */

import pluginFactory from "../../.opencode/plugin/topic-context-filter.ts"
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

type Factory = (input: { directory: string }, options?: unknown) => Promise<Record<string, unknown>>

interface PluginMessage {
  info: { role: string; [key: string]: unknown }
  parts: { type: string; text?: string; [key: string]: unknown }[]
}

type LogEntry = Record<string, unknown> & { action: string }

type Hook = (input: unknown, output: { messages: PluginMessage[] }) => Promise<void>

type Run = {
  dir: string
  hook: Hook | undefined
  /** The input messages as independent references; survives an in-place splice of the stream. */
  originals: PluginMessage[]
  stream: PluginMessage[]
  output: { messages: PluginMessage[] }
  log: LogEntry[]
}

const factory = pluginFactory as unknown as Factory
const FIXTURES = join(import.meta.dirname, "fixtures")
const FISH_TRAIL = join(".petfish", "fish-trail")
const FILTER_PATH = ".opencode/plugin/topic-context-filter.ts"
const MESSAGES_TRANSFORM = "experimental.chat.messages.transform"
const SCORING = { safetyWindow: 3, minMessages: 10 }

// ─── Project fixtures ───

const root = join(tmpdir(), `topic-filter-mode-test-${Date.now()}`)
let projectCounter = 0

function loadFixture<T>(name: string): T {
  return JSON.parse(readFileSync(join(FIXTURES, name), "utf-8")) as T
}

/** Project with the three-topic registry on disk, optionally an opencode.json tuple for the filter. */
function project(tupleOptions?: Record<string, unknown>): string {
  const dir = join(root, `p${projectCounter++}`)
  const fishTrail = join(dir, FISH_TRAIL)
  mkdirSync(join(fishTrail, "topics"), { recursive: true })
  writeFileSync(join(fishTrail, "topic-registry.json"), readFileSync(join(FIXTURES, "topic-registry-multi.json")))
  const topics: Record<string, string> = {
    topic_database_migration: "topic-database.json",
    topic_auth_flow: "topic-auth.json",
    topic_ui_redesign: "topic-ui.json",
  }
  for (const [id, file] of Object.entries(topics)) {
    writeFileSync(join(fishTrail, "topics", `${id}.json`), readFileSync(join(FIXTURES, file)))
  }
  if (tupleOptions) {
    writeFileSync(join(dir, "opencode.json"), JSON.stringify({ plugin: [[FILTER_PATH, tupleOptions]] }))
  }
  return dir
}

/** `.petfish/fish-trail` occupied by a regular file: no registry can be read, no log can be written. */
function brokenProject(): string {
  const dir = join(root, `p${projectCounter++}`)
  mkdirSync(join(dir, ".petfish"), { recursive: true })
  writeFileSync(join(dir, FISH_TRAIL), "not a directory")
  return dir
}

/** Build the plugin in `dir`, send `messages` through its hook, read back the stream and the log. */
async function run(dir: string, messages: PluginMessage[], fnOptions?: Record<string, unknown>): Promise<Run> {
  const instance = await factory({ directory: dir }, fnOptions)
  const hook = instance[MESSAGES_TRANSFORM] as Hook | undefined
  const stream = structuredClone(messages)
  const originals = [...stream]
  const output = { messages: stream }
  if (hook) await hook({}, output)
  const logPath = join(dir, FISH_TRAIL, "filter-debug.log")
  const log: LogEntry[] = existsSync(logPath)
    ? readFileSync(logPath, "utf-8").split("\n").filter((line) => line.trim()).map((line) => JSON.parse(line) as LogEntry)
    : []
  return { dir, hook, originals, stream, output, log }
}

// ─── Test helpers ───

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

function wouldRemove(log: LogEntry[]): LogEntry[] {
  return log.filter((e) => e.action === "would_remove")
}

function taggedEnforce(result: Run): boolean {
  return result.log.length > 0 && result.log.every((e) => !("mode" in e))
}

/** The stream is the untouched input: same array, same element objects, same serialization. */
function untouched(result: Run, messages: PluginMessage[]): boolean {
  return (
    result.output.messages === result.stream &&
    result.output.messages.length === messages.length &&
    result.output.messages.every((m, i) => m === result.stream[i]) &&
    JSON.stringify(result.output.messages) === JSON.stringify(messages)
  )
}

/**
 * Input indices an enforce run dropped, established by object identity: kept
 * messages are the very objects that went in, placeholders are new objects.
 * The enforce log cannot serve as the reference — its `filtered` entry is
 * written after the splice.
 */
function removedByEnforce(result: Run): number[] {
  const kept = new Set(result.output.messages)
  return result.originals.flatMap((m, i) => (kept.has(m) ? [] : [i]))
}

const liveOptions = { enabled: true, ...SCORING }

// ─── Tests ───

async function testShadowLeavesStreamUntouched() {
  console.log("\nTest 1: shadow never touches the message stream")

  const messages = loadFixture<PluginMessage[]>("messages-multi-topic.json")
  const shadow = await run(project(), messages, { ...liveOptions, mode: "shadow" })
  const entries = wouldRemove(shadow.log)
  const summary = shadow.log.find((e) => e.action === "shadow")

  assert(shadow.hook !== undefined, "shadow registers the hook (the pipeline runs)")
  assert(untouched(shadow, messages), `shadow: output byte-identical to input (${messages.length} messages, same objects)`)
  assert(entries.length > 0, `shadow: would-remove entries logged (${entries.length})`)
  assert(
    entries.every(
      (e) =>
        e.mode === "shadow" &&
        typeof e.idx === "number" &&
        typeof e.role === "string" &&
        typeof e.score === "number" &&
        typeof e.preview === "string" &&
        e.reason === "other_topic",
    ),
    "shadow: every would-remove entry carries mode/idx/role/score/reason/preview",
  )
  assert(shadow.log.every((e) => e.mode === "shadow"), "shadow: every log line of the run is tagged mode:shadow")
  assert(!!summary && summary.would_remove === entries.length, "shadow: per-run summary counts the would-remove set")
  assert(!existsSync(join(shadow.dir, FISH_TRAIL, "message-archive")), "shadow: no message archive written")
}

async function testShadowMirrorsEnforce() {
  console.log("\nTest 2: shadow reports exactly the set enforce removes")

  const messages = loadFixture<PluginMessage[]>("messages-multi-topic.json")
  const shadow = await run(project(), messages, { ...liveOptions, mode: "shadow" })
  const enforce = await run(project(), messages, { ...liveOptions, mode: "enforce" })

  assert(
    enforce.output.messages.length < messages.length,
    `enforce removes messages (${messages.length} → ${enforce.output.messages.length})`,
  )
  const removedIdx = removedByEnforce(enforce)
  const shadowIdx = wouldRemove(shadow.log).map((e) => e.idx)
  assert(
    removedIdx.length > 0 && JSON.stringify(shadowIdx) === JSON.stringify(removedIdx),
    `shadow would-remove set === enforce removed set ([${shadowIdx.join(", ")}])`,
  )
}

async function testEnforceUnchanged() {
  console.log("\nTest 3: enforce behaves exactly as before `mode` existed")

  const messages = loadFixture<PluginMessage[]>("messages-multi-topic.json")
  const legacy = await run(project(), messages, liveOptions)
  const enforce = await run(project(), messages, { ...liveOptions, mode: "enforce" })
  const placeholders = (result: Run) =>
    result.output.messages.filter((m) => m.parts[0]?.text?.includes("messages from other topics omitted")).length

  assert(
    enforce.output.messages.length === legacy.output.messages.length,
    `enforce: same output length as the pre-mode run (${legacy.output.messages.length})`,
  )
  assert(
    JSON.stringify(enforce.output.messages) === JSON.stringify(legacy.output.messages),
    "enforce: same output content as the pre-mode run",
  )
  assert(placeholders(enforce) > 0, `enforce: placeholders inserted (${placeholders(enforce)})`)
  assert(existsSync(join(enforce.dir, FISH_TRAIL, "message-archive")), "enforce: removed messages archived")
  assert(taggedEnforce(enforce), "enforce: log lines keep their historical format (no mode field)")
  assert(wouldRemove(enforce.log).length === 0, "enforce: no would-remove entries")
}

async function testDefaultIsEnforce() {
  console.log("\nTest 4: an absent mode key is enforce (legacy), via both delivery paths")

  const messages = loadFixture<PluginMessage[]>("messages-multi-topic.json")
  const runs: Array<[string, Run]> = [
    ["fn options", await run(project(), messages, liveOptions)],
    ["opencode.json tuple", await run(project({ ...liveOptions }), messages, undefined)],
  ]

  for (const [label, result] of runs) {
    assert(
      result.output.messages.length < messages.length,
      `${label} without mode: filters (${messages.length} → ${result.output.messages.length})`,
    )
    assert(taggedEnforce(result), `${label} without mode: untagged (enforce) log lines`)
  }
}

async function testOffIsInert() {
  console.log("\nTest 5: mode:off is inert, and enabled:false wins over any mode")

  const messages = loadFixture<PluginMessage[]>("messages-multi-topic.json")
  const offFn = await run(project(), messages, { ...liveOptions, mode: "off" })
  const offConfig = await run(project({ ...liveOptions, mode: "off" }), messages, undefined)
  const disabled = await run(project(), messages, { ...liveOptions, enabled: false, mode: "shadow" })

  assert(offFn.hook === undefined && untouched(offFn, messages), `fn {mode:"off"}: no hook, stream untouched`)
  assert(offConfig.hook === undefined && untouched(offConfig, messages), `tuple {mode:"off"}: no hook, stream untouched`)
  assert(disabled.hook === undefined && untouched(disabled, messages), `{enabled:false, mode:"shadow"}: no hook, stream untouched`)
}

async function testModeResolution() {
  console.log("\nTest 6: mode resolution through the opencode.json tuple")

  const messages = loadFixture<PluginMessage[]>("messages-multi-topic.json")
  const shadow = await run(project({ ...liveOptions, mode: "shadow" }), messages, undefined)
  const unrecognized = await run(project({ ...liveOptions, mode: "shadwo" }), messages, undefined)
  const nullMode = await run(project({ ...liveOptions, mode: null }), messages, undefined)
  // `enabled` absent from the function options: falls through to the tuple, which has none either → ON.
  const legacyOn = await run(project(), messages, { mode: "shadow", ...SCORING })

  assert(
    untouched(shadow, messages) && wouldRemove(shadow.log).length > 0,
    `tuple {mode:"shadow"} → shadow (${wouldRemove(shadow.log).length} would-remove)`,
  )
  assert(
    untouched(unrecognized, messages) && wouldRemove(unrecognized.log).length > 0,
    `tuple {mode:"shadwo"} (unrecognized) → shadow, never mutates`,
  )
  assert(
    nullMode.output.messages.length < messages.length && taggedEnforce(nullMode),
    "tuple {mode:null} counts as absent → enforce",
  )
  assert(
    untouched(legacyOn, messages) && wouldRemove(legacyOn.log).length > 0,
    `fn {mode:"shadow"} without enabled → ON in shadow (absent enabled = ON)`,
  )
}

async function testShadowSkipPaths() {
  console.log("\nTest 7: shadow tags its skip decisions and still leaves the stream alone")

  const short = Array.from({ length: 8 }, (_, i) => ({
    info: { role: i % 2 === 0 ? "user" : "assistant" },
    parts: [{ type: "text", text: `Message ${i} about various unrelated things` }],
  }))
  const shadow = await run(project(), short, { ...liveOptions, mode: "shadow" })
  const skip = shadow.log.find((e) => e.action === "skip")

  assert(untouched(shadow, short), "short conversation: stream untouched")
  assert(!!skip && skip.reason === "short_conversation" && skip.mode === "shadow", "short conversation: skip decision tagged mode:shadow")
}

async function testFailOpen() {
  console.log("\nTest 8: fail-open — an unreadable .petfish leaves the stream alone in both modes")

  const messages = loadFixture<PluginMessage[]>("messages-multi-topic.json")
  const shadow = await run(brokenProject(), messages, { ...liveOptions, mode: "shadow" })
  const enforce = await run(brokenProject(), messages, { ...liveOptions, mode: "enforce" })

  assert(shadow.hook !== undefined && untouched(shadow, messages), "shadow: live hook, stream untouched, nothing thrown")
  assert(enforce.hook !== undefined && untouched(enforce, messages), "enforce: live hook, stream untouched, nothing thrown")
}

// ─── Run all tests ───

async function main() {
  console.log("=== topic-context-filter mode tests ===")
  mkdirSync(root, { recursive: true })

  await testShadowLeavesStreamUntouched()
  await testShadowMirrorsEnforce()
  await testEnforceUnchanged()
  await testDefaultIsEnforce()
  await testOffIsInert()
  await testModeResolution()
  await testShadowSkipPaths()
  await testFailOpen()

  rmSync(root, { recursive: true, force: true })

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
