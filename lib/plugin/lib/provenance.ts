/**
 * Deterministic L1-L5 provenance classification.
 *
 * No model calls and no content heuristics: only roles, tool-part shape, and
 * explicit L5 markers participate in classification.
 */

export const TIER_ORDER = ["L1", "L2", "L3", "L4", "L5"] as const

export type Stratum = (typeof TIER_ORDER)[number]

export const KEEP_SET: ReadonlySet<Stratum> = new Set<Stratum>(["L1", "L2", "L4"])

export interface ProvenancePart {
  type: string
  state?: unknown
  output?: unknown
  result?: unknown
  [key: string]: unknown
}

export interface ProvenanceMeta {
  toolResult?: boolean
  stratum?: unknown
  promotedTo?: unknown
  promotion?: unknown
  marker?: unknown
}

function nativeToolState(part: ProvenancePart): { completed: boolean; pending: boolean } {
  if (part.type.toLowerCase() !== "tool") return { completed: false, pending: false }
  if (part.output !== undefined || part.result !== undefined) {
    return { completed: true, pending: false }
  }
  if (!part.state || typeof part.state !== "object") {
    return { completed: false, pending: true }
  }
  const state = part.state as Record<string, unknown>
  const status = typeof state.status === "string" ? state.status.toLowerCase() : ""
  if (status === "completed" || status === "error" || status === "failed") {
    return { completed: true, pending: false }
  }
  return { completed: false, pending: true }
}

export function isToolResultPart(role: string, part: ProvenancePart, meta: ProvenanceMeta = {}): boolean {
  const normalizedRole = role.toLowerCase()
  const type = part.type.toLowerCase()
  if (meta.toolResult === true) return true
  if (normalizedRole === "tool" || normalizedRole === "tool_result" || normalizedRole === "tool-result") return true
  if (type === "tool_result" || type === "tool-result" || type === "toolresult") return true
  return nativeToolState(part).completed
}

function hasExplicitL5Marker(meta: ProvenanceMeta): boolean {
  return meta.stratum === "L5" ||
    meta.promotedTo === "L5" ||
    meta.promotion === "L5" ||
    meta.marker === "L5"
}

/** Classify one message part without inspecting its textual content. */
export function classifyMessage(
  role: string,
  part: ProvenancePart,
  meta: ProvenanceMeta = {},
): Stratum {
  // Tool observations and hard system contracts outrank promotion markers.
  if (isToolResultPart(role, part, meta)) return "L2"

  const normalizedRole = role.toLowerCase()
  if (normalizedRole === "system") return "L1"
  if (normalizedRole === "user") return "L4"
  if (hasExplicitL5Marker(meta)) return "L5"

  // Assistant text, tool requests, and unknown unverified roles remain L3.
  return "L3"
}
