# OpenCode 2.x 采用评估（PEtFiSh runtime 视角）

- 日期：2026-12-08（修订版：经独立质量审查后重写，原稿的 10 条阻断问题逐条处理）
- 评估对象：OpenCode 2.x（实测 2.4.5，WSL2 Ubuntu 24.04 隔离沙箱）相对当前生产运行时 OpenCode 1.18.3（Windows）与 1.18.35（WSL）
- 证据分级：**[实测]** = 本机运行输出（证据索引见文末）；**[文档]** = 官方文档/发布页，2026-12-08 核对；**[代码]** = 本仓库源码阅读核对；**[推断]** = 由前三类推出，未直接验证
- 研究类型：Planning / 技术采用决策；复杂度：standard；链路：research-router → planning-technology-assessor + anti-sycophancy-calibration → 独立质量审查

## 结论（三条可分离的判断，置信度各不相同）

1. **不要现在整体切换到 V2。置信度：高。** 没有任何 V2 hook 被实际触发过，真实生产配置未在 V2 下验证，原生 Windows 下的 V2 未实测。
2. **现有证据不足以支持现在就启动"双运行时适配器工程"。置信度：中。** 更合理的下一步是一次限时的 V2 契约探针（见 G0），用探针结果决定是否立项，以及 guard 采用哪条实现路线。
3. **过渡期留在 V1，并让"升级到 V2 后 guard 失效"成为可见故障而不是静默消失。置信度：中。** 一个最小 V2 提示桩插件的加载路径已证实可行——本地文件插件一次加载成功 [实测]；但把提示送到用户面前的通道尚未验证。

## 评价框架

评分是作者的判断，用于说明压力点在哪里。它**不能**在选项之间做选择，也不能抵偿安全门禁——决策由后文的非补偿式门禁决定。

| 维度 | 权重 | 评分 | 判断依据 |
|---|---:|---:|---|
| 平台存续与支持前景 | 20% | 7 | 维护者宣布聚焦 V2，并把 V1 issue 按 not planned 关闭（2026-10-11）；但 v1.19.6 本身含修复，升级由用户选择——V1 的剩余支持期不确定 [文档] |
| 非插件资产兼容性 | 15% | 6 | 11 个 agent 文件被识别、只读 agent 的 deny 规则保留——这是**结构性识别**而非行为兼容：V1 `temperature` 被保留但不会发给模型，V2 不提供 LSP 工具，`external_directory` 默认放开 [实测][文档] |
| 插件迁移可行性与成本 | 25% | 5 | 四个已测 V1 入口在 V2 全部加载失败 [实测]；本地文件插件的默认导出对象一次加载成功，`setup` 被执行 [实测]；注册调用未 `await`，载荷、拦截语义、项目隔离均未验证 |
| 可观测性与失效模式 | 15% | 4 | 升级到 V2 后 guard 静默消失：仅服务端日志一条 WARN，`plugin list` 对本地文件插件恒显示 "No plugins found" [实测] |
| 成熟度与稳定性 | 15% | 5 | 发布约 12 周；已记录的插件等待逻辑回退；服务端不等待插件、启动结果可能不完整 [文档] |
| 平台覆盖 | 10% | 6 | 原生 Windows 二进制存在；当前 Chocolatey 安装没有已证实的原地升级路径（官方文档对 Windows 包管理器的说法前后不一致）[文档]；原生 Windows 下的 V2 未实测 |

加权 5.5 / 10（0.20×7 + 0.15×6 + 0.25×5 + 0.15×4 + 0.15×5 + 0.10×6）。把权重改成偏重可观测性与稳定性（10% / 10% / 25% / 20% / 20% / 15%）后为 5.25，结论不变——结论来自门禁，不来自分数。

## 实测事实清单（V2 2.4.5 沙箱）

