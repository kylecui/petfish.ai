/**
 * Idempotent system-prompt injection (D57 + round-4 review P5/P6).
 *
 * OpenCode can hand `experimental.chat.system.transform` a system array that
 * already carries this plugin's block (a second pass in the same request, a
 * cached prefix, a session restart). Every shipped injection must end with
 * exactly ONE copy of its own marked block: strip the previous wrapper-shaped
 * element, append the current block, and leave every byte outside the plugin's
 * own wrapper untouched.
 *
 * `stripBlock` may only remove an array element that is itself a complete
 * wrapper: it starts with the start marker, ends with the end marker, and
 * contains no second start/end marker. Marker text inside prose, a code fence,
 * a nested/ambiguous wrapper, or an unterminated start is left alone.
 *
 * Run: npx tsx tests/plugin/system-prompt-idempotency.test.ts
 */

import rulesPlugin from "../../.opencode/plugin/system-prompt-rules.ts"
import gatewayPlugin from "../../.opencode/plugin/companion-gateway.ts"
import governancePlugin from "../../.opencode/plugin/governance.ts"
import injectPlugin from "../../.opencode/plugin/system-prompt-context-inject.ts"
import epistemicPlugin from "../../.opencode/plugin/epistemic.ts"
import { getSession } from "../../.opencode/plugin/lib/store.ts"
import { createHash } from "node:crypto"
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

// Do not spawn `opencode`: the context-inject plugin probes `opencode --version`
// on its first transform. Hide it from PATH so the probe fails fast instead.
const PF_SEP = process.platform === "win32" ? ";" : ":"
process.env.PATH = (process.env.PATH ?? "")
  .split(PF_SEP)
  .filter((entry) => !/opencode/i.test(entry) && !/chocolatey/i.test(entry))
  .join(PF_SEP)

type Factory = (
  input: { directory: string; agent?: string; sessionID?: string },
  options?: unknown,
) => Promise<Record<string, unknown>>
type Hook = (input: unknown, output: { system: string[] }) => Promise<void>

const SYSTEM_TRANSFORM = "experimental.chat.system.transform"
const REPO = join(import.meta.dirname, "..", "..")
const NUL = "\u0000"

// ─── Marker slots ───

interface Slot {
  start: string
  end: string
  heading: string
}

const SLOT_RULES: Slot = {
  start: "<!-- petfish-plugin:system-prompt-rules:start -->",
  end: "<!-- petfish-plugin:system-prompt-rules:end -->",
  heading: "## Pack-Specific Rules (Injected by Plugin)",
}
const SLOT_GATEWAY: Slot = {
  start: "<!-- petfish-plugin:companion-gateway:start -->",
  end: "<!-- petfish-plugin:companion-gateway:end -->",
  heading: "## Companion Gateway (Programmatic)",
}
const SLOT_CHARTER: Slot = {
  start: "<!-- petfish-plugin:governance-charter:start -->",
  end: "<!-- petfish-plugin:governance-charter:end -->",
  heading: "<petfish-governance-charter>",
}
const SLOT_ROUTING: Slot = {
  start: "<!-- petfish-plugin:governance-routing:start -->",
  end: "<!-- petfish-plugin:governance-routing:end -->",
  heading: "<petfish-routing-hint>",
}
const SLOT_CONTEXT: Slot = {
  start: "<!-- petfish-plugin:system-prompt-context-inject:start -->",
  end: "<!-- petfish-plugin:system-prompt-context-inject:end -->",
  heading: "## Topics",
}
const SLOT_EPISTEMIC: Slot = {
  start: "<!-- petfish-plugin:epistemic:start -->",
  end: "<!-- petfish-plugin:epistemic:end -->",
  heading: "<petfish-epistemic-escalation>",
}

// ─── Project fixtures ───

const root = join(tmpdir(), `prompt-idempotency-${Date.now()}`)
let counter = 0

function freshDir(): string {
  const dir = join(root, `p${counter++}`)
  mkdirSync(dir, { recursive: true })
  return dir
}

/** Project with one agents-rules file so system-prompt-rules has a block to inject. */
function rulesProject(): string {
  const dir = freshDir()
  const rulesDir = join(dir, ".opencode", "agents-rules")
  mkdirSync(rulesDir, { recursive: true })
  writeFileSync(join(rulesDir, "sample.md"), "## Sample rule\nBe precise.\n")
  return dir
}

