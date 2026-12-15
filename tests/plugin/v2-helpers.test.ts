/**
 * Tests for `lib/plugin/lib/v2-helpers.ts`.
 *
 * Covers:
 *   - D57 double-call idempotency and exact marker format for system injection
 *   - preservation of unrelated / adversarial system parts
 *   - prompt and tool-result text extraction (completed string/object/content
 *     array + error + maxChars)
 *   - message text extraction across parts
 *   - pair-safe filtering and its in-place variant, including atomic
 *     tool-call/tool-result pair retention across separate assistant + tool
 *     messages, multi-tool calls, transitive retention, and dropping both sides
 *     of a pair together
 *
 * Run: npx --yes tsx tests/plugin/v2-helpers.test.ts
 */

import {
  applyPairSafeDropInPlace,
  extractMessageText,
  extractPromptText,
  extractToolResultText,
  injectSystemBlockV2,
  pairSafeFilter,
  type V2Message,
  type V2SystemPart,
  type V2ToolExecuteAfter,
} from "../../lib/plugin/lib/v2-helpers.ts"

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

const START = (name: string) => `<!-- petfish-plugin:${name}:start -->`
const END = (name: string) => `<!-- petfish-plugin:${name}:end -->`

function isOwnWrapper(part: V2SystemPart, name: string): boolean {
  if (part.type !== "text") return false
  const start = START(name)
  const end = END(name)
  const text = part.text
  // Same rule as inject.ts `isWrapper`: a complete wrapper has exactly one
  // start marker at the front, one end marker at the back, and nothing nested.
  return (
    text.length >= start.length + end.length &&
    text.startsWith(start) &&
    text.endsWith(end) &&
    text.indexOf(start, start.length) === -1 &&
    text.indexOf(end) === text.length - end.length
  )
}

function countOwnWrappers(system: V2SystemPart[], name: string): number {
  return system.filter((part) => isOwnWrapper(part, name)).length
}

// ---------------------------------------------------------------------------
// 1. D57 idempotency
// ---------------------------------------------------------------------------

function testInjectionIdempotency(): void {
  console.log("\nTest 1: injectSystemBlockV2 is idempotent and byte-exact")

  const system: V2SystemPart[] = [
    { type: "text", text: "BASE" },
    { type: "text", text: "SECOND" },
  ]
  const reference = system

  injectSystemBlockV2(system, "system-prompt-rules", "RULE-BODY")
  const once = JSON.stringify(system)
  assert(system === reference, "array reference is never rebound")
  assert(countOwnWrappers(system, "system-prompt-rules") === 1, "exactly one wrapper after first call")

  injectSystemBlockV2(system, "system-prompt-rules", "RULE-BODY")
  const twice = JSON.stringify(system)
  assert(once === twice, "second call yields byte-identical array")
  assert(countOwnWrappers(system, "system-prompt-rules") === 1, "still exactly one wrapper after second call")
  assert(system[0].text === "BASE" && system[1].text === "SECOND", "unrelated parts preserved verbatim")
  assertEqual(
    system[system.length - 1].text,
    `${START("system-prompt-rules")}RULE-BODY${END("system-prompt-rules")}`,
    "exact marker format and content",
  )

  // A stale wrapper is replaced, not duplicated.
  const stale: V2SystemPart[] = [
    { type: "text", text: "PRE" },
    { type: "text", text: `${START("governance")}STALE-BODY${END("governance")}` },
    { type: "text", text: "POST" },
  ]
  injectSystemBlockV2(stale, "governance", "FRESH-BODY")
  const serialized = JSON.stringify(stale)
  assert(!serialized.includes("STALE-BODY"), "stale body removed")
  assert(serialized.includes("PRE") && serialized.includes("POST"), "neighbours kept")
  assert(countOwnWrappers(stale, "governance") === 1, "one fresh governance wrapper")
}

// ---------------------------------------------------------------------------
// 2. Unrelated / adversarial system parts
// ---------------------------------------------------------------------------

function testUnrelatedPartsPreserved(): void {
  console.log("\nTest 2: marker text outside a complete wrapper is never edited")

  const name = "epistemic"
  const adversarial: string[] = [
    "```\n" + START(name) + "\nquoted example\n" + END(name) + "\n```",
    `Documentation quotes ${START(name)} and ${END(name)} inline, not as a block.`,
    START(name) + "outer " + START(name) + "inner" + END(name) + " tail" + END(name),
    START(name) + "\nunterminated block without an end marker",
    `${START("other-plugin")}foreign${END("other-plugin")}`,
  ]

  const system: V2SystemPart[] = adversarial.map((text) => ({ type: "text", text }))
  injectSystemBlockV2(system, name, "OWN-BODY")

  for (const element of adversarial) {
    const present = system.some((part) => part.type === "text" && part.text === element)
    assert(present, `preserved verbatim: ${element.slice(0, 30).replace(/\n/g, "\\n")}…`)
  }
  assert(countOwnWrappers(system, name) === 1, "exactly one real wrapper injected")
}

