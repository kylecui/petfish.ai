# Topic Management 回归计划（topic-mgmt-return）

> 版本: v1.0-draft — 待Momus审查
> 日期: 2026-11-27
> 证据基础: 远端opencode.db只读取证（本session）+ petfish-eval-handoff六阶段基准（2026-05）+ 插件能力盘点（explore，2026-11-27）

## 1. 目标与非目标

**目标**：topic上下文注入以"更好的形态"回归默认开启；filter以shadow模式安全回归；全程证据驱动、无静默熄火、无P0复发路径。

**非目标**：
- 不复活fish-trail-compaction（封存维持——用户自己的formal test：p=0.928零效应、recall反降0.167）
- 不改变非context pack用户的默认（v3.4.9 scoping逻辑保留）
- 不重写context-state MCP server

## 2. 证据基线（回归的依据）

| # | 证据 | 数值 | 来源 |
|---|---|---|---|
| E1 | 无注入 vs 有注入：任务质量 | 33/100 vs 98/100 | Phase4 disk-mode评测（2026-05） |
| E2 | 话题召回准确率 | 3/60 vs 80/80 | 同上 |
| E3 | 注入成本 | +228 tok/turn，稳态~100 input | 同上 |
| E4 | 现场token占比 | 注入开销<session总input的0.01%（session均~10M） | 远端jz 70 sessions DB取证 |
| E5 | compaction零效应 | p=0.928 | Round3 formal TAC test |
| E6 | 静默熄火风险实证 | 远端插件文件停留在9-11旧版（md5 78d3a509 vs repo a80ffe22）；config tuple无enabled键；一旦升级到带门控的新文件→默认OFF | 远端md5sum+config比对 |

**诚实边界**：E1-E3全部跑在DeepSeek/Claude/GPT栈上，**当前GLM栈（glm-5.4/5.3-flash）从未测过注入**——这是P2必须补的洞，也是本计划不放行P4的硬门禁。现场相关性数据（ON-era修正率上升至13-19%）混杂严重（工作量剧变、9月巨型session、pattern误报），不作为决策依据。

## 3. 组件裁决

| 组件 | 裁决 | P4后默认策略 |
|---|---|---|
| system-prompt-context-inject | **回归** | manifest `enabled:true`（限context pack装户） |
| topic-context-filter | **回归（新shadow模式）** | `enabled:true, mode:shadow`；enforce需灰度证据+手动翻转 |
| fish-trail-compaction | **永久封存** | `.disabled`维持；文档明确"被用户自己的基准否决" |

## 4. 六项改造（"更好"的具体化）

### C1 消灭静默熄火类（最高优先）
**现状**：inject门控二态（enabled缺省→OFF，inject.ts L1853）；enabled不可env覆盖；手写tuple缺enabled键+新文件→静默熄火（E6实证）。install.py的dedup保留已存在tuple，所以升级不会自动修复。
**改造**：
- a) 门控语义三态化：显式`enabled:false`→关；显式`true`→开；**键缺省→开（legacy语义）**。理由：v3.4.9之前注册插件的用户意图就是ON；manifest通道永远写显式值，新装/升级用户仍走显式opt-in语义。两插件同步修改。统一原则：**"键缺省=沿用该插件在无此键时代的既有行为"**——enabled缺省→ON（v3.4.9前注册即生效），mode缺省→enforce（旧版无mode概念时开启即过滤）。
- b) `/petfish verify`新增WARN项：context pack已装+inject实际OFF→输出一行精确修复命令。
**验收**：fixture模拟"远端场景"（旧式tuple无enabled键+新文件）→插件实际注入+verify给出WARN。

### C2 filter增加shadow模式（结构性防P0）
**现状**：filter只有on/off；历史两次P0（数据丢失、workspace崩溃），靠v2.4.8/2.4.9/2.5.x三次补丁治标。
**改造**：新增`mode: "shadow"|"enforce"|"off"`（新装默认shadow）。shadow=完整打分+将would-remove记录写入filter-debug.log，**永不改写消息流**；enforce才执行过滤。manifest options加mode字段。
**mode缺省语义（Momus审查意见采纳）**：`mode`键缺省→`enforce`（存量`enabled:true`用户行为不变，防止静默降级）；`shadow`只经manifest显式写入或用户显式配置进入。
**验收**：单测——shadow模式消息流byte-diff=0；enforce模式行为与现有一致；故障注入（.petfish目录损坏/权限异常）→fail-open全通过。

### C3 遥测统一与版本可见
**现状**：injected-block-state.json / filter-debug.log / mcp-call-log.jsonl三处分散；无版本戳（远端filter日志2026-09-30停写原因不明）。
**改造**：注入状态加`plugin_version`+`turn_count`字段；`/petfish verify`输出三列表：shipped版本/安装版本/enabled态+最近注入时间戳。
**验收**：在一台版本漂移机器上verify能指出旧版本（用远端现状做fixture）。

