/**
 * petfish-governance-v2 — OpenCode V2 治理插件骨架（P3 scaffold，无运行时行为）。
 *
 * 本文件是 V2 治理适配器的空骨架：只声明即将在 P3 使用的本地类型与
 * hook 桩，不导入 @opencode/plugin（本地未安装），不产生任何副作用。
 *
 * P3 映射（施工蓝图）：
 *   - session.hook("context")            = 宪章注入（system part）
 *                                        + 认知分层过滤（mutable messages）
 *                                        + 路由提示（routing hint）
 *   - tool.hook("execute.before"/"after")= 策略/预算
 *                                        （对齐 companion-gateway.ts 中 V1 语义：
 *                                          retry guard / 连续失败跟踪 / 工具结果观察）
 *   - permission.hook("evaluate") + session.update(...)
 *                                        = 操作员升级
 *                                          （revoke local_patch → 强制干净重写）
 *   - session.hook("compaction")         = reset 时生成自有摘要（own summary）
 *
 * 当前 setup 仅注册 warn-once 桩；启用前不应用任何行为。
 */

// ---------------------------------------------------------------------------
// 本地类型替身（@opencode V2 plugin SDK 未在本地 vendor）。
// ---------------------------------------------------------------------------

/**
 * TODO(P3): 下方 hook 回调里的 `any` 是事件载荷的占位类型；等 @opencode V2
 * 事件类型被 vendor 到本地后替换为具体类型。整个文件不使用任何类型检查
 * 抑制指令；每个 `any` 均以 biome-ignore + TODO 就地标注。
 */
interface SessionUpdateInput {
  sessionID: string
  permissions: Array<{
    action: string
    resource: string
    effect: "allow" | "ask" | "deny"
  }>
}

interface V2Context {
  session: {
    // biome-ignore lint/suspicious/noExplicitAny: P3 scaffold — event payload placeholder; TODO replace with @opencode V2 event type
    hook(name: "context" | "compaction", cb: (event: any) => void): void
    update(input: SessionUpdateInput): Promise<void>
  }
  tool: {
    // biome-ignore lint/suspicious/noExplicitAny: P3 scaffold — event payload placeholder; TODO replace with @opencode V2 event type
    hook(name: "execute.before" | "execute.after", cb: (event: any) => void): void
  }
  permission: {
    // biome-ignore lint/suspicious/noExplicitAny: P3 scaffold — event payload placeholder; TODO replace with @opencode V2 event type
    hook(name: "evaluate", cb: (event: any) => void): void
  }
}

type PluginDefine = {
  id: string
  setup: (ctx: V2Context) => void | Promise<void>
}

/** 本地替身：V2 `define()` 注册助手的恒等实现。 */
export function define(plugin: PluginDefine): PluginDefine {
  return plugin
}

// ---------------------------------------------------------------------------
// warn-once 标志（进程级，避免每次 LLM 调用刷屏）。
// ---------------------------------------------------------------------------
let contextWarned = false
let compactionWarned = false
let toolBeforeWarned = false
let toolAfterWarned = false
let permissionWarned = false

export const governancePlugin: PluginDefine = define({
  id: "petfish-governance-v2",
  setup(ctx: V2Context): void {
    ctx.session.hook("context", () => {
      if (contextWarned) return
      contextWarned = true
      console.warn(
        "[petfish-governance-v2] P3 scaffold — context hook (charter injection + strata filter) not implemented; no behavior applied",
      )
    })

    ctx.session.hook("compaction", () => {
      if (compactionWarned) return
      compactionWarned = true
      console.warn(
        "[petfish-governance-v2] P3 scaffold — compaction hook (own summary on reset) not implemented; no behavior applied",
      )
    })

    ctx.tool.hook("execute.before", () => {
      if (toolBeforeWarned) return
      toolBeforeWarned = true
      console.warn(
        "[petfish-governance-v2] P3 scaffold — tool execute.before hook (policy/budget precheck) not implemented; no behavior applied",
      )
    })

    ctx.tool.hook("execute.after", () => {
      if (toolAfterWarned) return
      toolAfterWarned = true
      console.warn(
        "[petfish-governance-v2] P3 scaffold — tool execute.after hook (policy/budget observation) not implemented; no behavior applied",
      )
    })

    ctx.permission.hook("evaluate", () => {
      if (permissionWarned) return
      permissionWarned = true
      console.warn(
        "[petfish-governance-v2] P3 scaffold — permission evaluate hook (operator escalation via session.update) not implemented; no behavior applied",
      )
    })
  },
})
