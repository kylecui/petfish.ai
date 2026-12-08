/**
 * Project-mode configuration loaded with line-oriented regex parsing.
 * This intentionally mirrors companion-gateway instead of adding a YAML dependency.
 */

import { readFile, stat } from "node:fs/promises"
import { join } from "node:path"

export type ProjectDepth = "urgent" | "balanced" | "thorough"
export type OrchestratorGuard = "strict" | "warn" | "off"

export interface ThrashingProjectConfig {
  theta_f: number
  theta_d: number
  theta_r: number
  warmup_turns: number
  max_resets: number
}

export interface EpistemicProjectConfig {
  enabled: boolean
  enforce_reset: boolean
  mcp_url: string
  mcp_timeout_ms: number
}

export interface ProjectConfig {
  depth: ProjectDepth
  rigor: boolean
  orchestrator_guard: OrchestratorGuard
  max_orchestrator_reads: number
  orchestrator_agents: string[]
  thrashing: ThrashingProjectConfig
  epistemic: EpistemicProjectConfig
}

export const DEFAULT_PROJECT_CONFIG: Readonly<ProjectConfig> = {
  depth: "balanced",
  rigor: false,
  orchestrator_guard: "strict",
  max_orchestrator_reads: 4,
  orchestrator_agents: ["sisyphus", "atlas"],
  thrashing: {
    theta_f: 2,
    theta_d: 3,
    theta_r: 0.35,
    warmup_turns: 2,
    max_resets: 3,
  },
  epistemic: {
    enabled: false,
    enforce_reset: false,
    mcp_url: "http://127.0.0.1:8787/mcp/epistemic",
    mcp_timeout_ms: 1500,
  },
}

interface ConfigCacheEntry {
  mtimeMs: number
  config: ProjectConfig
}

const cache = new Map<string, ConfigCacheEntry>()

function defaults(): ProjectConfig {
  return {
    depth: DEFAULT_PROJECT_CONFIG.depth,
    rigor: DEFAULT_PROJECT_CONFIG.rigor,
    orchestrator_guard: DEFAULT_PROJECT_CONFIG.orchestrator_guard,
    max_orchestrator_reads: DEFAULT_PROJECT_CONFIG.max_orchestrator_reads,
    orchestrator_agents: [...DEFAULT_PROJECT_CONFIG.orchestrator_agents],
    thrashing: { ...DEFAULT_PROJECT_CONFIG.thrashing },
    epistemic: { ...DEFAULT_PROJECT_CONFIG.epistemic },
  }
}

function cleanScalar(raw: string): string {
  const withoutComment = raw.replace(/\s+#.*$/, "").trim()
  return withoutComment.replace(/^['"]|['"]$/g, "")
}

function numberValue(raw: string, fallback: number, minimum = 0): number {
  const value = Number(cleanScalar(raw))
  return Number.isFinite(value) && value >= minimum ? value : fallback
}

function integerValue(raw: string, fallback: number, minimum = 0): number {
  return Math.floor(numberValue(raw, fallback, minimum))
}

function agentList(raw: string, fallback: string[]): string[] {
  const cleaned = cleanScalar(raw).replace(/^\[|\]$/g, "")
  const agents = cleaned
    .split(",")
    .map((entry) => entry.trim().replace(/^['"]|['"]$/g, ""))
    .filter((entry) => entry.length > 0)
  return agents.length > 0 ? [...new Set(agents)] : fallback
}

function parseConfig(content: string): ProjectConfig {
  const config = defaults()
  let section = ""

  for (const line of content.split(/\r?\n/)) {
    const match = line.match(/^(\s*)([A-Za-z_][\w-]*):(?:\s*(.*))?$/)
    if (!match) continue
    const indentText = match[1] ?? ""
    const key = match[2] ?? ""
    const rawValue = match[3] ?? ""
    const indent = indentText.replace(/\t/g, "  ").length
    const value = cleanScalar(rawValue)

    if (indent === 0) {
      section = value ? "" : key
      if (value) {
        if (key === "depth") {
          config.depth = value === "urgent" || value === "thorough" ? value : "balanced"
        } else if (key === "rigor") {
          config.rigor = value === "true"
        } else if (key === "orchestrator_guard") {
          config.orchestrator_guard = value === "warn" || value === "off" ? value : "strict"
        } else if (key === "max_orchestrator_reads") {
          config.max_orchestrator_reads = integerValue(rawValue, config.max_orchestrator_reads)
        } else if (key === "orchestrator_agents") {
          config.orchestrator_agents = agentList(rawValue, config.orchestrator_agents)
        }
      }
      continue
    }

    if (section === "thrashing") {
      if (key === "theta_f") config.thrashing.theta_f = numberValue(rawValue, config.thrashing.theta_f)
      if (key === "theta_d") config.thrashing.theta_d = numberValue(rawValue, config.thrashing.theta_d)
      if (key === "theta_r") config.thrashing.theta_r = numberValue(rawValue, config.thrashing.theta_r)
      if (key === "warmup_turns") config.thrashing.warmup_turns = integerValue(rawValue, config.thrashing.warmup_turns)
      if (key === "max_resets") config.thrashing.max_resets = integerValue(rawValue, config.thrashing.max_resets)
    } else if (section === "epistemic") {
      if (key === "enabled") config.epistemic.enabled = value === "true"
      if (key === "enforce_reset") config.epistemic.enforce_reset = value === "true"
      if (key === "mcp_url" && value) config.epistemic.mcp_url = value
      if (key === "mcp_timeout_ms") {
        config.epistemic.mcp_timeout_ms = integerValue(rawValue, config.epistemic.mcp_timeout_ms, 1)
      }
    }
  }

  if (config.depth === "thorough") config.rigor = true
  return config
}

/** Load and cache by config-file mtime; missing or unreadable files use defaults. */
export async function loadProjectConfig(directory: string): Promise<ProjectConfig> {
  const path = join(directory, ".opencode", "project-mode.yaml")
  try {
    const fileStat = await stat(path)
    const cached = cache.get(path)
    if (cached && cached.mtimeMs === fileStat.mtimeMs) return cached.config

    const content = await readFile(path, "utf-8")
    const config = parseConfig(content)
    cache.set(path, { mtimeMs: fileStat.mtimeMs, config })
    return config
  } catch {
    return defaults()
  }
}

export function clearConfigCache(): void {
  cache.clear()
}
