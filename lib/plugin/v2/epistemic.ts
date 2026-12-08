/**
 * petfish-epistemic-v2 — OpenCode V2 认知层插件骨架（P3 scaffold，无运行时行为）。
 *
 * 本文件是 V2 认知/溯源适配器的空骨架：只声明即将在 P3 使用的本地类型与
 * hook 桩，不导入 @opencode/plugin（本地未安装），不产生任何副作用。
 *
 * P3 映射（施工蓝图）：
 *   - session.hook("context")        = L1–L5 溯源过滤后的重置执行
 *                                     （保留 L1∪L2∪L4，closed-group 不变式）
 *   - model.request hook             = 注入请求头 X-Harness-Agent-Id
 *                                     （gateway 身份桥接）
 *                                     — 注：model.request 在 P3 通过扩展
 *                                       V2Context 引入（见下方 TODO），
 *                                       当前骨架未在接口中声明。
 *   - tool.hook("execute.after")     = 溯源标记（provenance tagging）
 *                                     + thrash 计数器
 *   - permission.hook("evaluate") + session.update(...) = 权限升级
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
 *
 * TODO(P3): 身份桥接需要 `model.request` hook，届时在 V2Context 增加
 * `model: { hook(name: "request", cb: (event: any) => void): void }`。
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

export const epistemicPlugin: PluginDefine = define({
  id: "petfish-epistemic-v2",
  setup(ctx: V2Context): void {
    ctx.session.hook("context", () => {
      if (contextWarned) return
      contextWarned = true
      console.warn(
        "[petfish-epistemic-v2] P3 scaffold — context hook (L1-L5 provenance-filtered reset, keep L1∪L2∪L4) not implemented; no behavior applied",
      )
    })

    ctx.session.hook("compaction", () => {
      if (compactionWarned) return
      compactionWarned = true
      console.warn(
        "[petfish-epistemic-v2] P3 scaffold — compaction hook (provenance-preserving summary) not implemented; no behavior applied",
      )
    })

    ctx.tool.hook("execute.before", () => {
      if (toolBeforeWarned) return
      toolBeforeWarned = true
      console.warn(
        "[petfish-epistemic-v2] P3 scaffold — tool execute.before hook (provenance precheck) not implemented; no behavior applied",
      )
    })

    ctx.tool.hook("execute.after", () => {
      if (toolAfterWarned) return
      toolAfterWarned = true
      console.warn(
        "[petfish-epistemic-v2] P3 scaffold — tool execute.after hook (provenance tagging + thrash counters) not implemented; no behavior applied",
      )
    })

    ctx.permission.hook("evaluate", () => {
      if (permissionWarned) return
      permissionWarned = true
      console.warn(
        "[petfish-epistemic-v2] P3 scaffold — permission evaluate hook (escalation via session.update) not implemented; no behavior applied",
      )
    })
  },
})
