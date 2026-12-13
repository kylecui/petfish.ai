/** Strata registry and closed-group reset planning. */

import {
  classifyMessage,
  isToolResultPart,
  KEEP_SET,
  type ProvenanceMeta,
  type ProvenancePart,
  type Stratum,
} from "./provenance"
import { getSession, MAX_STRATA_RECORDS } from "./store"

export interface ProvenanceRecord {
  id: string
  role: string
  part: ProvenancePart
  stratum: Stratum
  sessionID?: string
  messageID?: string
  groupID?: string
  messageIndex?: number
  partIndex?: number
  closed?: boolean
}

export interface PluginMessageLike {
  info: {
    role: string
    id?: string
    messageID?: string
    groupID?: string
    [key: string]: unknown
  }
  parts: ProvenancePart[]
}

export interface ResetPlanReady {
  plan: "reset"
  keep: ProvenanceRecord[]
  drop: ProvenanceRecord[]
  deferred: ProvenanceRecord[]
}

export interface ResetPlanNoop {
  plan: "noop"
  reason: string
  keep: ProvenanceRecord[]
  drop: []
  deferred: ProvenanceRecord[]
}

export type ResetPlan = ResetPlanReady | ResetPlanNoop

export interface ResetApplicationCheck {
  ok: boolean
  reason: string
}

interface RecordBundle {
  key: string
  records: ProvenanceRecord[]
}

interface RecordGroup {
  id: string
  records: ProvenanceRecord[]
}

/** Append to the per-session bounded ring (oldest records are evicted). */
export function register(sessionID: string, provenanceRecord: ProvenanceRecord): void {
  const state = getSession(sessionID)
  state.strata.push({ ...provenanceRecord, sessionID })
  if (state.strata.length > MAX_STRATA_RECORDS) {
    state.strata.splice(0, state.strata.length - MAX_STRATA_RECORDS)
  }
  state.counters.strataEvents += 1
}

export function snapshot(sessionID: string): ProvenanceRecord[] {
  return getSession(sessionID).strata.slice()
}

function partID(part: ProvenancePart, result: boolean): string | null {
  const keys = result
    ? ["tool_use_id", "toolUseID", "toolUseId", "callID", "callId", "id"]
    : ["tool_use_id", "toolUseID", "toolUseId", "callID", "callId", "id"]
  for (const key of keys) {
    const value = part[key]
    if (typeof value === "string" && value) return value
    if (typeof value === "number" && Number.isFinite(value)) return String(value)
  }
  return null
}

function isToolUse(record: ProvenanceRecord): boolean {
  const type = record.part.type.toLowerCase()
  return type === "tool" || type === "tool_use" || type === "tool-use" || type === "tooluse" ||
    type === "tool_call" || type === "tool-call"
}

function isToolResult(record: ProvenanceRecord): boolean {
  return isToolResultPart(record.role, record.part)
}

function bundleKey(record: ProvenanceRecord, ordinal: number): string {
  if (typeof record.messageIndex === "number" && Number.isFinite(record.messageIndex)) {
    return `index:${record.messageIndex}`
  }
  if (record.messageID) return `message:${record.messageID}`
  return `record:${ordinal}`
}

function bundleRecords(records: ProvenanceRecord[]): RecordBundle[] {
  const bundles: RecordBundle[] = []
  const byKey = new Map<string, RecordBundle>()
  records.forEach((record, ordinal) => {
    const key = bundleKey(record, ordinal)
    const existing = byKey.get(key)
    if (existing) {
      existing.records.push(record)
      return
    }
    const bundle = { key, records: [record] }
    byKey.set(key, bundle)
    bundles.push(bundle)
  })
  return bundles
}

function buildGroups(records: ProvenanceRecord[]): RecordGroup[] {
  const groups: RecordGroup[] = []
  const explicitGroups = new Map<string, RecordGroup>()
  const useGroups = new Map<string, RecordGroup>()
  let latestAssistant: RecordGroup | null = null

  const createGroup = (id: string): RecordGroup => {
    const group = { id, records: [] }
    groups.push(group)
    return group
  }

  for (const bundle of bundleRecords(records)) {
    const first = bundle.records[0]
    if (!first) continue
    const role = first.role.toLowerCase()
    const hasResult = bundle.records.some(isToolResult)
    const explicitID = first.groupID?.trim() ?? ""
    let group: RecordGroup | undefined

    if (explicitID) {
      group = explicitGroups.get(explicitID)
      if (!group) {
        group = createGroup(`explicit:${explicitID}`)
        explicitGroups.set(explicitID, group)
      }
    } else if (hasResult && role !== "assistant") {
      for (const record of bundle.records) {
        if (!isToolResult(record)) continue
        const id = partID(record.part, true)
        if (id && useGroups.has(id)) {
          group = useGroups.get(id)
          break
        }
      }
      group = group ?? latestAssistant ?? undefined
    }

    if (!group) group = createGroup(`${role || "unknown"}:${bundle.key}`)
    group.records.push(...bundle.records)
    if (role === "assistant") latestAssistant = group

    for (const record of bundle.records) {
      if (!isToolUse(record)) continue
      const id = partID(record.part, false)
      if (id) useGroups.set(id, group)
    }
  }
  return groups
}