// ---------------------------------------------------------------------------
// 3. Prompt text
// ---------------------------------------------------------------------------

function testExtractPromptText(): void {
  console.log("\nTest 3: extractPromptText")

  assertEqual(extractPromptText({ text: "hello world" }), "hello world", "returns prompt text")
  assertEqual(extractPromptText({ text: "" }), "", "empty text stays empty")
  assertEqual(extractPromptText({ text: "with files", files: [] }), "with files", "files do not affect text")
  assertEqual(extractPromptText(undefined as unknown as { text: string }), "", "undefined prompt is safe")
  assertEqual(extractPromptText({} as { text: string }), "", "missing text is safe")
}

// ---------------------------------------------------------------------------
// 4. Tool result text
// ---------------------------------------------------------------------------

const AFTER_BASE = {
  tool: "read",
  codemode: false,
  sessionID: "session-1",
  agent: "sisyphus",
  messageID: "message-1",
  id: "call-1",
  input: {},
}

function completed(result: Record<string, unknown>): V2ToolExecuteAfter {
  return { ...AFTER_BASE, status: "completed", result } as V2ToolExecuteAfter
}

function errored(message: string): V2ToolExecuteAfter {
  return { ...AFTER_BASE, status: "error", error: { message } } as V2ToolExecuteAfter
}

function testExtractToolResultText(): void {
  console.log("\nTest 4: extractToolResultText")

  assertEqual(extractToolResultText(completed({ output: "plain output" })), "plain output", "completed string output")
  assertEqual(extractToolResultText(completed({ content: "content string" })), "content string", "completed string content")
  assertEqual(
    extractToolResultText(
      completed({
        content: [
          { type: "text", text: "first" },
          { type: "file", uri: "file://x", mime: "text/plain" },
          { type: "text", text: "second" },
        ],
      }),
    ),
    "first\nsecond",
    "completed content array joins text parts and skips files",
  )
  assertEqual(
    extractToolResultText(completed({ output: { ok: true, n: 2 } })),
    '{"ok":true,"n":2}',
    "completed non-string output is JSON-stringified",
  )
  assertEqual(
    extractToolResultText(completed({ output: "", content: "fallback to content" })),
    "fallback to content",
    "empty string output falls back to content",
  )
  assertEqual(
    extractToolResultText(completed({ output: "output wins", content: "content loses" })),
    "output wins",
    "non-empty string output wins over content",
  )
  assertEqual(extractToolResultText(completed({})), "", "completed with no output/content is empty")
  assertEqual(extractToolResultText(errored("boom")), "boom", "error reads error.message")
  assertEqual(extractToolResultText(completed({ output: "abcdef" }), 3), "abc", "maxChars truncates")
  assertEqual(extractToolResultText(errored("abcdef"), 2), "ab", "maxChars truncates error text")
  assertEqual(extractToolResultText(completed({ output: "abcdef" }), undefined), "abcdef", "undefined maxChars keeps all")
}

// ---------------------------------------------------------------------------
// 5. Message text
// ---------------------------------------------------------------------------

function testExtractMessageText(): void {
  console.log("\nTest 5: extractMessageText")

  const mixed: V2Message = {
    role: "assistant",
    content: [
      { type: "text", text: "one" },
      { type: "tool-call", id: "call-1", name: "read", input: {} },
      { type: "text", text: "two" },
    ],
  }
  assertEqual(extractMessageText(mixed), "one\ntwo", "joins text parts and skips tool parts")

  assertEqual(extractMessageText({ role: "user", content: [{ type: "text", text: "only" }] }), "only", "single text part")
  assertEqual(
    extractMessageText({ role: "tool", content: [{ type: "tool-result", id: "c", name: "n", result: { type: "text", value: "v" } }] }),
    "",
    "tool-result parts are not text",
  )
  assertEqual(extractMessageText({ role: "system", content: [] }), "", "empty content is empty")
  assertEqual(extractMessageText({ role: "user" } as unknown as V2Message), "", "missing content is safe")
}

// ---------------------------------------------------------------------------
// 6. Pair-safe filtering
// ---------------------------------------------------------------------------

const user: V2Message = { role: "user", content: [{ type: "text", text: "u" }] }
const assistantTwoCalls: V2Message = {
  role: "assistant",
  content: [
    { type: "tool-call", id: "call-1", name: "read", input: {} },
    { type: "tool-call", id: "call-2", name: "edit", input: {} },
  ],
}
const assistantOneCall: V2Message = {
  role: "assistant",
  content: [{ type: "tool-call", id: "call-1", name: "read", input: {} }],
}
const toolResult1: V2Message = {
  role: "tool",
  content: [{ type: "tool-result", id: "call-1", name: "read", result: { type: "text", value: "r1" } }],
}
const toolResult2: V2Message = {
  role: "tool",
  content: [{ type: "tool-result", id: "call-2", name: "edit", result: { type: "text", value: "r2" } }],
}
const plainAssistant: V2Message = { role: "assistant", content: [{ type: "text", text: "plain" }] }

