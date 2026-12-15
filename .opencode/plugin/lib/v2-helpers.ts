/**
 * OpenCode v2 plugin helpers.
 *
 * These are deliberately dependency-free: the v2 event/plugin shapes are copied
 * locally from the pinned type definitions of `@opencode/plugin@2.5.1` and
 * `@opencode/ai@2.5.1` (and `@opencode/schema@2.5.1` for `PromptInput.Prompt`
 * and `Tool.Result`). There is **no runtime import of `@opencode/plugin`**, so a
 * v2 plugin directory loads with no `node_modules`.
 *
 * Sources (2.5.1):
 *   - `@opencode/plugin` `dist/promise/plugin.d.ts`   (Context, Plugin)
 *   - `@opencode/plugin` `dist/promise/session.d.ts`  (SessionPrompt, SessionContext,
 *                                                       SessionRequestMessage,
 *                                                       SessionModelRequest)
 *   - `@opencode/plugin` `dist/promise/tool.d.ts`     (ToolHooks)
 *   - `@opencode/plugin` `dist/promise/shell.d.ts`    (ShellCreateBefore)
 *   - `@opencode/plugin` `dist/message.d.ts`          (Message)
 *   - `@opencode/ai`     `dist/schema/messages.d.ts`  (SystemPart, TextPart,
 *                                                       ToolCallPart, ToolResultPart)
 *   - `@opencode/schema` `dist/prompt-input.d.ts`     (PromptInput.Prompt)
 *   - `@opencode/schema` `dist/tool.d.ts`             (Tool.Result, Tool.Error)
 *
 * The rule every helper follows: mutate the object/array the host handed us in
 * place. Adapters must never rebind `ev.system` or `ev.messages`.
 */

import type { ProvenancePart } from "./provenance"
import type { PluginMessageLike } from "./strata"

// ---------------------------------------------------------------------------
// System / content parts
// ---------------------------------------------------------------------------

/** `@opencode/ai` `SystemPart` (dist/schema/messages.d.ts). */
export interface V2SystemPart {
  readonly type: "text"
  readonly text: string
  readonly cache?: unknown
  readonly metadata?: Record<string, unknown>
}

/** `@opencode/ai` `TextPart` (dist/schema/messages.d.ts). */
export interface V2TextPart {
  readonly type: "text"
  readonly text: string
  readonly cache?: unknown
  readonly native?: Record<string, Record<string, unknown>>
  /** @deprecated Provider metadata under its earlier name. */
  readonly providerMetadata?: unknown
}

/** `@opencode/ai` `ToolCallPart` (dist/schema/messages.d.ts). */
export interface V2ToolCallPart {
  readonly type: "tool-call"
  readonly id: string
  readonly name: string
  readonly namespace?: string
  readonly input: unknown
  readonly providerExecuted?: boolean
  readonly cache?: unknown
  readonly native?: Record<string, Record<string, unknown>>
  /** @deprecated Provider metadata under its earlier name. */
  readonly providerMetadata?: unknown
}

/** `@opencode/ai` `ToolResultPart["result"]` (dist/schema/messages.d.ts). */
export type V2ToolResultValue =
  | { readonly type: "json"; readonly value: unknown }
  | { readonly type: "text"; readonly value: unknown }
  | { readonly type: "error"; readonly value: unknown }
  | {
      readonly type: "content"
      readonly value: ReadonlyArray<
        | { readonly type: "text"; readonly text: string }
        | {
            readonly type: "file"
            readonly uri: string
            readonly mime: string
            readonly name?: string
          }
      >
    }

/** `@opencode/ai` `ToolResultPart` (dist/schema/messages.d.ts). */
export interface V2ToolResultPart {
  readonly type: "tool-result"
  readonly id: string
  readonly name: string
  readonly namespace?: string
  readonly result: V2ToolResultValue
  readonly providerExecuted?: boolean
  readonly cache?: unknown
  readonly native?: Record<string, Record<string, unknown>>
  /** @deprecated Provider metadata under its earlier name. */
  readonly providerMetadata?: unknown
}

/**
 * Any other content part (`media`, `reasoning`, `compaction`, `effort`, …).
 * The helpers never read these; the open shape keeps an unknown part valid.
 */
export interface V2OtherPart {
  readonly type: string
  readonly [key: string]: unknown
}

export type V2ContentPart = V2TextPart | V2ToolCallPart | V2ToolResultPart | V2OtherPart