| 观察 | 证据 | 它**不**说明什么 |
|---|---|---|
| 设 `TMPDIR` 后 `debug paths` 十项全部落在沙箱内（首次未设 `TMPDIR` 时 `tmp` 落在沙箱外，按闸门规则中止后重跑） | [实测] | — |
| 11 个 agent 被识别（6 内置 + 11，无重名；`explore` 覆盖内置同名 agent）；7 个只读 agent 各带 3 条 edit-deny 规则；零警告 | [实测] | 不说明模型请求行为相同：`temperature` 不会发送；依赖 LSP 工具的指令在 V2 无对应工具 [文档] |
| V1 `opencode.json`（仅含 4 个插件 tuple、MCP、skill 权限的测试夹具）被内存归一化：`plugin`→`plugins`、`permission`→数组、`mcp`→`mcp.servers`，不回写文件 | [实测] | 不说明真实生产配置（逐 agent 模型绑定、88 条 `external_directory` 授权）可用——那些键没有被测 |
| 四个已测 V1 入口（governance、epistemic、companion-gateway、system-prompt-rules）加载失败：`Plugin must export a default definition with an id and an effect or setup function`；写在 `plugin` 或 `plugins` 键下结果相同 | [实测] | context pack 的两个插件未单独测，推断同类失败 [推断] |
| `lib/plugin/v2/*` 骨架被发现但加载失败：`Missing key at ["default"]`——骨架没有默认导出 | [实测] | — |
| 最小插件 `export default { id, setup(ctx) }` 一次加载成功，`setup` 被执行，`ctx.location.directory` 是项目目录字符串 | [实测] | — |
| 对 `ctx.tool.hook("execute.before")`、`ctx.session.hook("context")`、`ctx.permission.hook("evaluate")` 的三次调用没有同步抛错 | [实测] | 调用未 `await`：说明的是"无同步异常"，不是注册完成，更不是 handler 会触发或能拦截 [文档：注册返回 Promise] |
| `setup` 的第二个参数是 `undefined` | [实测] | 这是文档规定的行为（`setup(ctx)` 单参数，options 读 `ctx.options`），不是接口不稳定 [文档]；`ctx.options` 的取值未采集 |
| `.opencode/plugin/` 与 `.opencode/plugins/` 都会被自动扫描，与配置无关；`plugins/` 递归扫描 | [实测] | 意味着把 V1 文件留在 `.opencode/plugin/` 里，V2 也会去加载并失败 |
| `plugin list` 对已成功加载的本地文件插件仍显示 "No plugins found" | [实测] | 服务端 API（`ctx.plugin.list`）是否可见，未测 |
| 沙箱内 MCP 服务启动失败：`skill-registry` 记录 `mcp connect failed … Connection closed`（日志第 1019 行），`usage-cost` 记录 `mcp transport error … MCP server process exited`（第 1020 行） | [实测] | 原因未诊断，`skill-vault` 的结果未记录；不能据此判断 V2 对这些 MCP 服务的支持——在 V2 下从未成功启动过 |
| `--standalone` 被 `debug paths` 拒绝、被 `debug agents` 接受 | [实测] | — |

## 成熟度矩阵

| 组件 | V1 现状 | V2 实测现状 | 差距 |
|---|---|---|---|
| 11 个 agent 文件 | 在用 | 结构性识别；`temperature` 无效；LSP 工具不存在 [实测][文档] | 需转为原生字段并处理 temperature（模型 variant）与 LSP 指令；V1 仍是生产运行时期间不能直接改共享文件 |
| `opencode.json` | 在用 | 测试夹具完成内存归一化 [实测] | 真实配置（模型绑定、有序权限、external_directory）未验证 |
| 3 个 MCP 服务 | 在用 | 两个服务在 V2 下启动失败且原因未诊断，第三个未记录；从未验证成功 [实测] | 需先诊断失败原因再重验 |
| `governance.ts` | 在用 | 加载失败 [实测] | 需按 V2 契约重写适配层 |
| `epistemic.ts`、`companion-gateway.ts`、`system-prompt-rules.ts` | 在用 | 加载失败 [实测] | 需重写适配层 |
| context pack 两个插件 | 在用 | 未测，推断同类失败 [推断] | 消息变换类风险最高 |
| `lib/plugin/v2/*` 骨架 | 未接线 | 加载失败 [实测] | 契约假设错误，需重写 |
| 工具链（`env_switch.py`） | 在用 | `debug agent` → `debug agents`；插件在常驻后台服务中加载 [文档][实测] | 心跳与代码新鲜度检查的设计前提改变 |

TRL：上游 V2 平台 9；V2 插件 SDK 面向第三方约 7–8（有文档，官方称内部 80+ 插件在用；外部证据有限）[文档][推断]；我们的 V2 适配层 2（只到 hello-world 加载）[实测]。

## 风险登记

1. **共享后台服务的项目隔离**（未测，最高优先级）：V2 以单个后台进程服务多个项目 [文档]；`ctx.location` 是插件实例加载的位置，不是每个会话或事件的位置 [文档]；我们现有插件有无项目键的模块级缓存与标志（`companion-gateway.ts`），governance 在加载时捕获 `directory`，共享状态是进程级的（`lib/plugin/lib/store.ts`）[代码]。跨项目串扰是合理推断，尚未实测 [推断]。
2. **冷启动时 guard 未就绪**：服务端不等待插件，启动结果可能不完整 [文档 changelog v2.4.0]；由此推断后台服务刚启动时的首个工具调用可能发生在 guard 注册之前 [推断]。
3. **跨版本自动扫描**：V1 与 V2 使用同一命令和配置位置，默认不并存 [文档]；V2 同时扫描两个插件目录 [实测]。靠配置选择入口不能阻止跨版本加载。合并式双入口对象需要 V1 ≥ 1.18.29——Windows 上的 1.18.3 不满足，WSL 的 1.18.35 满足 [文档]。
4. **权限默认值变化**：V2 默认放开 `external_directory`，除非显式 ask 规则恢复 V1 行为 [文档]。
5. **agent 工作流缺口**：无 LSP 工具；`temperature` 无效 [文档]；MCP 服务未在 V2 下验证可用 [实测]。
6. **可观测性**：本地文件插件不可见于 `plugin list`；V1 插件失效只有一条日志 WARN [实测]。
7. **过渡期的用户**：V1 插件在 V2 下加载失败且 CLI 不显示 [实测]；由此推断升级的用户会无提示地失去 guard [推断]。

