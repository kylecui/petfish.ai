# 整合版 OpenCode 治理插件 — 详细执行方案

> 整合三源：petfish orchestrator-guard 提案 + epistemic-harness 认识论分层 + OmO 共存
> 依据：4路并行研究（OpenCode v2 API / epistemic-harness 库存 / petfish插件架构 / OmO集成）+ Oracle 7项架构裁决
> 日期：2026-12-07 · 状态：待用户确认后实施

---

## 0. 核心裁决（Oracle 结论）

| # | 问题 | 裁决 |
|---|---|---|
| Q1 | 目标运行时 | **core+adapter 双目标**。纯TS核心（零`@opencode-ai/plugin`导入）+ V1适配器先行 + V2适配器在P3落地（非投机建设） |
| Q2 | Python/TS桥接 | **混合**。TS拥有确定性快路径（provenance分类、计数器），Python MCP (:8787) 只做慢路径（L5晋升、DAG审计、reset时单次L5解析，带超时降级） |
| Q3 | reasoningEffort | **永不写入该字段**（Round 2细化：OmO降级为可选组件）。当harness gateway在路径中时，effort权威=task_routing.yaml+gateway钳制（传输层）；OmO在线且gateway不在路径时维持OmO独占；插件启动时能力探测自适应。升维信号→gateway dispatch升级（对接[ESCALATE_REASONING]模式） |
| Q4 | 重叠边界 | **分层原则**：OmO=机制护栏（工具做什么），本插件=治理策略（谁允许做）。删除proposal中的bash写模式正则（OmO已覆盖） |
| Q5 | 模块分解 | **一个package、两个插件入口**（governance.ts + epistemic.ts），共享内部store单例。system注入单 owner 保前缀缓存；消息变更独立开关（enabled:false默认） |
| Q6 | MVP分相 | **P0-P3 四相，每相=一个消融臂**（G0-G3） |
| Q7 | 失效模式 | 3个静默失效 + 各配**外部**护栏（插件无法报告自己没加载） |

---

## 1. 关键研究事实（决策依据）

### OpenCode v2（发布版）
- 全新插件API：`@opencode/plugin`，`Plugin.define({id, setup(ctx)})`；**V1插件在V2完全不运行**
- v2 `ctx.session.hook("context")`：模型请求前可变 `messages: Message[]` + `system: SystemPart[]` → **认识论重置的原生原语**
- `ctx.session.update({sessionID, permissions:[{action,resource,effect}]})` → **动态权限吊销（算子升维原语）**
- `ctx.session.hook("compaction")` 自有压缩摘要；`ctx.permission.hook("evaluate")` + `ctx.permission.assert`
- 推理努力：无专用hook，走 model variant `provider/model#high` + `event.options`
- 本地安装 v1.18.3（V1生态未迁移）

### epistemic-harness（D:\MyWorkSpaces\epistemic-harness）
- **已实现**：`dag_engine.py` L1-L5最弱链DAG（防洗白/grounding违反/L5持久化）、epistemic MCP 9工具（submit_l5_claim边界执行）、orchestrator MCP ~20工具、reasoning ledger、exit gate+错误指纹循环账本、6 golden suites、84测试
- **未实现**（仅proposal）：f_t/d_t/r_t抖动状态机（θ_f=2/θ_d=3/θ_r=0.35）、认识论保鲜重置（keep L1∪L2∪L4 purge L3∪L5）、算子升维（local_patch→clean_unit_rewrite）
- 集成面：MCP-over-HTTP:8787 + 反向代理 + pi TS扩展——**不是**OpenCode插件API

### petfish插件层现状
- 4个v1插件共存：companion-gateway(27.7KB,10步)、system-prompt-rules、system-prompt-context-inject(92KB,双hook)、topic-context-filter(32KB)
- 3个插件已注入system sections → 再加独立注入器会破坏确定性排序与前缀缓存
- gateway重试状态**进程级全局**（非session键控）→ 结构性缺口
- 无orchestrator-guard；双注册通道（opencode.json tuple数组 + pack-manifest plugins channel）
- 历史事故：v2.4.8/2.4.9（消息过滤破坏system指令与tool结果）、v3.4.8（`output.system +=`污染共享数组P0）