// ---------------------------------------------------------------------------
// Messages
// ---------------------------------------------------------------------------

/**
 * `@opencode/plugin` `Message` (dist/message.d.ts): a model message as hooks
 * see it, with `role` and `content: Part[]`. The index signature tolerates the
 * extra stored-message fields a request message carries.
 */
export interface V2Message {
  readonly id?: string
  readonly role: "system" | "user" | "assistant" | "tool"
  readonly content: ReadonlyArray<V2ContentPart>
  readonly [key: string]: unknown
}

/** `@opencode/plugin` `SessionRequestMessage` (dist/promise/session.d.ts). */
export type V2SessionRequestMessage = V2Message & {
  /** The stored Session message's metadata, for reading only. */
  readonly metadata?: Record<string, unknown>
}

// ---------------------------------------------------------------------------
// Session hooks
// ---------------------------------------------------------------------------

/** `@opencode/schema` `PromptInput.Prompt` (dist/prompt-input.d.ts). */
export interface V2PromptInput {
  text: string
  files?: ReadonlyArray<{ readonly uri: string; readonly [key: string]: unknown }>
  agents?: ReadonlyArray<{ readonly name: string; readonly [key: string]: unknown }>
  skills?: ReadonlyArray<{ readonly id: string; readonly [key: string]: unknown }>
}

/** `@opencode/plugin` `SessionPrompt` (dist/promise/session.d.ts). */
export interface V2SessionPrompt {
  readonly sessionID: string
  readonly messageID: string
  prompt: V2PromptInput
  metadata?: Record<string, unknown>
  delivery: "steer" | "queue"
}

/** `@opencode/plugin` `SessionModelRequest` (dist/promise/session.d.ts). */
export interface V2SessionModelRequest {
  readonly sessionID: string
  readonly agent: string
  readonly model: V2ModelRef
  readonly kind: "primary" | "compaction" | "title" | "generate"
  baseURL?: string
  headers: Record<string, string>
}

/** `@opencode/schema` `Model.Ref` as seen on a hook event. */
export interface V2ModelRef {
  readonly id: string
  readonly providerID: string
  readonly variant?: string
}

/**
 * `@opencode/plugin` `SessionContext` (dist/promise/session.d.ts): the `context`
 * hook's mutable request. `system` and `messages` are edited in place.
 */
export interface V2SessionContext {
  readonly sessionID: string
  readonly model: V2ModelRef
  system: V2SystemPart[]
  messages: V2SessionRequestMessage[]
  options: Record<string, unknown>
  readonly agent: string
  tools: Record<string, { description: string; input: unknown }>
}

// ---------------------------------------------------------------------------
// Tool / shell hooks
// ---------------------------------------------------------------------------

/** `@opencode/schema` `Tool.Content` (dist/tool.d.ts). */
export type V2ToolContent =
  | { readonly type: "text"; readonly text: string }
  | { readonly type: "file"; readonly uri: string; readonly mime: string; readonly name?: string }

/** `@opencode/schema` `Tool.Result` (dist/tool.d.ts), mutable on `ev.result`. */
export interface V2ToolResult {
  output?: unknown
  content?: string | ReadonlyArray<V2ToolContent>
  metadata?: Record<string, unknown>
}

/** `@opencode/schema` `Tool.Error` (dist/tool.d.ts), mutable on `ev.error`. */
export interface V2ToolError {
  message: string
  error?: unknown
  metadata?: Record<string, unknown>
}

/** `@opencode/plugin` `ToolHooks["execute.before"]` (dist/promise/tool.d.ts). */
export interface V2ToolExecuteBefore {
  tool: string
  readonly info?: unknown
  readonly codemode: boolean
  readonly sessionID: string
  readonly agent: string
  readonly messageID: string
  readonly id: string
  input: unknown
}

/** `@opencode/plugin` `ToolHooks["execute.after"]` (dist/promise/tool.d.ts). */
export type V2ToolExecuteAfter = {
  readonly tool: string
  readonly info?: unknown
  readonly codemode: boolean
  readonly sessionID: string
  readonly agent: string
  readonly messageID: string
  readonly id: string
  readonly input: unknown
} & (
  | { readonly status: "completed"; result: V2ToolResult }
  | { readonly status: "error"; error: V2ToolError }
)

/** `@opencode/plugin` `ShellCreateBefore` (dist/promise/shell.d.ts). */
export interface V2ShellCreateBefore {
  command: string
  cwd: string
  timeout: number
  shell: string
  env: Record<string, string | undefined>
}