/** Project with a project-mode file (governance role + gateway mode read). */
function modeProject(): string {
  const dir = freshDir()
  const opencodeDir = join(dir, ".opencode")
  mkdirSync(opencodeDir, { recursive: true })
  writeFileSync(
    join(opencodeDir, "project-mode.yaml"),
    "depth: balanced\nrigor: false\norchestrator_agents: [sisyphus, atlas]\n",
  )
  return dir
}

/** Project with an active topic so context-inject reaches the Layer B block. */
function topicProject(): string {
  const dir = freshDir()
  const fishTrail = join(dir, ".petfish", "fish-trail")
  mkdirSync(join(fishTrail, "topics"), { recursive: true })
  writeFileSync(
    join(fishTrail, "topic-registry.json"),
    JSON.stringify({
      active_topic: "topic_alpha",
      topics: { topic_alpha: { title: "Alpha", status: "active" } },
    }),
  )
  writeFileSync(
    join(fishTrail, "topics", "topic_alpha.json"),
    JSON.stringify({ title: "Alpha", summary: "Alpha work in progress." }),
  )
  return dir
}

const EPI_SESSION = "epi-idempotency"

/** Project with epistemic enabled so its system transform is live. */
function epistemicProject(): string {
  const dir = freshDir()
  const opencodeDir = join(dir, ".opencode")
  mkdirSync(opencodeDir, { recursive: true })
  writeFileSync(join(opencodeDir, "project-mode.yaml"), "epistemic:\n  enabled: true\n")
  return dir
}

/** Arm the shared session with a pending escalation before each epistemic call. */
function armEpistemic(): void {
  getSession(EPI_SESSION).pendingEscalation = { turn: 1, reasons: ["repeated-failure"] }
}

interface Spec {
  id: string
  factory: Factory
  options: unknown
  project: () => string
  input: () => unknown
  /** Side effect required before each transform invocation (epistemic escalation). */
  prepare?: () => void
  slots: Slot[]
}

const SPECS: Spec[] = [
  {
    id: "system-prompt-rules",
    factory: rulesPlugin as unknown as Factory,
    options: { mode: "all" },
    project: rulesProject,
    input: () => ({}),
    slots: [SLOT_RULES],
  },
  {
    id: "companion-gateway",
    factory: gatewayPlugin as unknown as Factory,
    options: { enabled: true },
    project: modeProject,
    input: () => ({}),
    slots: [SLOT_GATEWAY],
  },
  {
    id: "governance",
    factory: governancePlugin as unknown as Factory,
    options: { enabled: true },
    project: modeProject,
    input: () => ({ sessionID: "gov-idempotency", agent: "sisyphus" }),
    slots: [SLOT_CHARTER, SLOT_ROUTING],
  },
  {
    id: "system-prompt-context-inject",
    factory: injectPlugin as unknown as Factory,
    options: { enabled: true },
    project: topicProject,
    input: () => ({ sessionID: "ctx-idempotency" }),
    slots: [SLOT_CONTEXT],
  },
  {
    id: "epistemic",
    factory: epistemicPlugin as unknown as Factory,
    options: {},
    project: epistemicProject,
    input: () => ({ sessionID: EPI_SESSION }),
    prepare: armEpistemic,
    slots: [SLOT_EPISTEMIC],
  },
]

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

function count(text: string, needle: string): number {
  let n = 0
  let from = 0
  while (true) {
    const at = text.indexOf(needle, from)
    if (at === -1) return n
    n++
    from = at + needle.length
  }
}

/** A complete wrapper element: starts with start, ends with end, no second marker. */
function isWrapper(text: string, start: string, end: string): boolean {
  return (
    text.length >= start.length + end.length &&
    text.startsWith(start) &&
    text.endsWith(end) &&
    text.indexOf(start, start.length) === -1 &&
    text.indexOf(end) === text.length - end.length
  )
}

function countWrapper(system: string[], start: string, end: string): number {
  return system.filter((element) => isWrapper(element, start, end)).length
}

async function hookFor(spec: Spec): Promise<Hook> {
  const instance = await spec.factory({ directory: spec.project() }, spec.options)
  const hook = instance[SYSTEM_TRANSFORM] as Hook | undefined
  if (!hook) throw new Error(`${spec.id}: system transform not registered`)
  return hook
}

async function apply(spec: Spec, hook: Hook, system: string[]): Promise<string[]> {
  spec.prepare?.()
  const output = { system: system.slice() }
  await hook(spec.input(), output)
  return output.system
}

// ─── Tests ───

