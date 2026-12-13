/** Session-keyed in-memory state shared by governance and epistemic plugins. */

import type { ProvenanceRecord } from "./strata"
import type { ThrashState } from "./thrash"

export const MAX_SESSIONS = 100
export const MAX_STRATA_RECORDS = 200
export const SESSION_TTL_MS = 24 * 60 * 60 * 1000

export interface PendingEscalation {
  turn: number
  reasons: string[]
}

export interface SessionCounters {
  toolEvents: number
  strataEvents: number
  resetAttempts: number
}

export interface SessionState {
  sessionID: string
  agent: string
  readCount: number
  turnCount: number
  lastTurnKey: string
  thrash: ThrashState
  strata: ProvenanceRecord[]
  counters: SessionCounters
  pendingEscalation: PendingEscalation | null
  lastAccess: number
}

const sessions = new Map<string, SessionState>()

function initialThrashState(): ThrashState {
  return {
    f: 0,
    d: 0,
    r: 0,
    currentFiles: [],
    fileChurn: {},
    resets: 0,
    lastResetTurn: -1,
  }
}

/** Remove expired sessions, then evict least-recently-used sessions over cap. */
export function prune(maxSessions = MAX_SESSIONS, ttlMs = SESSION_TTL_MS): void {
  const now = Date.now()
  for (const [sessionID, state] of sessions) {
    if (now - state.lastAccess > ttlMs) sessions.delete(sessionID)
  }

  while (sessions.size > maxSessions) {
    let oldestID: string | null = null
    let oldestAccess = Number.POSITIVE_INFINITY
    for (const [sessionID, state] of sessions) {
      if (state.lastAccess < oldestAccess) {
        oldestAccess = state.lastAccess
        oldestID = sessionID
      }
    }
    if (oldestID === null) break
    sessions.delete(oldestID)
  }
}

export function getSession(sessionID: string): SessionState {
  prune()
  const existing = sessions.get(sessionID)
  if (existing) {
    existing.lastAccess = Date.now()
    return existing
  }

  const state: SessionState = {
    sessionID,
    agent: "",
    readCount: 0,
    turnCount: 0,
    lastTurnKey: "",
    thrash: initialThrashState(),
    strata: [],
    counters: { toolEvents: 0, strataEvents: 0, resetAttempts: 0 },
    pendingEscalation: null,
    lastAccess: Date.now(),
  }
  sessions.set(sessionID, state)
  prune()
  return state
}

/** Start one user turn; a non-empty turn key makes paired plugin calls idempotent. */
export function resetTurn(sessionID: string, turnKey = ""): SessionState {
  const state = getSession(sessionID)
  if (turnKey && state.lastTurnKey === turnKey) return state

  state.lastTurnKey = turnKey
  state.readCount = 0
  state.turnCount += 1
  state.thrash.currentFiles = []
  state.thrash.d = 0
  return state
}

export function deleteSession(sessionID: string): void {
  sessions.delete(sessionID)
}