// ---------------------------------------------------------------------------
// Plugin context / definition
// ---------------------------------------------------------------------------

/** `@opencode/plugin` `Registration` (dist/promise/registration.d.ts). */
export interface V2Registration {
  readonly dispose: () => Promise<void>
}

/** `@opencode/plugin` `Hooks<Spec>` (dist/promise/registration.d.ts). */
export type V2Hooks<Spec> = <Name extends keyof Spec>(
  name: Name,
  callback: (input: Spec[Name]) => Promise<void> | void,
) => Promise<V2Registration>

export interface V2SessionHooks {
  readonly prompt: V2SessionPrompt
  readonly context: V2SessionContext
  readonly "model.request": V2SessionModelRequest
}

export interface V2ToolHooks {
  readonly "execute.before": V2ToolExecuteBefore
  readonly "execute.after": V2ToolExecuteAfter
}

export interface V2ShellHooks {
  readonly "create.before": V2ShellCreateBefore
}

/**
 * `@opencode/plugin` `Context` (dist/promise/plugin.d.ts), reduced to the
 * domains the Petfish adapters read. The real context has more domains; these
 * are the ones with a stable hook surface.
 */
export interface V2Context {
  readonly location: { readonly directory: string; readonly [key: string]: unknown }
  readonly options: Record<string, unknown>
  readonly session: {
    readonly hook: V2Hooks<V2SessionHooks>
    readonly context: (input: { sessionID: string }) => Promise<ReadonlyArray<unknown>>
    readonly [key: string]: unknown
  }
  readonly tool: {
    readonly hook: V2Hooks<V2ToolHooks>
    readonly [key: string]: unknown
  }
  readonly shell: {
    readonly hook: V2Hooks<V2ShellHooks>
    readonly [key: string]: unknown
  }
}

/** `@opencode/plugin` `Cleanup` (dist/promise/plugin.d.ts). */
export type V2Cleanup = () => Promise<void> | void

/** `@opencode/plugin` `Plugin` (dist/promise/plugin.d.ts). */
export interface V2PluginDefinition {
  readonly id: string
  readonly setup: (context: V2Context) => Promise<V2Cleanup | void> | V2Cleanup | void
}

// ---------------------------------------------------------------------------
// System block injection (D57 element-scoped strip-then-push)
// ---------------------------------------------------------------------------

/**
 * True only for a complete plugin-owned wrapper element: starts with
 * `startMarker`, ends with `endMarker`, exactly one start marker, exactly one
 * end marker and that end marker is the trailing one. Anything else (prose,
 * code fences, nested wrappers, unterminated starts) is left untouched.
 *
 * Identical rule to `lib/plugin/lib/inject.ts` (`isWrapper`).
 */
function isWrapper(text: string, startMarker: string, endMarker: string): boolean {
  if (text.length < startMarker.length + endMarker.length) return false
  if (!text.startsWith(startMarker)) return false
  if (!text.endsWith(endMarker)) return false
  if (text.indexOf(startMarker, startMarker.length) !== -1) return false
  if (text.indexOf(endMarker) !== text.length - endMarker.length) return false
  return true
}

/**
 * Remove every complete wrapper-shaped element owned by `blockName` from
 * `system`, in place. Elements that merely contain marker text are never
 * modified. This mirrors `stripBlock` in `lib/plugin/lib/inject.ts` and is the
 * strip-only half of {@link injectSystemBlockV2}; an adapter needs it when a
 * turn decides to inject nothing but must first remove an obsolete block.
 */
export function stripSystemBlockV2(system: V2SystemPart[], blockName: string): void {
  const startMarker = `<!-- petfish-plugin:${blockName}:start -->`
  const endMarker = `<!-- petfish-plugin:${blockName}:end -->`

  for (let index = system.length - 1; index >= 0; index--) {
    const part = system[index]
    if (part && part.type === "text" && isWrapper(part.text, startMarker, endMarker)) {
      system.splice(index, 1)
    }
  }
}

/**
 * D57: strip any prior complete wrapper element for `blockName`, then push one
 * `{ type: "text", text }` element carrying `content` between the standard
 * Petfish markers. The `system` array is mutated in place (never rebound), so
 * calling this twice with the same content yields the same array (byte-equal).
 */