async function testTwiceEqualsOnce() {
  console.log("\nTest 1: applying the transform twice equals applying it once")

  for (const spec of SPECS) {
    const hook = await hookFor(spec)
    const once = await apply(spec, hook, ["BASE-D57"])
    const twice = await apply(spec, hook, once)
    assert(once.join(NUL) === twice.join(NUL), `${spec.id}: twice === once (byte-identical)`)
    for (const slot of spec.slots) {
      assert(countWrapper(once, slot.start, slot.end) === 1, `${spec.id}: one ${slot.start} block after once`)
    }
  }
}

async function testOldBlockReplaced() {
  console.log("\nTest 2: an old wrapper is replaced by the current block, exactly once")

  for (const spec of SPECS) {
    const hook = await hookFor(spec)
    const system: string[] = ["PRE-D57"]
    for (const [index, slot] of spec.slots.entries()) {
      system.push(`${slot.start}\nSTALE-BODY-D57-${index}\n${slot.end}`)
    }
    system.push("POST-D57")
    const out = await apply(spec, hook, system)
    const text = out.join(NUL)

    for (const [index, slot] of spec.slots.entries()) {
      assert(!text.includes(`STALE-BODY-D57-${index}`), `${spec.id}: stale ${slot.start} body removed`)
      assert(countWrapper(out, slot.start, slot.end) === 1, `${spec.id}: exactly one ${slot.start} wrapper`)
    }
    assert(out.includes("PRE-D57") && out.includes("POST-D57"), `${spec.id}: neighbours kept`)
  }
}

function adversarialElements(slot: Slot): Array<{ label: string; text: string }> {
  return [
    {
      label: "code fence",
      text: "```\n" + slot.start + "\nquoted example\n" + slot.end + "\n```",
    },
    {
      label: "prose",
      text: `Documentation quotes ${slot.start} and ${slot.end} inline, not as a block.`,
    },
    {
      label: "nested",
      text: slot.start + "outer " + slot.start + "inner" + slot.end + " tail" + slot.end,
    },
    {
      label: "unterminated",
      text: slot.start + "\nincomplete block without an end marker",
    },
  ]
}

async function testMarkerTextPreserved() {
  console.log("\nTest 3: marker text outside a complete wrapper is never edited")

  for (const spec of SPECS) {
    const hook = await hookFor(spec)
    const system: string[] = []
    const expected: string[] = []
    for (const slot of spec.slots) {
      for (const item of adversarialElements(slot)) {
        system.push(item.text)
        expected.push(item.text)
      }
    }
    const out = await apply(spec, hook, system)
    for (const element of expected) {
      assert(out.includes(element), `${spec.id}: marker text preserved verbatim (${element.slice(0, 24)}…)`)
    }
    for (const slot of spec.slots) {
      assert(countWrapper(out, slot.start, slot.end) === 1, `${spec.id}: one real ${slot.start} wrapper injected`)
    }
  }
}

async function testOutsideTextUntouched() {
  console.log("\nTest 4: unrelated text before/after is byte-identical; heading mentions are kept")

  for (const spec of SPECS) {
    const hook = await hookFor(spec)
    const before = "UNRELATED-BEFORE-D57"
    const after = "UNRELATED-AFTER-D57"
    const mention = `Inline prose that merely mentions ${spec.slots.map((s) => s.heading).join(" and ")} and is not a block.`
    const out = await apply(spec, hook, [before, mention, after])

    assert(out.includes(before), `${spec.id}: text before untouched`)
    assert(out.includes(after), `${spec.id}: text after untouched`)
    assert(out.includes(mention), `${spec.id}: heading-mention paragraph kept`)
    for (const slot of spec.slots) {
      assert(countWrapper(out, slot.start, slot.end) === 1, `${spec.id}: one ${slot.start} block injected`)
    }
  }
}

async function testEmptyAndPlain() {
  console.log("\nTest 5: empty and marker-free input behave as before (single append)")

  for (const spec of SPECS) {
    const emptyHook = await hookFor(spec)
    const empty = await apply(spec, emptyHook, [])
    for (const slot of spec.slots) {
      assert(countWrapper(empty, slot.start, slot.end) === 1, `${spec.id}: empty system → one ${slot.start} block`)
    }

    const plainHook = await hookFor(spec)
    const plain = await apply(spec, plainHook, ["PLAIN-D57"])
    assert(plain.includes("PLAIN-D57"), `${spec.id}: plain text kept`)
    for (const slot of spec.slots) {
      assert(countWrapper(plain, slot.start, slot.end) === 1, `${spec.id}: plain system → one ${slot.start} block`)
    }
  }
}

