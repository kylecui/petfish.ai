/**
 * system-prompt-context-inject — telemetry stamped into injected-block-state.json.
 *
 * Every injection turn rewrites the state file with plugin_version (the build
 * stamp) and turn_count (injection turns this process has served the current
 * session). The stamp must equal the fish-trail pack-manifest version, so a
 * state file from a running install can be compared with what was shipped.
 *
 * Run: npx tsx tests/plugin/inject-telemetry.test.ts
 */

import pluginFactory from "../../.opencode/plugin/system-prompt-context-inject.ts"
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

type Factory = (input: { directory: string }, options?: unknown) => Promise<Record<string, unknown>>
type State = Record<string, unknown>

const factory = pluginFactory as unknown as Factory
const FIXTURES = join(import.meta.dirname, "fixtures")
const MANIFEST = join(import.meta.dirname, "..", "..", "packs", "core", "fish-trail", "pack-manifest.json")
const SYSTEM_TRANSFORM = "experimental.chat.system.transform"

// ─── Project fixtures ───

const root = join(tmpdir(), `inject-telemetry-test-${Date.now()}`)
let projectCounter = 0

/** Project with the fixture registry and one topic file on disk, so injection reaches the state write. */
function project(): string {
  const dir = emptyProject()
  const fishTrail = join(dir, ".petfish", "fish-trail")
  mkdirSync(join(fishTrail, "topics"), { recursive: true })
  writeFileSync(join(fishTrail, "topic-registry.json"), readFileSync(join(FIXTURES, "topic-registry-multi.json")))
  writeFileSync(join(fishTrail, "topics", "topic_database_migration.json"), readFileSync(join(FIXTURES, "topic-database.json")))
  return dir
}

/** Project without any fish-trail state: the injector is in cold start. */
function emptyProject(): string {
  const dir = join(root, `p${projectCounter++}`)
  mkdirSync(dir, { recursive: true })
  return dir
}

function readState(dir: string): State | null {
  const path = join(dir, ".petfish", "fish-trail", "injected-block-state.json")
  return existsSync(path) ? (JSON.parse(readFileSync(path, "utf-8")) as State) : null
}

/** Run one injection turn in `dir` and return the state file it left behind. */
async function inject(dir: string, sessionID?: string, options?: Record<string, unknown>): Promise<State | null> {
  const instance = await factory({ directory: dir }, options ?? { enabled: true })
  const hook = instance[SYSTEM_TRANSFORM] as
    | ((input: unknown, output: { system: string[] }) => Promise<void>)
    | undefined
  if (hook) await hook(sessionID === undefined ? {} : { sessionID }, { system: [] })
  return readState(dir)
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

// ─── Tests ───

async function testVersionStamp() {
  console.log("\nTest 1: the state file carries the build stamp")

  const state = await inject(project(), "s1")
  const manifest = JSON.parse(readFileSync(MANIFEST, "utf-8")) as { version?: string }

  assert(!!state && state.plugin_version === "1.5.0", `plugin_version is stamped (${String(state?.plugin_version)})`)
  assert(!!state && state.plugin_version === manifest.version, `plugin_version matches the fish-trail pack-manifest version (${manifest.version})`)
}

async function testTurnCountPerSession() {
  console.log("\nTest 2: turn_count counts injection turns of the session")

  const dir = project()
  const first = await inject(dir, "count")
  const second = await inject(dir, "count")
  const third = await inject(dir, "count")
  const otherSession = await inject(dir, "count-other")
  const noSession = await inject(dir)

  assert(first?.turn_count === 1, `first turn → turn_count 1 (got ${String(first?.turn_count)})`)
  assert(second?.turn_count === 2 && third?.turn_count === 3, `subsequent turns increment (2, 3; got ${String(second?.turn_count)}, ${String(third?.turn_count)})`)
  assert(otherSession?.turn_count === 1, `another session starts at 1 (got ${String(otherSession?.turn_count)})`)
  assert(noSession?.turn_count === 1, `input without sessionID uses its own counter (got ${String(noSession?.turn_count)})`)
}

async function testCounterSurvivesPluginRebuild() {
  console.log("\nTest 3: the counter lives in memory, not in a plugin instance")

  const dir = project()
  await inject(dir, "rebuild")
  const rebuilt = await inject(dir, "rebuild")

  assert(rebuilt?.turn_count === 2, `a rebuilt plugin instance continues the session count (got ${String(rebuilt?.turn_count)})`)
}

async function testStateOnlyWrittenWhenInjecting() {
  console.log("\nTest 4: no injection, no state write")

  const disabled = project()
  const cold = emptyProject()

  assert((await inject(disabled, "s4", { enabled: false })) === null, "enabled:false → no hook, no state file")
  assert((await inject(cold, "s4")) === null, "cold start (no topic on disk) → no state file, as before")
}

// ─── Run all tests ───

async function main() {
  console.log("=== inject telemetry tests ===")
  mkdirSync(root, { recursive: true })

  await testVersionStamp()
  await testTurnCountPerSession()
  await testCounterSurvivesPluginRebuild()
  await testStateOnlyWrittenWhenInjecting()

  rmSync(root, { recursive: true, force: true })

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