export function injectSystemBlockV2(
  system: V2SystemPart[],
  blockName: string,
  content: string,
): void {
  const startMarker = `<!-- petfish-plugin:${blockName}:start -->`
  const endMarker = `<!-- petfish-plugin:${blockName}:end -->`

  stripSystemBlockV2(system, blockName)
  system.push({ type: "text", text: `${startMarker}${content}${endMarker}` })
}

// ---------------------------------------------------------------------------
// Text extraction
// ---------------------------------------------------------------------------

/** Return the user's prompt text from a `prompt` hook event; "" when absent. */
export function extractPromptText(prompt: V2SessionPrompt["prompt"]): string {
  if (!prompt) return ""
  const text = (prompt as { text?: unknown }).text
  return typeof text === "string" ? text : ""
}

function sliceText(text: string, maxChars?: number): string {
  if (typeof maxChars === "number" && maxChars >= 0 && text.length > maxChars) {
    return text.slice(0, maxChars)
  }
  return text
}

function stringifySafely(value: unknown): string {
  if (typeof value === "string") return value
  try {
    const json = JSON.stringify(value)
    return json === undefined ? String(value) : json
  } catch {
    return String(value)
  }
}

function toolContentText(content: string | ReadonlyArray<V2ToolContent>): string {
  if (typeof content === "string") return content
  if (!Array.isArray(content)) return ""
  const pieces: string[] = []
  for (const part of content) {
    if (part && part.type === "text" && typeof part.text === "string") {
      pieces.push(part.text)
    }
  }
  return pieces.join("\n")
}

/**
 * Tool result text for an `execute.after` event.
 *
 *   - `status === "completed"`: `result.output` when it is a string (or the
 *     result content when `output` is empty), else `result.content` (string or
 *     an array of text/file parts), else a safe stringification of `output`.
 *   - `status === "error"`: `error.message`.
 *
 * `maxChars`, when given, truncates the result.
 */
export function extractToolResultText(ev: V2ToolExecuteAfter, maxChars?: number): string {
  let text = ""

  if (ev.status === "completed") {
    const result = ev.result
    if (result) {
      if (typeof result.output === "string" && result.output.length > 0) {
        text = result.output
      } else if (result.content != null) {
        text = toolContentText(result.content)
      } else if (result.output != null) {
        text = stringifySafely(result.output)
      }
    }
  } else if (ev.status === "error") {
    text = typeof ev.error?.message === "string" ? ev.error.message : ""
  }

  return sliceText(text, maxChars)
}

/** Concatenate the text parts of a message's `content`; other parts are skipped. */
export function extractMessageText(msg: V2Message): string {
  const content = msg?.content
  if (!Array.isArray(content)) return ""

  const pieces: string[] = []
  for (const part of content) {
    if (part && part.type === "text" && typeof (part as V2TextPart).text === "string") {
      pieces.push((part as V2TextPart).text)
    }
  }
  return pieces.join("\n")
}

// ---------------------------------------------------------------------------
// v2 → v1 message shape adaptation (strata.ts input)
// ---------------------------------------------------------------------------

/**
 * Adapt a v2 `SessionRequestMessage` (`{ role, content: Part[] }`) to the
 * `PluginMessageLike` shape `strata.ts` consumes (`{ info, parts }`).
 *
 * Only message/part structure is mapped; part payloads are carried through
 * unchanged so `provenance.ts` sees `tool-call` / `tool-result` types and their
 * `id` fields. Message metadata (id / messageID / groupID / closed / explicit
 * strata markers) is preserved on `info`.
 *
 * Malformed shapes throw a `TypeError`; callers wrap the transform in try/catch
 * and fail closed to an unmodified message stream.
 */