## V1 基线的已知风险（与 V2 无关，但影响"留在 V1"这个选项）

- 工作区里存在非本安装所有的 `.opencode/plugin/lib/policy.ts` 时，安装器跳过它，governance 静默不初始化 [实测 anyws]。
- 卸载后 `system-prompt-rules.ts` 及其注册项残留 [实测 w1 STEP 7、STEP 15]；legacy 入口无条件覆盖、MCP 目录每次安装重建且都不在注册表内（`install_plugin_files`、`deploy_mcp_servers`）[代码]。
- "V1 支撑全部生产工作流"只对本会话观察到的工作流成立。

## 成本

不给总数。原稿的 17–30 人日漏算了模型 variant 与 LSP 迁移、真实生产配置验证、external_directory 平价、MCP 验证、并存拓扑、双项目隔离、冷启动与热重载、会话回滚、原生 Windows 验证。先做限时的 G0 契约探针，再按探针结果重估。`env_switch.py` 已有运行时探测与适配器选择的部分实现，但其 V2 目标仍是旧式文件 tuple，不是原生 V2 注册 [代码]。

## 选项

| 选项 | 内容 | 代价 | 风险 |
|---|---|---|---|
| A 留在 V1 | 固定版本并做健康检查，明确告知"暂不升级到 V2" | 低，但不是零 | V1 支持期不确定 |
| B 隔离验证后单机切换 | 每台机器上 V2 与 V1 分开（二进制、配置根、数据库与服务），通过 G0–G2 后逐机切换 | 中 | 需要证明插件树互不跨版本加载 |
| C 真双运行时 | 同一工作区同时服务 V1 与 V2 用户 | 高 | 仅在并存设计通过 G3 时才更安全，否则比单运行时更危险 |
| D 失效可见桩 | 一个最小 V2 插件，在 V2 下报告 guard 未生效 | 很低 | 不提供任何防护；加载已证实，用户可见的告知通道未验证 |

## 支持尽快投入 V2 的最强理由

维护者已宣布聚焦 V2 并关闭 V1 issue；一旦用户升级，我们的 guard 不是报错停用而是静默消失；最小本地文件插件的加载路径已被实测打通。

## 反对现在启动适配器工程的最强理由

没有一个 V2 hook 被实际触发过；真实生产配置没在 V2 下跑过；guard 不是孤立的容易切片——它捆绑了角色身份、轮次与重置记账、上下文注入、工具拦截、共享状态、心跳与安装器行为。在 `execute.before` 与 `permission.evaluate` 两条实现路线之间、在共享服务的项目隔离被证明之前动手，可能白做安全关键的工作。更便宜的合理路径是：固定并健康检查 V1、明确升级暂缓、先跑限时的契约探针。

## 置信度（按判断拆分）

- "不要整体切换"：高。
- "先探针、后立项"：中——取决于带 `await` 的注册、拦截与双项目隔离测试的结果。
- "留在 V1 过渡并让失效可见"：中。
- 改变结论的条件：探针全部通过 → 适配器工程可立项，guard 作为第一个生产适配器；探针显示共享服务存在跨项目串扰且无法在插件层隔离 → V2 适配范围需重新界定；原生 Windows 阻塞 → 切换时点推迟。

## 未验证项

1. 运行期拦截：handler 是否触发、能否阻止、有无副作用。
2. hook 载荷形状与 `context` 事件的修改语义。
3. `ctx.options` 的取值与作用域；`ctx.plugin.list` 对本地文件插件的可见性。
4. 三个 MCP 服务在 V2 下能否启动并完成调用（沙箱内两个服务启动失败且原因未诊断，第三个未记录；从未成功启动过）。
5. 真实生产配置在 V2 下的行为：逐 agent 模型绑定、有序权限、`external_directory`。
6. 原生 Windows 下的 V2。
7. 任意手动并存下 V1 与 V2 的数据库互操作。
8. TreeSitter 退出警告在 V2 是否仍存在。
9. 把"guard 未生效"送到用户面前的告知通道。