function isAssistant(msg: V2Message): boolean {
  return msg.role === "assistant"
}

function isResult(msg: V2Message, id: string): boolean {
  return msg.content.some((part) => part.type === "tool-result" && (part as { id: string }).id === id)
}

function testPairSafeFilter(): void {
  console.log("\nTest 6: pairSafeFilter keeps tool pairs atomic")

  const multi = [user, assistantTwoCalls, toolResult1, toolResult2]

  // Dropping only one side of a pair is refused.
  let out = pairSafeFilter(multi, (msg) => isResult(msg, "call-1"))
  assert(out.length === 4, "dropping call-1 result alone is refused (assistant kept)")
  out = pairSafeFilter(multi, (msg) => isResult(msg, "call-2"))
  assert(out.length === 4, "dropping call-2 result alone is refused (assistant kept)")
  out = pairSafeFilter(multi, (msg) => isAssistant(msg))
  assert(out.length === 4, "dropping the assistant alone is refused (results kept)")

  // Both sides of every pair are droppable together.
  out = pairSafeFilter(
    multi,
    (msg) => isAssistant(msg) || isResult(msg, "call-1") || isResult(msg, "call-2"),
  )
  assert(out.length === 1 && out[0] === user, "both sides of both pairs dropped together; user kept")

  // A single pair: drop one side only -> refused; drop both -> allowed.
  const single = [user, assistantOneCall, toolResult1]
  out = pairSafeFilter(single, (msg) => msg === toolResult1)
  assert(out.length === 3, "single pair: result retained because assistant kept")
  out = pairSafeFilter(single, (msg) => msg === assistantOneCall)
  assert(out.length === 3, "single pair: assistant retained because result kept")
  out = pairSafeFilter(single, (msg) => msg !== user)
  assert(out.length === 1 && out[0] === user, "single pair: both sides dropped together")

  // Transitive retention: keep only result2 -> assistant and result1 return.
  out = pairSafeFilter(multi, (msg) => msg !== toolResult2)
  assert(out.length === 3, "keeping result2 transitively restores assistant + result1")
  assert(out.includes(assistantTwoCalls) && out.includes(toolResult1) && out.includes(toolResult2), "restored set")
  assert(!out.includes(user), "user (unrelated + droppable) stays dropped")

  // No tool pairs: ordinary drops work.
  const plain = [user, plainAssistant]
  out = pairSafeFilter(plain, (msg) => isAssistant(msg))
  assert(out.length === 1 && out[0] === user, "plain messages drop normally")

  // The input array is never mutated by pairSafeFilter.
  const snapshot = multi.slice()
  pairSafeFilter(
    multi,
    (msg) => isAssistant(msg) || isResult(msg, "call-1") || isResult(msg, "call-2"),
  )
  assert(
    multi.length === snapshot.length && multi.every((msg, index) => msg === snapshot[index]),
    "pairSafeFilter does not mutate its input",
  )
}

function testApplyPairSafeDropInPlace(): void {
  console.log("\nTest 7: applyPairSafeDropInPlace matches the filter and never rebinds")

  const arr = [user, assistantTwoCalls, toolResult1, toolResult2]
  const reference = arr
  const predicate = (msg: V2Message) => msg === user || isAssistant(msg) || isResult(msg, "call-1")

  const expected = pairSafeFilter(arr, predicate)
  applyPairSafeDropInPlace(arr, predicate)

  assert(arr === reference, "same array reference after in-place drop (no rebind)")
  assertEqual(arr, expected, "in-place result matches pairSafeFilter result")
  assert(arr.length === 3, "assistant + both results retained")
  assert(arr[0] === assistantTwoCalls && arr[1] === toolResult1 && arr[2] === toolResult2, "order preserved")

  const bothSides = [user, assistantOneCall, toolResult1]
  const bothReference = bothSides
  applyPairSafeDropInPlace(bothSides, (msg) => msg !== user)
  assert(bothSides === bothReference, "second array reference unchanged")
  assert(bothSides.length === 1 && bothSides[0] === user, "both pair sides removed in place")

  const untouched = [user, plainAssistant]
  applyPairSafeDropInPlace(untouched, () => false)
  assert(untouched.length === 2, "nothing dropped when predicate is false")
}

// ---------------------------------------------------------------------------
// Run
// ---------------------------------------------------------------------------

function main(): void {
  console.log("=== v2-helpers tests ===")

  testInjectionIdempotency()
  testUnrelatedPartsPreserved()
  testExtractPromptText()
  testExtractToolResultText()
  testExtractMessageText()
  testPairSafeFilter()
  testApplyPairSafeDropInPlace()

  console.log(`\n${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main()
