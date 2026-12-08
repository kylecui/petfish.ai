/** Depth×rigor routing hints. These steer agent delegation, never model settings. */

export type RoutingDepth = "urgent" | "balanced" | "thorough"

export interface RoutingMode {
  depth: RoutingDepth
  rigor: boolean
}

export function buildRoutingHint(mode: RoutingMode): string {
  if (mode.depth === "urgent") {
    return [
      "<petfish-routing-hint>",
      "## Routing / urgent",
      "快速修复路径：跳过Prometheus/Momus计划流，直接定位最小改动并验证；必要时用task()并行取证，不为形式流程拖延止血。",
      "</petfish-routing-hint>",
    ].join("\n")
  }

  if (mode.depth === "thorough" || mode.rigor) {
    return [
      "<petfish-routing-hint>",
      "## Routing / thorough+rigor",
      "先计划后实施：复杂任务由Prometheus形成计划，经Metis/Momus审查后执行；先核实假设与影响面，再委派实现并保留验证证据。",
      "</petfish-routing-hint>",
    ].join("\n")
  }

  return [
    "<petfish-routing-hint>",
    "## Routing / balanced",
    "先并行explore取证，再收敛执行；优先复用已验证观察，保持改动最小，完成后运行针对性验证。",
    "</petfish-routing-hint>",
  ].join("\n")
}

export function buildEscalationHint(reasons: readonly string[]): string {
  const detail = reasons.length > 0 ? reasons.join("; ") : "thrashing thresholds exceeded"
  return [
    "<petfish-epistemic-escalation>",
    "## Epistemic escalation / agent routing",
    `检测到thrashing（${detail}）：暂停重复本地修补，委派task()做独立根因审查；保留L1/L2/L4证据，重新计划后再实施。此提示只改变agent路由。`,
    "</petfish-epistemic-escalation>",
  ].join("\n")
}