## 决策门（非补偿式：任一不过即停）

| 决策门 | 通过条件（全部满足） | 不通过时 |
|---|---|---|
| G0 契约探针（限时） | 隔离沙箱内：① 每个 hook 注册均 `await` 并记录返回的 registration 与 dispose；② 读到 `ctx.options`；③ 两个并发项目、不同配置下，缓存、状态、心跳路径、重试计数、策略判定互不串扰；④ 事件中的 agent 与项目身份可直接取得；⑤ 探针 hook 在服务冷启动后、首个工具调用之前已就绪并被调用（真实 guard 的冷启动平价留在 G2） | 先解决该语义，不进入实现 |
| G1 拦截验证 | 一次可归因于 guard 的工具调用被拒且无文件与进程副作用；放行对照确实执行；agent 身份正确 | 改用 `permission.hook("evaluate")` 路线重验 |
| G2 guard 平价 | `policy.test.ts` 的 14 条纯策略单测，加运行期矩阵（strict / warn / off、orchestrator 与非 orchestrator、读取预算重置、放行与拒绝、上下文注入、冷启动、热重载、加载失败），Linux 与原生 Windows 各一遍 | V1 继续作为唯一生产运行时 |
| G3 切换与并存 | 分开的二进制、配置根、数据库与服务；V1 与 V2 插件树互不被对方加载；升级、降级、回滚、部分升级各有用例 | 不发布 V2 入口 |
| G4 整体切换 | 每个在范围插件行为平价；真实生产配置（逐 agent 模型、有序权限、`external_directory`）与三个 MCP 服务在 V2 下验证通过；会话与数据保留且回滚已验证；双项目隔离通过；原生 Windows 通过；SDK 契约稳定——连续 90 天且跨越至少 2 个小版本，针对固定版本编写的插件契约测试无需修改 | 维持 V1 或单机切换 |

短期可落地项（不需要立项）：选项 D 的失效可见桩——先验证告知通道，再决定是否投入；以及限时的 G0 探针。中期：guard、companion-gateway、epistemic 的 V2 适配（按 G1、G2）；把 guard 实现为一等权限策略（`permission.hook("evaluate")`）而非异常拦截；用 `session.hook("compaction")` 在压缩时生成自有摘要。`ctx.storage` 仅在确认其作用域（按插件 ID，是否再按项目）之后才可替代文件态 [文档：存储按插件 ID 限定]。

## 引用

- 2.0 发布说明：https://anoma.ly/notes/opencode-2-0
- V1→V2 迁移指南（temperature 不发送、external_directory 默认、无 LSP、不默认并存、agent 字段）：https://opencode.ai/docs/migrate-v1
- 插件迁移（hook 映射、`ctx.options`、`ctx.location` 语义、双入口需 V1 ≥ 1.18.29）：https://opencode.ai/docs/build/plugins/migrate-v1
- 服务端插件 API：https://opencode.ai/docs/build/plugins/server
- 插件发现与配置：https://opencode.ai/docs/plugins
- Agent 定义：https://opencode.ai/docs/agents
- 配置：https://opencode.ai/docs/config
- CLI：https://opencode.ai/docs/cli/commands
- 故障排查与路径：https://opencode.ai/docs/troubleshooting
- 发布页与变更日志（含 v2.4.0 插件异步加载、v2.0.28 WinGet、v1.19.6 升级引导）：https://github.com/anomalyco/opencode/releases ，https://opencode.ai/changelog
- V1 issue 关闭说明：https://github.com/anomalyco/opencode/issues/36454

## 证据索引（仓库内，`.petfish/` 已被 gitignore；行号指证据日志本身）

- `.petfish/wsl-w2-opencode-v2.log`（共 2073 行）：第 9 行首次隔离闸门失败（`tmp` 在沙箱外）及对真实 HOME 日志的副作用，第 252 行设 `TMPDIR` 后重跑通过，第 352 行最终 `debug paths`；第 255 行 STEP 5——四个 V1 入口的加载失败与错误文本；第 257 行 STEP 7——骨架 `Missing key at ["default"]`；第 1019–1020 行沙箱内两个 MCP 服务的启动失败（`skill-registry`、`usage-cost`）；第 1483 行 STEP 11——PoC 加载成功（原始日志行 1562），第 1485 行 STEP 12——`setup` 收到的内容；第 1491 行起 STEP 13——options 传递的诊断
- `.petfish/wsl-w1-v1-stack.log`：V1 运行时在 Linux 的全部验证（STEP 7、15 为卸载残留）
- `.petfish/anyws-runtime-proof.log`：Windows 任意工作区验证，含外来 `lib/policy.ts` 导致 guard 静默失效的记录