### C4 按模型压缩分级验证（GLM补洞）
**现状**：compressionLevel(compact~48tok/full~108tok)已存在（inject L979-985）但从未在GLM上验证；历史显示模型依赖性强（Flash/GPT-Mini在disk-v2下recall -23%，Claude反而获益）。
**改造**：零新代码——用petfish_tester基建复刻v4式消融：{glm-5.4, glm-5.3-flash} × {off, compact, full}。
**验收**：membench-glm报告产出；若GLM下recall劣化>5%→调整默认compressionLevel后重跑，直到达标才放行P3。

### C5 文档与漂移修复
**现状**：agent-install.md L177-178 stale（宣称">=4 registrations"vs verify基线2）；README把fish-trail列在packs/optional（实为packs/core）；全库无一处"如何启用topic插件"的示例；README core-4清单与companion AGENTS.md的core清单互相矛盾。
**改造**：补`"enabled": true`启用示例（install/upgrade文档各一处）；修stale行；统一pack归属表述。
**验收**：新用户按文档操作10分钟内启用成功且verify全绿（实操一遍留痕）。

### C6 发布门禁加固
**现状**：pre_release_check.py check_plugin_contracts只查output-rebinding；三副本一致性靠人工同步（v3.4.10刚手工修过一次drift）。
**改造**：新增check#8——三插件×三副本MD5一致；manifest plugins通道恰含2条且带显式enabled值；compaction不在通道内。
**验收**：人为制造副本漂移→pre_release_check FAIL。

## 5. 分阶段实施与门禁

| 阶段 | 内容 | 退出条件 | 预估 |
|---|---|---|---|
| P1 | C1+C2+C3+C6代码改造（dev分支，每项独立commit） | lsp clean；新增单测全过（三态门控/shadow零变更/verify WARN fixture/门禁FAIL fixture）；pre_release_check全绿 | 1-2天 |
| P2 | C4 GLM基准复测 | membench-glm达标：recall≥off基线-5%且token delta≤+5% | 2-3天 |
| P3 | 灰度：dev机+远端jz（14天） | §6指标无恶化+零P0信号 | 2周 |
| P4 | manifest翻转enabled:true（filter保持shadow）+文档全量更新+release | release checklist全过；pre_release_check FAIL=0 | 0.5天 |
| P5 | enforce翻转决策评审+AGENTS.md经验沉淀 | 决策记录落盘+沉淀条目 | 0.5天 |

**回滚**：全程git revert单commit粒度；远端保留`.bak`链路；shadow模式本身即最大回滚保险。

## 6. 灰度指标定义（严谨版）

| 指标 | 定义 | 采集方式 |
|---|---|---|
| 注入成功率 | 有state写入的turn / 总turn | injected-block-state.json |
| 注入开销 | 注入块字节数/turn（P50/P95） | 同上 |
| 修正率 | 先抽50条pattern命中人工标注校准误报率，再全量统计：校正后命中/user msg | DB SQL（本session已建） |
| 重读率 | Σ(reads)−Σ(distinct read paths)，按session周聚合 | part表SQL（已建） |
| P0信号 | todo continuation失效/system-reminder丢失/消息流被误改/崩溃 | shadow log比对+日常使用观察 |

## 7. 风险

| 风险 | 缓解 |
|---|---|
| GLM对注入块过敏（E1-E3未覆盖） | P2是硬门禁，不过不放行 |
| shadow→enforce后P0复发 | enforce仅灰度证据后手动开；fail-open已内建filter |
| manifest翻转影响存量用户 | dedup保留显式配置；C1三态语义只影响无键tuple（legacy意图=ON） |
| 改造引入新bug | P1改动面≤4文件+每项独立commit |

## 8. 我不知道的部分

1. 远端filter日志2026-09-30停写的真因（P3期间取证回答）
2. GLM栈下注入行为差异（P2回答）
3. `test-plugin/`目录残留的旧版compaction（5493B，与封存版不同hash）是否仍被引用（P1顺带清理）
4. OpenCode上游`messages.transform` hook稳定性（issue #163 open）——Focus前缀依赖它

## 9. 完成契约（可验证谓词）

- [ ] V1: 模拟"旧tuple无enabled键+新文件"环境→插件实际注入+verify输出WARN
- [ ] V2: shadow模式前后消息流byte-diff=0（单测）
- [ ] V3: 人为三副本漂移→pre_release_check FAIL（单测）
- [ ] V4: membench-glm报告存在且达标（文件+数字）
- [ ] V5: 两台灰度机14天零P0信号（遥测日志）
- [ ] V6: 文档示例实操通过（新用户10分钟启用+verify全绿）
