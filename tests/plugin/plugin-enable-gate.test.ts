/**
 * Three-state enable gate for the two fish-trail topic plugins.
 *
 * Rule ("key absent = legacy behavior"):
 *   explicit enabled:false → OFF · explicit enabled:true → ON · absent → ON
 *
 * OpenCode does not deliver tuple options at runtime (#158), so both plugins
 * re-read their own opencode.json entry. These tests drive both delivery paths
 * — the function argument and the opencode.json entry — and pin the legacy
 * scenario from the field: an old tuple with no `enabled` key plus the gated
 * plugin files must stay live, not die silently.
 *
 * Run: npx tsx tests/plugin/plugin-enable-gate.test.ts
 */

import injectPlugin from "../../.opencode/plugin/system-prompt-context-inject.ts"
import filterPlugin from "../../.opencode/plugin/topic-context-filter.ts"
import { existsSync, mkdirSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

type Factory = (input: { directory: string }, options?: unknown) => Promise<Record<string, unknown>>

type GatePlugin = {
  name: string
  factory: Factory
  hooks: string[]
  /** Runs the plugin's live pipeline once in `dir`; returns evidence that it executed. */
  probe: (instance: Record<string, unknown>, dir: string) => Promise<boolean>
}

const FILTER_NAME = "topic-context-filter"
const INJECT_NAME = "system-prompt-context-inject"
const SYSTEM_TRANSFORM = "experimental.chat.system.transform"
const MESSAGES_TRANSFORM = "experimental.chat.messages.transform"

const PLUGINS: GatePlugin[] = [
  {
    name: FILTER_NAME,
    factory: filterPlugin as unknown as Factory,
    hooks: [MESSAGES_TRANSFORM],
    probe: async (instance, dir) => {
      // A live filter runs its pipeline and leaves a trace in filter-debug.log,
      // even when it decides to skip the (short) conversation.
      const hook = instance[MESSAGES_TRANSFORM] as (input: unknown, output: { messages: unknown[] }) => Promise<void>
      await hook({}, { messages: [{ info: { role: "user" }, parts: [{ type: "text", text: "hi" }] }] })
      return existsSync(join(dir, ".petfish", "fish-trail", "filter-debug.log"))
    },
  },
  {
    name: INJECT_NAME,
    factory: injectPlugin as unknown as Factory,
    hooks: [SYSTEM_TRANSFORM, MESSAGES_TRANSFORM],
    probe: async (instance) => {
      // With no topic on disk a live injector pushes the cold-start block.
      const hook = instance[SYSTEM_TRANSFORM] as (input: unknown, output: { system: string[] }) => Promise<void>
      const output = { system: [] as string[] }
      await hook({}, output)
      return output.system.length === 1 && String(output.system[0]).includes("## Topics")
    },
  },
]

// ─── Project fixtures ───

const root = join(tmpdir(), `topic-gate-test-${Date.now()}`)
let projectCounter = 0

/** Fresh project directory; writes `config` as opencode.json when given (string = raw file body). */
function project(config?: unknown): string {
  const dir = join(root, `p${projectCounter++}`)
  mkdirSync(dir, { recursive: true })
  if (config !== undefined) {
    writeFileSync(join(dir, "opencode.json"), typeof config === "string" ? config : JSON.stringify(config))
  }
  return dir
}

/** opencode.json registration for a plugin: plain string, or [path, options] tuple. */
function registration(name: string, options?: unknown): unknown {
  const path = `.opencode/plugin/${name}.ts`
  return options === undefined ? path : [path, options]
}

function configWith(...entries: unknown[]): { plugin: unknown[] } {
  return { plugin: entries }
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

/**
 * Build the plugin in a fresh project and report whether it is live.
 * "ON" = every hook registered; "OFF" = inert ({ name } only, no hook).
 */
async function gate(plugin: GatePlugin, fnOptions: unknown, config?: unknown): Promise<"ON" | "OFF"> {
  const instance = await plugin.factory({ directory: project(config) }, fnOptions)
  const live = plugin.hooks.every((h) => h in instance)
  const inert = Object.keys(instance).length === 1 && instance.name === plugin.name
  if (live === inert) {
    throw new Error(`${plugin.name}: inconsistent plugin shape ${JSON.stringify(Object.keys(instance))}`)
  }
  return live ? "ON" : "OFF"
}

async function expectGate(
  plugin: GatePlugin,
  fnOptions: unknown,
  config: unknown | undefined,
  expected: "ON" | "OFF",
  msg: string,
) {
  const actual = await gate(plugin, fnOptions, config)
  assert(actual === expected, `${plugin.name}: ${msg} → ${expected} (got ${actual})`)
}

// ─── Tests ───

async function testFunctionArgument() {
  console.log("\nTest 1: gate via function argument")

  for (const p of PLUGINS) {
    await expectGate(p, { enabled: false }, undefined, "OFF", "fn {enabled:false}")
    await expectGate(p, { enabled: true }, undefined, "ON", "fn {enabled:true}")
    await expectGate(p, undefined, undefined, "ON", "no options + no opencode.json (absent everywhere)")
    await expectGate(p, {}, undefined, "ON", "empty fn options (absent)")
    await expectGate(p, { debug: false }, undefined, "ON", "fn options without the key (absent)")
  }
}

async function testConfigEntry() {
  console.log("\nTest 2: gate via opencode.json entry (the runtime path, #158)")

  for (const p of PLUGINS) {
    await expectGate(p, undefined, configWith(registration(p.name, { enabled: false })), "OFF", "tuple {enabled:false}")
    await expectGate(p, undefined, configWith(registration(p.name, { enabled: true })), "ON", "tuple {enabled:true}")
    await expectGate(p, undefined, configWith(registration(p.name, {})), "ON", "tuple {} (key absent)")
    await expectGate(p, undefined, configWith(registration(p.name, { debug: false })), "ON", "tuple without the key (legacy)")
    await expectGate(p, undefined, configWith(registration(p.name)), "ON", "plain-string registration (legacy)")
    await expectGate(p, undefined, configWith(registration("some-other-plugin", { enabled: false })), "ON", "no entry for this plugin")
    await expectGate(p, undefined, configWith(), "ON", "empty plugin array")
    await expectGate(p, undefined, "{ not json", "ON", "unparseable opencode.json → defaults")
  }
}

async function testLayerPrecedence() {
  console.log("\nTest 3: an explicit value always beats an absent one, whichever layer it sits in")

  for (const p of PLUGINS) {
    await expectGate(p, { enabled: true }, configWith(registration(p.name, { enabled: false })), "ON", "fn {enabled:true} over tuple {enabled:false}")
    await expectGate(p, { enabled: false }, configWith(registration(p.name, { enabled: true })), "OFF", "fn {enabled:false} over tuple {enabled:true}")
    await expectGate(p, { debug: false }, configWith(registration(p.name, { enabled: false })), "OFF", "fn without key + tuple {enabled:false}")
    await expectGate(p, { debug: false }, configWith(registration(p.name, { enabled: true })), "ON", "fn without key + tuple {enabled:true}")
  }
}

async function testExplicitNonBoolean() {
  console.log("\nTest 4: a present-but-not-true value is an explicit OFF, never 'absent'")

  for (const p of PLUGINS) {
    await expectGate(p, { enabled: "false" }, undefined, "OFF", "fn {enabled:\"false\"}")
    await expectGate(p, { enabled: null }, undefined, "OFF", "fn {enabled:null}")
    await expectGate(p, undefined, configWith(registration(p.name, { enabled: 0 })), "OFF", "tuple {enabled:0}")
  }
}

async function testLegacyTupleStaysLive() {
  console.log("\nTest 5: legacy tuple (no enabled key) + gated plugin files stays live and injects")

  for (const p of PLUGINS) {
    // Hand-written tuple from before the key existed, exactly what a remote
    // install still carries after its plugin files are upgraded.
    const dir = project(configWith(registration(p.name, { maxTopics: 5, safetyWindow: 5 })))
    const instance = await p.factory({ directory: dir }, undefined)
    assert(await p.probe(instance, dir), `${p.name}: pipeline executed under a legacy tuple`)

    // Same project shape, but the key written explicitly by the manifest channel.
    const offDir = project(configWith(registration(p.name, { enabled: false })))
    const offInstance = await p.factory({ directory: offDir }, undefined)
    assert(!(p.hooks[0] in offInstance), `${p.name}: explicit false registers no hook`)
  }
}

// ─── Run all tests ───

async function main() {
  console.log("=== topic plugin enable gate tests ===")
  mkdirSync(root, { recursive: true })

  await testFunctionArgument()
  await testConfigEntry()
  await testLayerPrecedence()
  await testExplicitNonBoolean()
  await testLegacyTupleStaysLive()

  rmSync(root, { recursive: true, force: true })

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