### OmO（v5.1.101）
- ⚠️ `oh-my-openagent.json` **已不被运行时读取**（统一为`~/.omo/omo.jsonc`+`.omo/omo.jsonc`，legacy仅迁移导入）——项目当前配置文件已是静默无效
- OmO独占`chat.params`的`output.options.reasoningEffort`；未知模型家族直接**删除**该值
- OmO已内置：ultrathink→high（think-mode）、write-existing-file-guard、bash-file-read-guard、stop-continuation-guard、team-tool-gating、preemptive-compaction、oracle只读allowlist
- 无第三方扩展API（ExtensionAPI属OmO Native/senpi）

---

## 2. 目标架构

```
packs/core/petfish-companion-skill/.opencode/plugin/     # 注意：单数 "plugin"
  governance.ts     [V1入口, 默认启用]  charter+角色策略+读预算+模式路由
  epistemic.ts      [V1入口, 默认关闭]  tagging+thrashing+reset（高危独立开关）
  lib/                          # 纯TS，零 @opencode-ai/plugin 导入
    taxonomy.json   L1-L5单一事实源（hash对账Python侧）
    provenance.ts   classify(role, part) -> stratum
    strata.ts       keep L1∪L2∪L4；闭组重排（closed message groups）
    thrash.ts       f_t/d_t/r_t + 可配置阈值
    policy.ts       agent角色 -> 工具/路径授权；读预算
    charter.ts      字节稳定的静态文本
    routing.ts      depth×rigor -> agent路由提示（永不写effort）
    store.ts        session键控单例（TTL+LRU）  ← 修复gateway进程级全局缺口
  adapters/v1.ts    hook表 -> lib
  adapters/v2.ts    ctx.session.hook(context|compaction), permission.hook, session.update
```

### Hook 映射表

| V1 hook | 用途 | V2 等价 |
|---|---|---|
| chat.params | 仅观察agent身份（不写effort） | — |
| chat.message | 每轮重置计数器 | session.hook("context") |
| experimental.chat.system.transform | charter+路由文本注入 | context hook (system part) |
| tool.execute.before | 策略+预算 → deny\|allow | tool.hook("execute.before") |
| tool.execute.after | 打标L2 + f_t/d_t/r_t + JSONL | tool.hook("execute.after") |
| experimental.chat.messages.transform | reset（门控+闭组） | context hook (mutable msgs) |
| — | 算子升维 | permission.hook + session.update |

### 数据流

```
user=L4 → [L1 charter | L2 tool结果 | L4 user | L3 assistant(可清除)]
tool.before: policy(role,path,cmd)+预算 → deny|allow
tool.after:  打标=L2, 计数++, JSONL日志
失败≥θ:      路由提示文本（换agent/variant），永不写reasoningEffort
reset:       闭组重排 → 仅删L3∪L5 → 不变量检查 → 违规则no-op+metric
升维:        V2 session.update(permissions) | V1 policy.ts session allowlist
慢路径:      MCP :8787 仅 reset时L5解析 + 审计flush（超时→本地降级）
```

### 职责归属表（Q4）

| 能力 | 归属 |
|---|---|
| write-existing-file / bash-file-read 机制 | **OmO** |
| stop-continuation / team gating / 模型+运行时fallback / think-mode / compaction | **OmO** |
| orchestrator角色→变更授权（edit/write/patch/multiedit/bash变更） | **本插件**（角色策略，OmO无角色模型） |
| read/grep/glob 预算 + explore升级 | **本插件** |
| charter注入（system section唯一owner） | **本插件** |
| provenance打标 / strata注册表 / thrashing计数 / reset | **本插件** |
| 算子升维（权限吊销） | **本插件**（V2 only） |
| depth×rigor→agent路由 | **本插件** |
| retry-guard / failure-signal | **并入**thrashing f_t（不跑两套失败计数器） |
| skill-sense / anti-sycophancy / web-grounding / topic上下文 | 保留在 companion-gateway / fish-trail |
| reasoningEffort | **OmO**（永不写入） |

**AGENTS.md 瘦身**：删 Step 0（模式读取）、Step 1.5（失败信号）、读上限/委派边界的散文段落（已由charter承载）。保留 anti-sycophancy、skill-sense、topic风险判断（语义性，无法确定性执行）。

---

## 3. 分相执行计划（每相=一个消融臂）

