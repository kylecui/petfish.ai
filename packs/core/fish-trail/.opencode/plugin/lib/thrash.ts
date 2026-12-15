/** Thrashing counters and escalation thresholds. Pure logic; no OpenCode imports. */

import { getSession } from "./store"

export interface FileChurn {
  modifiedLines: number
  fileLines: number
}

export interface ThrashState {
  f: number
  d: number
  r: number
  currentFiles: string[]
  fileChurn: Record<string, FileChurn>
  resets: number
  lastResetTurn: number
}

export interface ThrashThresholds {
  theta_f: number
  theta_d: number
  theta_r: number
  warmupTurns: number
  maxResets: number
}

export interface ThrashEvent {
  tool: string
  ok: boolean
  files?: readonly string[]
  oldLen?: number
  newLen?: number
  command?: string
}

export interface ThrashEvaluation {
  escalate: boolean
  reasons: string[]
}

export interface ThrashCounters {
  f: number
  d: number
  r: number
}

export const DEFAULT_THRASH_THRESHOLDS: Readonly<ThrashThresholds> = {
  theta_f: 2,
  theta_d: 3,
  theta_r: 0.35,
  warmupTurns: 2,
  maxResets: 3,
}

const thresholdBySession = new Map<string, ThrashThresholds>()

export function configureThresholds(sessionID: string, config: Partial<ThrashThresholds>): void {
  const current = thresholdBySession.get(sessionID) ?? DEFAULT_THRASH_THRESHOLDS
  thresholdBySession.set(sessionID, {
    theta_f: validNumber(config.theta_f, current.theta_f),
    theta_d: validNumber(config.theta_d, current.theta_d),
    theta_r: validNumber(config.theta_r, current.theta_r),
    warmupTurns: Math.max(0, Math.floor(validNumber(config.warmupTurns, current.warmupTurns))),
    maxResets: Math.max(0, Math.floor(validNumber(config.maxResets, current.maxResets))),
  })
}

function validNumber(value: number | undefined, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : fallback
}

function isEditTool(tool: string): boolean {
  const name = tool.toLowerCase()
  return /(^|[^a-z0-9])(write|edit|patch|multiedit|multi_edit|multireplace|multi_replace)($|[^a-z0-9])/.test(name)
}

function isTestTool(event: ThrashEvent): boolean {
  const name = event.tool.toLowerCase()
  if (name.includes("test") || name.includes("pytest") || name.includes("vitest")) return true
  const shell = name === "bash" || name === "shell" || name === "sh" || name === "pwsh" || name === "powershell"
  if (!shell) return false
  if (!event.command) return true
  return /(^|\s)(npm|pnpm|yarn|bun)\s+(test|run\s+test)(\s|$)|\b(pytest|vitest|jest|go\s+test|cargo\s+test|dotnet\s+test)\b/i.test(event.command)
}

function safeLength(value: number | undefined): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : 0
}

function updateChurn(state: ThrashState, event: ThrashEvent): void {
  if (!event.ok || !isEditTool(event.tool)) return
  const oldLen = safeLength(event.oldLen)
  const newLen = safeLength(event.newLen)
  if (oldLen === 0 && newLen === 0) return

  const files = event.files ?? []
  for (const file of files) {
    const previous = state.fileChurn[file] ?? { modifiedLines: 0, fileLines: 0 }
    // Edit arguments provide changed spans, not full files. Use the larger span
    // as modified lines and the largest observed span as the file-line proxy.
    previous.modifiedLines += Math.max(oldLen, newLen)
    previous.fileLines = Math.max(previous.fileLines, oldLen, newLen, 1)
    state.fileChurn[file] = previous
  }

  let modified = 0
  let lines = 0
  for (const churn of Object.values(state.fileChurn)) {
    modified += churn.modifiedLines
    lines += churn.fileLines
  }
  state.r = lines > 0 ? modified / lines : 0
}

export function update(sessionID: string, event: ThrashEvent): ThrashCounters {
  const state = getSession(sessionID)
  const counters = state.thrash
  const edit = isEditTool(event.tool)
  const test = isTestTool(event)
  const files = event.files ?? []

  if (edit || (!event.ok && test)) {
    const distinct = new Set(counters.currentFiles)
    for (const file of files) distinct.add(file)
    counters.currentFiles = [...distinct]
    counters.d = counters.currentFiles.length
  }

  updateChurn(counters, event)

  if (!event.ok && (edit || test)) {
    counters.f += 1
  } else if (event.ok && (edit || test)) {
    counters.f = 0
    if (test) {
      counters.currentFiles = []
      counters.d = 0
    }
  }

  state.counters.toolEvents += 1
  return { f: counters.f, d: counters.d, r: counters.r }
}

export function evaluate(sessionID: string, turn: number): ThrashEvaluation {
  const counters = getSession(sessionID).thrash
  const thresholds = thresholdBySession.get(sessionID) ?? DEFAULT_THRASH_THRESHOLDS
  if (turn < thresholds.warmupTurns) return { escalate: false, reasons: [] }
  if (counters.resets >= thresholds.maxResets) return { escalate: false, reasons: [] }
  if (turn <= counters.lastResetTurn) return { escalate: false, reasons: [] }

  const reasons: string[] = []
  if (counters.f >= thresholds.theta_f && counters.f > 0) {
    reasons.push(`f_t=${counters.f}>=${thresholds.theta_f}`)
  }
  if (counters.d >= thresholds.theta_d && counters.d > 0) {
    reasons.push(`d_t=${counters.d}>=${thresholds.theta_d}`)
  }
  if (counters.r >= thresholds.theta_r && counters.r > 0) {
    reasons.push(`r_t=${counters.r.toFixed(3)}>=${thresholds.theta_r}`)
  }
  return { escalate: reasons.length > 0, reasons }
}

/** Record an applied reset and start a fresh fix-attempt window. */
export function markReset(sessionID: string, turn: number): void {
  const counters = getSession(sessionID).thrash
  counters.resets += 1
  counters.lastResetTurn = turn
  counters.f = 0
  counters.d = 0
  counters.r = 0
  counters.currentFiles = []
  counters.fileChurn = {}
}