async function testSmartModeDropsStaleBlock() {
  console.log("\nTest 6: rules smart mode removes a block when the new topic no longer matches")

  const dir = freshDir()
  const opencodeDir = join(dir, ".opencode")
  const rulesDir = join(opencodeDir, "agents-rules")
  const fishTrail = join(dir, ".petfish", "fish-trail")
  mkdirSync(rulesDir, { recursive: true })
  mkdirSync(join(fishTrail, "topics"), { recursive: true })
  writeFileSync(join(rulesDir, "course-skills.md"), "## Course rule\nTeach clearly.\n")

  const setTopic = (id: string, title: string) => {
    writeFileSync(
      join(fishTrail, "topic-registry.json"),
      JSON.stringify({ active_topic: id, topics: { [id]: { title, status: "active" } } }),
    )
    writeFileSync(join(fishTrail, "topics", `${id}.json`), JSON.stringify({ title }))
  }

  setTopic("topic_course", "Course design")
  const instance = (await (rulesPlugin as unknown as Factory)(
    { directory: dir },
    { mode: "smart" },
  )) as Record<string, unknown>
  const hook = instance[SYSTEM_TRANSFORM] as Hook
  const output = { system: [] as string[] }

  await hook({}, output)
  assert(countWrapper(output.system, SLOT_RULES.start, SLOT_RULES.end) === 1, "smart: matching topic injects one block")

  setTopic("topic_other", "Unrelated tangent")
  await hook({}, output)
  assert(countWrapper(output.system, SLOT_RULES.start, SLOT_RULES.end) === 0, "smart: no matching topic leaves zero blocks")
}

function sha256(path: string): string {
  return createHash("sha256").update(readFileSync(path)).digest("hex")
}

async function testCopyParity() {
  console.log("\nTest 7: every changed file is byte-identical across its copies")

  const entries: Array<{ file: string; roots: string[] }> = [
    {
      file: "system-prompt-rules.ts",
      roots: [join(REPO, "lib", "plugin"), join(REPO, ".opencode", "plugin")],
    },
    {
      file: "companion-gateway.ts",
      roots: [
        join(REPO, "lib", "plugin"),
        join(REPO, ".opencode", "plugin"),
        join(REPO, "packs", "core", "petfish-companion-skill", ".opencode", "plugin"),
      ],
    },
    {
      file: "epistemic.ts",
      roots: [
        join(REPO, "lib", "plugin"),
        join(REPO, ".opencode", "plugin"),
        join(REPO, "packs", "core", "petfish-companion-skill", ".opencode", "plugin"),
      ],
    },
    {
      file: "governance.ts",
      roots: [
        join(REPO, "lib", "plugin"),
        join(REPO, ".opencode", "plugin"),
        join(REPO, "packs", "core", "petfish-companion-skill", ".opencode", "plugin"),
      ],
    },
    {
      file: "system-prompt-context-inject.ts",
      roots: [
        join(REPO, "lib", "plugin"),
        join(REPO, ".opencode", "plugin"),
        join(REPO, "packs", "core", "fish-trail", ".opencode", "plugin"),
      ],
    },
    {
      file: "inject.ts",
      roots: [
        join(REPO, "lib", "plugin", "lib"),
        join(REPO, ".opencode", "plugin", "lib"),
        join(REPO, "packs", "core", "petfish-companion-skill", ".opencode", "plugin", "lib"),
        join(REPO, "packs", "core", "fish-trail", ".opencode", "plugin", "lib"),
      ],
    },
  ]

  for (const entry of entries) {
    const hashes = new Map<string, string>()
    for (const root of entry.roots) {
      const path = join(root, entry.file)
      if (!existsSync(path)) {
        assert(false, `${entry.file}: missing copy at ${path}`)
        continue
      }
      hashes.set(path, sha256(path))
    }
    const unique = new Set(hashes.values())
    assert(unique.size === 1, `${entry.file}: all ${entry.roots.length} copies identical (distinct=${unique.size})`)
  }
}

// ─── Run all tests ───

async function main() {
  console.log("=== system-prompt idempotency tests ===")
  mkdirSync(root, { recursive: true })

  await testTwiceEqualsOnce()
  await testOldBlockReplaced()
  await testMarkerTextPreserved()
  await testOutsideTextUntouched()
  await testEmptyAndPlain()
  await testSmartModeDropsStaleBlock()
  await testCopyParity()

  rmSync(root, { recursive: true, force: true })

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
