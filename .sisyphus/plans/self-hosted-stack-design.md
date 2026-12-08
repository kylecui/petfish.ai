# 自持栈整体设计（OmO替代 + Prompt进化 + Kanban）— 一次性交付

> 日期：2026-12-07 · 前置文档：integrated-governance-plugin-plan.md（§1-7仍有效）
> 交付形态：全量并行开发 → 单命令切换（`env_switch.py --stack native`）→ 不回补丁式渐进
> 法律基线：OmO=SUL-1.0禁止文本移植；MIT源（oh-my-pi/OMX/OMC/Joonghyun OmA/oh-my-agent）可自由借鉴实现

---

## 1. 四层架构（切换后的自持栈）

```
┌─ Agent层（原生） .opencode/agent/*.md ──── 11+人设，自有版权，V1/V2通用
├─ 插件层（我们）  lib/plugin/{governance,epistemic,v2/} + 进化循环scripts
├─ 传输层（harness） gateway:8787 路由/钳制/failover/quota ── V1/V2免疫
└─ 进化层（新增）   Prompt CI：traces证据 → 提案 → 黄金套件 → 门禁应用
```

## 2. Agent人设层（重写，非移植）

**11个原生agent文件**，SUL合规（概念借鉴、文本自写），编码我们自己的认识论：

| agent | 模式 | 核心纪律来源 |
|---|---|---|
| sisyphus（主） | primary | 委派纪律+读预算+guard尊重（governance charter同源） |
| atlas（主） | primary | 同sisyphus，侧重多agent编排 |
| sisyphus-junior | subagent | 执行者：单文件聚焦，不做委派 |
| explore | subagent | 只读上下文grep（读预算豁免） |
| librarian | subagent | 外部检索（GitHub/Context7/web） |
| oracle | subagent | 只读高IQ咨询（native tools只读allowlist） |
| metis | subagent | 预规划顾问（隐含意图/歧义识别） |
| momus | subagent | 计划批评者（可验证性/完备性标准） |
| prometheus | subagent | 计划构建者（work breakdown+并行机会） |
| multimodal-looker | subagent | 媒体/PDF/图表解析 |
| hephaestus | subagent | 构建者（快速实现类目） |

**Prompt五段结构**（借鉴OmO结构模式，文字原创，融入我们的认识论）：
`<Role>`身份 → `<Behavior>`阶段门（意图分类/何时停）→ `<Tools>`工具与委派表（静态内联，冻结动态表）→ `<HardBlocks>`禁区（含honest-failure：fail/unknown/blocked合法——Joonghyun OmA概念）→ `<TaskMgmt>`任务纪律。

**语言默认**：英文prompt（与运行时先例一致；模型遵循度更好），产出文本面向用户处可中文。

**Joonghyun OmA三概念内化进prompt**（MIT）：
- 设计回合/执行回合分离：planning类agent在密封契约后结束回合
- Blind jury：review类agent（momus）独立会话评审，产出不可被父agent改写
- Evidence-first：所有claim带exit code/来源hash（对齐epistemic L2概念）

## 3. Prompt进化层（Prompt CI）— 新建

**位置**：petfish仓库 `scripts/prompt_evolution.py` + `.petfish/prompt-evolution/`

```
trigger: 周度(uv run scripts/prompt_evolution.py --weekly) 或阈值(近窗gate失败≥θ)
evidence: traces/dispatches.jsonl（agent级失败率/成本）
          .pi/loop_ledger.jsonl（错误指纹聚类）
          .petfish/gateway/strata.jsonl（thrashing事件）
propose:  分析agent（后台subagent）产出修订diff → proposal.md
validate: uv跑golden suites + trigger evals（复用epistemic benchmarks + petfish evals基建）
apply:    PASS且低风险→git commit（prompt版本化）+ledger记录
          高风险（主agent sisyphus/atlas改动）→落盘提案等用户gate
rollback: git revert（prompt即git对象）
ledger:   .petfish/prompt-evolution.jsonl {ts, evidence_ids, agent, diff_ref, verdict, result}
budget:   进化运行本身走gateway dispatch（成本帽--max-cost）
```

MVP边界：先做"证据→提案→人工gate→git应用"闭环，自动应用后续开。

## 4. Kanban（epistemic侧，Option A+B）

- `scripts/traces_panel.py` + `build_board_html()` → `traces/board.html`（复用静态HTML模式+现有测试骨架）
- 数据：派生自`dispatches.jsonl`+`.pi/task_contract.done/`+`host_agents.json`（Option A零风险）
- `orchestrator/plan.py:81`持久化plan输出→`.pi/board.json`（Option B真backlog列），`_run_one`更新状态
- `harness_backend.py`加`GET /board`路由（活板面）
- 列：backlog/todo / in-progress / blocked（thrashing触发/预算帽）/ done（gate PASS）

## 5. V2适配器完成（adapters/v2.ts填肉）

- `ctx.session.hook("context")`：charter注入+strata过滤+routing hint（V2原语替代V1 transform）
- `ctx.session.hook("compaction")`：reset时自有摘要
- `ctx.permission.hook("evaluate")`+`session.update`：算子升维（revoke local_patch→clean rewrite）
- `model.request` headers：注入`X-Harness-Agent-Id`（gateway身份桥）
- 触发条件不变：OmO迁移完成且V2成为日常（本设计使V2日成本≈填骨架）

## 6. 切换器集成

```
env_switch.py --stack native   # 禁OmO插件tuple + 启用原生agents + guard/epistemic按profile
env_switch.py --stack omo      # 回滚：恢复OmO tuple（共存期兼容）
env_switch.py verify           # +stack一致性检查（agents文件齐全/OmO禁用/心跳活）
```
切换语义：全有全无（避免缝补态），切换前verify强校验（agents 11文件齐全+gateway探活+golden suites绿）。

## 7. 实施波次（并行）

| 波 | 内容 | 方式 |
|---|---|---|
| W1a | kanban（A+B+/board路由+测试） | epistemic仓库内实现（自有repo） |
| W1b | 11个agent prompt撰写（3个writing agents并行：主agent组/咨询组/执行组） | petfish仓库 |
| W1c | prompt_evolution.py骨架+ledger+proposal流程 | petfish仓库 |
| W2 | 切换器--stack集成+verify扩展+golden suite对agent prompt的首轮评测 | petfish仓库 |
| W3 | 全量验收（agents质量抽检/kanban数据流/进化loop演练/切换演练） | 汇总 |

## 8. 验收矩阵（切换前全绿门禁）

- [ ] 11 agents加载且模式/模型绑定正确（V1实测）
- [ ] governance guard对人设agent照常生效（活体测试）
- [ ] golden suites + trigger evals对新人设prompt ≥ 基线
- [ ] kanban board.html数据正确（对真实dispatches）
- [ ] prompt_evolution演练一轮（证据→提案→gate→commit→revert）
- [ ] env_switch --stack native 演练 + --stack omo 回滚演练
- [ ] 三副本parity + gate#7/#8全绿

## 9. 已知边界（诚实披露）

- persona质量：自写prompt首版质量≠OmO多年调教，靠Prompt CI迭代逼近——这是进化层存在的意义
- chat.params hook在v1.18不触发（agent身份靠chat.message）——V2下用model.request headers补强
- epistemic dispatch与OpenCode task()是两套派发系统，本设计不合并（gateway统一模型/effort，派发各归各）