export function toPluginMessageLike(msg: V2Message): PluginMessageLike {
  if (!msg || typeof msg !== "object" || Array.isArray(msg)) {
    throw new TypeError("malformed message: expected an object")
  }
  const record = msg as unknown as Record<string, unknown>
  if (typeof record.role !== "string") {
    throw new TypeError("malformed message: role must be a string")
  }
  if (!Array.isArray(record.content)) {
    throw new TypeError("malformed message: content must be an array")
  }

  const metadata =
    record.metadata && typeof record.metadata === "object" && !Array.isArray(record.metadata)
      ? (record.metadata as Record<string, unknown>)
      : {}

  const parts: ProvenancePart[] = []
  for (const part of record.content as ReadonlyArray<unknown>) {
    if (!part || typeof part !== "object" || Array.isArray(part)) {
      throw new TypeError("malformed message: content part must be an object")
    }
    const partRecord = part as Record<string, unknown>
    if (typeof partRecord.type !== "string" || partRecord.type.length === 0) {
      throw new TypeError("malformed message: content part type must be a string")
    }
    parts.push({ ...partRecord, type: partRecord.type })
  }

  const pickString = (key: string): string | undefined => {
    const top = record[key]
    if (typeof top === "string") return top
    const meta = metadata[key]
    return typeof meta === "string" ? meta : undefined
  }

  const info: PluginMessageLike["info"] = { role: record.role }
  const id = pickString("id")
  if (id !== undefined) info.id = id
  const messageID = pickString("messageID")
  if (messageID !== undefined) info.messageID = messageID
  const groupID = pickString("groupID")
  if (groupID !== undefined) info.groupID = groupID

  if (record.closed !== undefined) info.closed = record.closed
  else if (metadata.closed !== undefined) info.closed = metadata.closed

  for (const key of ["stratum", "promotedTo", "promotion", "marker"] as const) {
    if (record[key] !== undefined) info[key] = record[key]
    else if (metadata[key] !== undefined) info[key] = metadata[key]
  }

  return { info, parts }
}

// ---------------------------------------------------------------------------
// Pair-safe message filtering
// ---------------------------------------------------------------------------

type ToolPartReference = { kind: "call" | "result"; id: string }

function toolPartReferences(msg: V2Message): ToolPartReference[] {
  const content = msg?.content
  if (!Array.isArray(content)) return []

  const references: ToolPartReference[] = []
  for (const part of content) {
    if (!part) continue
    if (part.type === "tool-call") {
      const id = (part as V2ToolCallPart).id
      if (typeof id === "string") references.push({ kind: "call", id })
    } else if (part.type === "tool-result") {
      const id = (part as V2ToolResultPart).id
      if (typeof id === "string") references.push({ kind: "result", id })
    }
  }
  return references
}

/**
 * Decide which messages survive. A message the predicate drops is restored if
 * it participates in a `tool-call.id` / `tool-result.id` pair whose other side
 * is kept: dropping it could orphan that pair. The closure is transitive, so a
 * restored message can in turn keep further partners.
 *
 * When both sides of a pair are droppable, both are dropped together.
 */
function computeKeepFlags<T extends V2Message>(
  messages: T[],
  shouldDrop: (msg: T, index: number) => boolean,
): boolean[] {
  const keep = messages.map((msg, index) => !shouldDrop(msg, index))

  const messagesByCallId = new Map<string, number[]>()
  const messagesByResultId = new Map<string, number[]>()
  messages.forEach((msg, index) => {
    for (const reference of toolPartReferences(msg)) {
      const indexMap = reference.kind === "call" ? messagesByCallId : messagesByResultId
      const existing = indexMap.get(reference.id)
      if (existing) existing.push(index)
      else indexMap.set(reference.id, [index])
    }
  })

  let changed = true
  while (changed) {
    changed = false
    for (let index = 0; index < messages.length; index++) {
      if (!keep[index]) continue
      for (const reference of toolPartReferences(messages[index])) {
        const partnerMap = reference.kind === "call" ? messagesByResultId : messagesByCallId
        const partners = partnerMap.get(reference.id)
        if (!partners) continue
        for (const partner of partners) {
          if (!keep[partner]) {
            keep[partner] = true
            changed = true
          }
        }
      }
    }
  }

  return keep
}

/**
 * Drop messages allowed by `shouldDrop`, except any drop that would orphan a
 * tool-call/tool-result pair across messages. Returns a new array; the input is
 * not modified.
 */
export function pairSafeFilter<T extends V2Message>(
  messages: T[],
  shouldDrop: (msg: T, index: number) => boolean,
): T[] {
  const keep = computeKeepFlags(messages, shouldDrop)
  return messages.filter((_msg, index) => keep[index])
}

/**
 * In-place form of {@link pairSafeFilter}. Splices `messages` itself; the
 * caller's array reference (`ev.messages`) is never rebound.
 */
export function applyPairSafeDropInPlace<T extends V2Message>(
  messages: T[],
  shouldDrop: (msg: T, index: number) => boolean,
): void {
  const keep = computeKeepFlags(messages, shouldDrop)
  for (let index = messages.length - 1; index >= 0; index--) {
    if (!keep[index]) messages.splice(index, 1)
  }
}