function validateClosedGroups(records: ProvenanceRecord[]): string | null {
  const groups = buildGroups(records)
  for (const group of groups) {
    const uses = group.records.filter(isToolUse)
    const results = group.records.filter(isToolResult)
    if (uses.length === 0 && results.length === 0) continue

    if (uses.length !== results.length) {
      return `DEFER: ${group.id} has ${uses.length} tool_use parts but ${results.length} tool_result parts`
    }
    if (uses.length === 0) return `DEFER: ${group.id} contains an orphan tool_result`

    const useIDs = new Set<string>()
    const resultIDs = new Set<string>()
    let anonymousUses = 0
    let anonymousResults = 0
    for (const record of uses) {
      const id = partID(record.part, false)
      if (id) {
        if (useIDs.has(id)) return `DEFER: duplicate tool_use ${id} in ${group.id}`
        useIDs.add(id)
      } else {
        anonymousUses += 1
      }
    }
    for (const record of results) {
      const id = partID(record.part, true)
      if (id) resultIDs.add(id)
      else anonymousResults += 1
    }

    for (const id of useIDs) {
      if (!resultIDs.has(id) && anonymousResults === 0) {
        return `DEFER: tool_use ${id} has no tool_result in ${group.id}`
      }
    }
    for (const id of resultIDs) {
      if (!useIDs.has(id) && anonymousUses === 0) {
        return `DEFER: tool_result ${id} has no tool_use in ${group.id}`
      }
    }

    if (group.records.some((record) => record.closed === false) && results.length < uses.length) {
      return `DEFER: ${group.id} is still open`
    }
  }
  return null
}

function noop(records: ProvenanceRecord[], reason: string): ResetPlanNoop {
  return { plan: "noop", reason, keep: records.slice(), drop: [], deferred: records.slice() }
}

function isProtected(record: ProvenanceRecord): boolean {
  return KEEP_SET.has(record.stratum) || record.role.toLowerCase() === "system" || isToolResult(record)
}

/**
 * Compute a reset over atomic message groups. A mixed protected/drop-eligible
 * group is deferred in full; only wholly L3/L5 groups are drop candidates.
 */
export function computeReset(records: ProvenanceRecord[]): ResetPlan {
  try {
    const invalid = validateClosedGroups(records)
    if (invalid) return noop(records, invalid)

    const keep: ProvenanceRecord[] = []
    const drop: ProvenanceRecord[] = []
    const deferred: ProvenanceRecord[] = []

    for (const group of buildGroups(records)) {
      const hasProtected = group.records.some(isProtected)
      const allDropEligible = group.records.every((record) => record.stratum === "L3" || record.stratum === "L5")
      if (!hasProtected && allDropEligible) {
        drop.push(...group.records)
      } else {
        keep.push(...group.records)
        if (group.records.some((record) => record.stratum === "L3" || record.stratum === "L5")) {
          deferred.push(...group.records)
        }
      }
    }

    // Hard postconditions: system, all L2/tool observations, and KEEP_SET survive.
    const forbiddenDrop = drop.find((record) => isProtected(record))
    if (forbiddenDrop) return noop(records, `invariant blocked dropping protected record ${forbiddenDrop.id}`)

    return { plan: "reset", keep, drop, deferred }
  } catch (error) {
    return noop(records, `reset planning failed closed: ${String(error)}`)
  }
}

/** Re-check all invariants immediately before mutating the live messages array. */
export function validateResetApplication(records: ProvenanceRecord[], plan: ResetPlan): ResetApplicationCheck {
  if (plan.plan === "noop") return { ok: false, reason: plan.reason }
  try {
    const original = new Set(records)
    const dropping = new Set(plan.drop)
    for (const record of dropping) {
      if (!original.has(record)) return { ok: false, reason: "drop plan references an unknown record" }
      if (isProtected(record)) return { ok: false, reason: `protected record ${record.id} would be dropped` }
      if (record.stratum !== "L3" && record.stratum !== "L5") {
        return { ok: false, reason: `record ${record.id} is not drop-eligible` }
      }
    }
    const kept = records.filter((record) => !dropping.has(record))
    const invalid = validateClosedGroups(kept)
    if (invalid) return { ok: false, reason: invalid }
    return { ok: true, reason: "invariants satisfied" }
  } catch (error) {
    return { ok: false, reason: `application check failed closed: ${String(error)}` }
  }
}

function markerMeta(info: Record<string, unknown>, part: ProvenancePart, remote: boolean): ProvenanceMeta {
  return {
    stratum: remote ? "L5" : part.stratum ?? info.stratum,
    promotedTo: part.promotedTo ?? info.promotedTo,
    promotion: part.promotion ?? info.promotion,
    marker: part.marker ?? info.marker,
  }
}

/** Convert live OpenCode messages to stable per-part provenance records. */
export function recordsFromMessages(
  messages: readonly PluginMessageLike[],
  l5Marks: ReadonlySet<string> = new Set<string>(),
): ProvenanceRecord[] {
  const records: ProvenanceRecord[] = []
  messages.forEach((message, messageIndex) => {
    const info = message.info as Record<string, unknown>
    const role = typeof info.role === "string" ? info.role : "unknown"
    const messageID = typeof info.id === "string"
      ? info.id
      : typeof info.messageID === "string" ? info.messageID : `message-${messageIndex}`
    const groupID = typeof info.groupID === "string" ? info.groupID : undefined
    const rawParts = Array.isArray(message.parts) && message.parts.length > 0
      ? message.parts
      : [{ type: "text", text: "" }]

    rawParts.forEach((part, partIndex) => {
      const callID = partID(part, false)
      const remote = l5Marks.has(messageID) || l5Marks.has(`message-${messageIndex}`) ||
        (groupID ? l5Marks.has(groupID) : false) || (callID ? l5Marks.has(callID) : false) ||
        l5Marks.has(`${messageID}:${partIndex}`)
      records.push({
        id: `${messageID}:${partIndex}`,
        role,
        part,
        stratum: classifyMessage(role, part, markerMeta(info, part, remote)),
        messageID,
        groupID,
        messageIndex,
        partIndex,
        closed: info.closed !== false,
      })
    })
  })
  return records
}
