/** Role-scoped orchestrator authorization. Non-orchestrators are not restricted here. */

export const ORCHESTRATOR_AGENTS: readonly string[] = ["sisyphus", "atlas"]
export const META_PATH_PREFIXES: readonly string[] = [".sisyphus/", ".petfish/", ".opencode/"]
export const DEFAULT_MAX_ORCHESTRATOR_READS = 4

export interface PolicyBudget {
  readCount?: number
  readsUsed?: number
  maxOrchestratorReads?: number
  maxReads?: number
  orchestratorAgents?: readonly string[]
  /** Project root used to strip absolute path prefixes before whitelist checks. */
  projectRoot?: string
}

export interface PolicyResult {
  allowed: boolean
  reason: string
}

function normalizedToolName(name: string): string {
  return name.replace(/([a-z])([A-Z])/g, "$1_$2").toLowerCase()
}

export function isWriteTool(name: string): boolean {
  const tool = normalizedToolName(name)
  return /(^|[^a-z0-9])(write|edit|patch|multiedit|multi_edit|multireplace|multi_replace)($|[^a-z0-9])/.test(tool)
}

export function isReadTool(name: string): boolean {
  const tool = normalizedToolName(name)
  return /(^|[^a-z0-9])(read|grep|glob|ls)($|[^a-z0-9])/.test(tool)
}

/** Mutating shell patterns; call this only after establishing orchestrator scope. */
export function isMutatingBash(cmd: string): boolean {
  const patterns: RegExp[] = [
    // terminator is (?=\s|$) so read-only "git merge-base" is not treated as "git merge"
    // Known limitation: leading global options such as `git -c k=v commit` are not matched by this heuristic.
    /\bgit\s+(add|commit|push|reset|checkout|rebase|merge)(?=\s|$)/i,
    /\b(rm|mv|touch|chmod)\b/i,
    /\bsed\s+[^;&|]*-i(?:\s|$)/i,
    /\bperl\s+[^;&|]*-i(?:\s|$)/i,
    /\b(tee|dd)\b/i,
    // Exclude preceding ">" and "/" (self-closing tags, URLs) plus "-" and "=" so arrow
    // operators inside strings (`->`, `=>`) are not mistaken for redirects. Also exclude a
    // following "&", "=", or digit to skip fd duplication (`>&2`) and comparisons (`>=`).
    /(^|[^>/=-])>>?\s*(?![&=\d])\S/,
    /\b(npm|pnpm|yarn|bun)\s+(install|add|remove|rm|uninstall)\b/i,
  ]
  return patterns.some((pattern) => pattern.test(cmd))
}

export function isAllowedMetaPath(path: string, projectRoot?: string): boolean {
  const win32 = process.platform === "win32"
  let normalized = path.replace(/\\/g, "/").replace(/^(\.\/)+/, "")
  if (projectRoot) {
    const rootNorm = projectRoot.replace(/\\/g, "/").replace(/\/+$/, "")
    // Prefix matching is case-insensitive only on Windows' case-insensitive filesystem;
    // on Linux `/home/u/PROJ` is a different directory from `/home/u/proj` and must not match.
    const candidate = win32 ? normalized.toLowerCase() : normalized
    const rootPrefix = win32 ? rootNorm.toLowerCase() : rootNorm
    if (rootNorm && candidate.startsWith(rootPrefix + "/")) {
      normalized = normalized.slice(rootNorm.length + 1)
    }
  }
  return META_PATH_PREFIXES.some((prefix) => normalized.startsWith(prefix))
}

function addPathValue(value: unknown, paths: string[]): void {
  if (typeof value === "string") {
    paths.push(value)
    return
  }
  if (Array.isArray(value)) {
    for (const entry of value) addPathValue(entry, paths)
    return
  }
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>
    for (const key of ["path", "filePath", "file_path"]) {
      if (record[key] !== undefined) addPathValue(record[key], paths)
    }
  }
}

function writePaths(args: Record<string, unknown>): string[] {
  const paths: string[] = []
  for (const key of ["filePath", "file_path", "path", "target", "targetPath", "filename", "files"]) {
    if (args[key] !== undefined) addPathValue(args[key], paths)
  }

  const patch = args.patch
  if (typeof patch === "string") {
    for (const line of patch.split(/\r?\n/)) {
      const marker = line.match(/^\*\*\*\s+(?:Add|Update|Delete)\s+File:\s*(.+)$/)
      if (marker?.[1]) paths.push(marker[1].trim())
      const diffPath = line.match(/^(?:---|\+\+\+)\s+(?:a\/|b\/)?([^\s]+)$/)
      if (diffPath?.[1] && diffPath[1] !== "/dev/null") paths.push(diffPath[1].trim())
    }
  }
  return [...new Set(paths)]
}

function shellCommand(args: Record<string, unknown>): string {
  for (const key of ["command", "cmd"]) {
    const value = args[key]
    if (typeof value === "string") return value
  }
  return ""
}

export function checkPolicy(
  agent: string,
  tool: string,
  args: Record<string, unknown>,
  budget: PolicyBudget = {},
): PolicyResult {
  const orchestrators = budget.orchestratorAgents ?? ORCHESTRATOR_AGENTS
  const scoped = orchestrators.some((name) => name.toLowerCase() === agent.toLowerCase())
  if (!scoped) return { allowed: true, reason: "non-orchestrator role" }

  if (isWriteTool(tool)) {
    const paths = writePaths(args)
    if (paths.length === 0) {
      return { allowed: false, reason: `write target for ${tool} cannot be verified as metadata` }
    }
    const blocked = paths.filter((path) => !isAllowedMetaPath(path, budget.projectRoot))
    if (blocked.length > 0) {
      return { allowed: false, reason: `orchestrator write outside metadata whitelist: ${blocked.join(", ")}` }
    }
  }

  const toolName = normalizedToolName(tool)
  const isBash = toolName === "bash" || toolName === "shell" || toolName === "sh" || toolName === "pwsh" || toolName === "powershell"
  if (isBash && isMutatingBash(shellCommand(args))) {
    return { allowed: false, reason: "orchestrator mutating shell command is not allowed" }
  }

  if (isReadTool(tool)) {
    const used = budget.readCount ?? budget.readsUsed ?? 0
    const maximum = budget.maxOrchestratorReads ?? budget.maxReads ?? DEFAULT_MAX_ORCHESTRATOR_READS
    if (used >= maximum) {
      return { allowed: false, reason: `orchestrator read budget exhausted (${used}/${maximum})` }
    }
  }

  return { allowed: true, reason: "allowed" }
}