### P0 — Provenance 打标（shadow模式）→ G0臂基础
- **范围**：lib/taxonomy.json + provenance.ts + strata.ts + store.ts；tool.execute.after 打标；JSONL分层日志（`.petfish/gateway/strata.jsonl`）；**零行为变更**
- **文件**：`lib/plugin/epistemic.ts`(新)、`lib/plugin/lib/*`(新)、pack-manifest plugins channel +2 tuple、release gate #7 自动覆盖（glob lib/plugin/*.ts）
- **退出标准**：重放真实会话fixture分类一致率≥99%；soak期零tool-pair不变量违例
- **工作量**：2-3天

### P1 — Governance（角色策略+charter+路由）→ G1臂
- **范围**：charter.ts + policy.ts（edit/write/multiedit/bash变更的角色授权、读预算4/轮）+ routing.ts（depth×rigor→路由提示文本）；governance.ts 入口
- **关键修正 vs 原proposal**：①不写reasoningEffort（删除chat.params的effort逻辑，改为routing提示文本）②删除bash写正则（OmO机制层已覆盖，只留角色层）③逃逸口令 `solo`/`guard:off` 会话级关闭
- **退出标准**：e2e拦截测试全绿；跨轮system前缀hash稳定（缓存友好验证）；`bun build`零告警
- **工作量**：2-3天

### P2 — Thrashing 计数器 + 升级（shadow→enforce）→ G2臂
- **范围**：thrash.ts（f_t/d_t/r_t）；gateway的retry-count并入f_t；触发时先shadow日志→再enforce（路由到explore/换agent/variant）；`[ESCALATE_REASONING]`对接epistemic-harness既有指纹账本
- **阈值校准**：θ_f=2/θ_d=3/θ_r=0.35 是猜测值——必须用P0/P1采集的真实失败轨迹离线重放校准后才enforce
- **退出标准**：计数器离线重放复现已知失败轨迹；误升级率低于阈值；无升级死循环
- **工作量**：3-5天

### P3 — 认识论重置 + 算子升维（V2适配器）→ G3臂
- **前置**：OpenCode V2可用（本地升级或CI装V2）；`trigger_fork.py` fork验证harness先绿
- **范围**：adapters/v2.ts（context hook消息过滤、compaction hook、permission.hook、session.update权限吊销）；reset执行（闭组算法）；论文G0-G3消融跑通
- **退出标准**：G0-G3固定seed可复现（charter hash锁定）；reset仅保留L1∪L2∪L4且永不孤立tool对；McNemar检验出数
- **工作量**：1-2周

### 依赖顺序
```
P0(tagging底座) → P1(governance) → P2(thrashing, 需P0/P1真实轨迹校准θ) → P3(reset, 需V2)
```
P1与P0可并行开发（不同入口文件），但P2必须在P0数据积累后。

---

## 4. petfish 触点清单（9触点纪律）

| 触点 | 动作 |
|---|---|
| install.py | companion pack manifest plugins channel +2 tuple（governance enabled:true, epistemic enabled:false） |
| pack-manifest.json | 声明2插件 + options |
| opencode.json（本仓库dogfood） | +2 tuple |
| release gate #7 | 自动覆盖（glob lib/plugin/*.ts）——需确认扫描含新文件 |
| release gate #8 parity | lib/.opencode/pack 三副本字节一致 |
| verify_install.py | 注册数期望从4→6（防v3.4.10同类verify bug） |
| AGENTS.md | Step 0/1.5/读上限散文删除（本仓库+pack副本同步，防rules漂移） |
| docs/companion-gateway.md | 新增guard/epistemic章节 |
| README版本历史 | 变更记录 |

---

## 5. 静默失效护栏（Q7）

| # | 失效模式 | 护栏 |
|---|---|---|
| 1 | 开发中途V2切换→V1插件静默不加载 | **外部检测**（V1插件无法自报未加载）：install.py写版本兼容戳，verify_install.py核对opencode版本；CI双API矩阵；pre-release gate |
| 2 | OmO配置统一化→oh-my-openagent.json已静默无效 | 插件**永不读OmO配置**做决策；per-agent reasoning写`.omo/omo.jsonc`并用`bunx oh-my-openagent doctor`验证；pre-release grep文档中`oh-my-openagent.json`引用即FAIL |
| 3 | 消息过滤孤立tool对/丢system指令（v2.4.8/2.4.9同类） | 闭组算法（assistant+tool_use+tool_result原子单元）；硬不变量（每个tool_use有result、role=system全保留、L2永不删）；enforce前shadow diff；不变量违例→abort到no-reset+metric；`output.system`仅push（v3.4.8教训） |
| 附 | 动态system注入破坏前缀缓存 | charter字节稳定；路由提示文本放**段尾**（前缀缓存仅失效尾部）；排序确定性测试 |

---

## 6. 升级触发条件（何时重审架构）

- OpenCode V2成为installer默认 → V2适配器转正，V1转compat
- P0 shadow模式分类一致率<97% → 冻结P2，先修taxonomy
- OmO发布公开扩展API → 重评Q3（可接管effort协商）
- epistemic-harness论文立项推进 → P3提前（论文实验需要G3臂）

---

## 7. Round 2 补充裁决（2026-12-07，基于task_routing/quota_policy/gateway实测）

### 7.1 OmO依赖性重定级：必须 → 可选

事实：`config/task_routing.yaml`明注"Borrowed structure from oh-my-openagent"——harness已在传输层实现同等能力且更权威（gateway将effort钳制到模型max_effort；OmO的chat.params写入到gateway面前只是建议值）。

| 能力 | OmO（插件层） | harness（传输层） | 冲突裁决 |
|---|---|---|---|
| 模型分配 | 静态agents配置 | tier chain + peak avoidance + pin | gateway赢（最后写入） |
| effort分配 | chat.params写值 | task_routing类别→effort + gateway钳制 | gateway赢 |
| 模型降级 | model-fallback + runtime_fallback | tier-chain failover（真实429触发） | **双fallback打架，gateway在线时禁OmO model-fallback** |
| 子agent派发 | agent拓扑人设 | orchestrator MCP profiles + X-Harness-Exclude-Model物理排除 | 需二选一，按部署形态定 |

**设计不变量：治理插件核心功能（charter/策略/打标/thrashing/reset）零OmO依赖。** 插件启动时能力探测（OmO hook存在性 + gateway /health探活），自适应声明职责：
- gateway在线 → 插件不碰effort/模型；禁OmO model-fallback
- 不装OmO → 插件自持agent身份注入，effort全由gateway分配
- OmO在线且gateway不在路径（当前真实状态）→ 维持OmO独占effort，插件只注入路由提示文本

### 7.2 gateway整合（baseURL重定向）

整合点：opencode.json providers baseURL → `http://127.0.0.1:8787/v1`（或`/anthropic`）。

- **wire层（gateway独有，V1/V2免疫）**：模型路由 / effort钳制 / 配额+hold / failover / response_guard+interim_guard wire级打标 / traces/轨迹日志（论文G0-G3数据源）/ 蓝绿升级（已有，不动）
- **插件→gateway身份桥**：V2用`ctx.session.hook("model.request")`的headers注入`X-Harness-Agent-Id`（干净）；V1无http hook，gateway从请求内容推断或per-provider静态headers（粗粒度）
- **职责切分**：插件thrash.ts=会话内f_t/d_t/r_t+reset决策（快路径）；gateway thrashing_guard=线级pivot检测（regex）；共享taxonomy+阈值，CI fixture对账
- **reset慢路径**：reset时POST /mcp/epistemic解析L5声明（8787同端口，超时→本地降级）

### 7.3 P2升维目标改写

原proposal的"写reasoningEffort low→high"废弃。P2升级路径：
```
插件thrash.ts计数达θ → 产生升级信号（系统文本/routing hint + 日志）
  → gateway按task_routing重新dispatch（换profile/effort/model pin）
  → 对接harness既有 [ESCALATE_REASONING: high] → root-cause 指纹账本
```
插件只产生信号与证据，执行交给gateway——比插件层写effort高一个权威级，且版本无关。

### 7.4 V1/V2共存保证（当前环境=V1）

| 层 | 机制 |
|---|---|
| 传输层免疫 | gateway在插件API之下，V1/V2无关——最重功能迁移期零风险 |
| 核心单源 | lib/纯TS零opencode导入，两适配器各~150行 |
| 安装时选择 | install.py探测`opencode --version`→注册对应tuple+runtime stamp |
| 心跳检测 | 插件加载注入静态标记`<pf-gov/>`+touch心跳文件（runtime版本）；`/petfish verify`查心跳新鲜度→静默失效可检测 |
| CI双矩阵 | 同一fixture套件跑两适配器 |
