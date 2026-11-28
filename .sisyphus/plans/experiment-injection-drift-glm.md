# 实验计划：Topic注入对GLM长会话漂移的因果效应（injection-drift-glm）

> 版本: v1.0-draft — 待Momus审查
> 日期: 2026-11-27
> 关联: `.sisyphus/plans/topic-mgmt-return-plan.md` 的P2章节（本计划将其细化为可执行实验）
> 决策作用: 本实验是P4（翻转注入默认值）的硬门禁

---

## 1. 实验背景

### 1.1 用户主观感受（发起动机）

用户（petfish作者）报告："禁用了topic mgmt后，context非常容易就用满了"。取证确认其真实性：

- **停止是真实事件**：本地petfish.ai工作区注入日志月份直方图 `5月9次→6月16次→7月9次→8月3次→9月2日(最后)→10月零→11月27日(恢复)`；git `3efeac9`（2026-09-16）将项目级inject写入`enabled:false`；用户级注册11-24才生效。**本地真OFF窗口 ≈ 9月中 → 11月24，约2.7个月。**
- 用户体感语义辨析：字面"窗口容量用满"不成立（全部模型1M窗口，见1.3）；其体验更可能是功能性"session用着用着agent不记得事了"——即**长会话漂移/遗忘**。

### 1.2 历史数据分析（我方取证结论）

| 发现 | 数值/证据 | 等级 |
|---|---|---|
| 注入的召回价值（受控） | 无注入质量33/100、话题召回3/60；有注入98/100、80/80（Phase 4 disk-mode评测，2026-05） | 受控实验，强 |
| 注入成本 | +228 tok/turn，稳态~100；对现场session中位7.48M累计输入占比0.003% | 基准+现场，强 |
| compaction从未发生 | 本地12.6GB库3475 sessions三机制（time_compacting、session_context_epoch）均零事件；远端46GB库三时代全零 | 观察，强 |
| 修正率指标作废 | 早期"修正率上升"系子代理diff载荷误报，人工复核100%误报 | 方法论教训 |
| 模型窗口 | glm-5.3-flash/glm-5.2/glm-5.3/deepseek-v4.1-flash全部1M（官方文档已验证） | 已验证 |
| 远端三时代现场 | E0/E1/E2工作负载与模型栈完全混杂，无法因果归因（jz 70 sessions取证） | 观察 |
| **关键空白** | 33→98的受控证据全部来自DeepSeek/Claude时代（2026-05），**当前GLM栈（E2主力glm-5.3-flash 26/40会话）从未测过注入效果** | 缺口 |

### 1.3 Raw Data索引（可复跑）

| 数据 | 位置 | 状态 |
|---|---|---|
| 远端探针脚本×5 | `kc-ebpf-test-01:/tmp/probe_db{,2,3,4,5}.py` | 临时目录，**需归档** |
| 修正样本+人工复核 | 远端`/tmp/jz_corr_samples.txt` + 本地`C:\Users\kylecui\AppData\Local\Temp\opencode\forensics\` | 临时目录，**需归档** |
| 远端生产库 | `kc-ebpf-test-01:~/.local/share/opencode/opencode.db`（46GB，只读URI查询） | 持久 |
| 本地生产库 | `~/.local/share/opencode/opencode.db`（12.6GB） | 持久 |
| 关键git点 | `3efeac9`(9-16 opt-in)、`b1e4fc6`(manifest通道)、P1五commit(`8706be7..30bd5c6`) | 持久 |
| 历史基准 | `dev_reference/archives/eval-handoff-extracted/petfish-eval-handoff/reports/00-COMPLETE-HISTORY.md` + 同目录`benchmark-scripts/membench_v4.py` | 持久 |
| 本地注入日志 | `petfish.ai/.petfish/fish-trail/plugin-debug.log`（39行，5-26起） | 持久 |

**归档动作（实验准备阶段执行）**：将/tmp探针与样本复制入实验目录`rawdata/`，一并入库版本管理（git-ignored数据+入库脚本）。

## 2. Motivation

1. **用户的体感需要裁决**：它要么是注入停摆的真实因果后果（长会话失忆），要么是共存变量的错觉——现有现场数据因混杂无法裁决，只有受控实验能。
2. **P4需要一个硬门禁**：翻转注入默认值（context pack装户enabled:true）前，必须在GLM栈上证明注入有效——否则是在未验证的模型栈上动全用户默认。
3. **模型依赖性已知存在**：Phase 5证明注入效果随模型变化（Flash/GPT-Mini在disk-v2下recall降23%，Claude获益）。GLM-5.3-flash是混合注意力新架构（线性+稀疏），长上下文行为不可外推。
4. **复利**：产出的容器化基准将成为发版回归资产（P5），测量库成为P3灰度的指标基建。

**Non-goals**：不复审compaction（自家p=0.928封存，不再讨论）；不测filter（另走P3 shadow轨道）；不做现场归因（混杂不可控，留给P3）。

## 3. 假设与预注册（Phase D开始前锁定，之后不得修改）

- **H1（主假设）**：ON臂的中深度探针准确率显著高于OFF臂。操作化：配对Wilcoxon signed-rank，α=0.05，N=30对/模型；判定阈值：至少一个模型上ON−OFF ≥ +15个百分点且p<0.05。
- **H2（次假设）**：ON臂的重读率不随会话深度线性恶化（OFF臂预期恶化）。
- **H3（经济性）**：ON臂每milestone总token消耗 ≤ OFF臂（注入的~0.2K/turn成本被减少的重复探索抵消）。
- **明确不检验**：注入对短期（<10 turn）任务的价值；filter价值；compaction。

**中期窥视规则**：15对时允许一次可行性窥视（崩溃率/方差），**效力解读不具约束力**（防optional stopping），最终分析只在N=30时做一次。

## 4. 实验环境需求

### 4.1 宿主
- 本机Windows + Docker Desktop 29.5.2（已验证在跑）
- **WSL2上调**：`.wslconfig` → `memory=16GB, processors=8`（机器64GB/16核，当前空闲16.6GB；用户执行，`wsl --shutdown`后生效）
- 磁盘：D: 689GB空闲，充裕

### 4.2 容器镜像（`opencode-bench:1.18.35`）
- 基底：`debian:bookworm-slim`
- 固化：opencode **1.18.35**二进制（构建时下载+sha256校验钉死）、python3.11、git、任务fixtures
- 每/arm容器以env变量注入臂配置；两个**模型容器可并行**（zhipuai与opencode-go不同provider，配额不耦合），**同provider内两臂严格串行交错**（points配额耦合）
- API key经env文件注入（git-ignored）：**SiliconFlow key（本实验唯一provider，`api.siliconflow.cn/v1`）**；zhipu key轮换保留为独立安全TODO（曾在SSH输出暴露，与本实验解耦）
- 两模型容器可并行（同账号但模型级限速通常独立；低等级账号若遇TPM限速则降为串行）

### 4.3 实验目录
`D:\MyWorkSpaces\injection-drift-bench\`（**仓库外**，避免牵动petfish.ai发布门禁）：
```
injection-drift-bench/
  Dockerfile  docker-compose.yml
  tasks/           # 10模板×3变体=30任务（fixture repo生成器+步骤脚本+探针+标准答案）
  arms/            # on/off两份opencode.json模板（唯一差异: enabled:true|false）+fixture topic registry生成器
  driver/          # opencode run -s 链式驱动+JSON事件采集
  grader/          # 盲评：关键词rubric+LLM-judge（judge模型与被测臂不同源）
  results/         # 每run一个JSONL（git-ignored）
  rawdata/         # 归档的取证探针与样本
  analysis/        # 预注册分析脚本（Wilcoxon配对+分层重读）
```

### 4.4 模型矩阵（provider：SiliconFlow，按量计费）
| 模型 | SiliconFlow ID | 牌价（输入/输出/缓存 per M） | 选择理由 |
|---|---|---|---|
| GLM-5.3-Flash | `zai-org/GLM-5.3-Flash` | ¥0.80 / ¥2.80 / ¥0.23（无时段折扣） | E2现场主力架构；全页最低价 |
| DeepSeek-V4.1-Flash | `deepseek-ai/DeepSeek-V4.1-Flash` | ¥2.00 / ¥8.00 / ¥0.04；谷时(2-8点)¥1.00/¥4.00/¥0.02 | E2现场次主力，构成真实部署栈 |

（可选项：加`zai-org/GLM-5.3`作第三容器（¥8/¥28），费用×~3——默认不加，见§8迭代）

## 5. 实验准备（Phase A/B，进入Phase C的退出条件）

| # | 事项 | 完成判据 |
|---|---|---|
| A1 | SiliconFlow key准备（新建/复用）+充值≥¥400 | 容器内`opencode models`可见两个模型；余额≥¥400。（zhipu key轮换=独立安全TODO，不阻塞本实验） |
| A2 | `.wslconfig`上调并重启WSL | `docker info`显示≥12GB内存 |
| A3 | 构建镜像并锁定 | `opencode --version`==1.18.35（容器内），sha256记录 |
| A4 | 任务库30个+fixture生成器 | 每任务: fixture repo(8-12文件)+步骤脚本(30-50turn)+3探针+标准答案+评分rubric |
| A5 | 两臂配置模板 | diff仅一行`enabled`布尔；ON臂附fixture registry（任务话题预先建册，含brief） |
| A6 | 驱动脚本 | `opencode run`（首发）→`opencode run -s <sid>`（续接）链式喂入，`--format json`采集，每turn落JSONL |
| A7 | 盲评脚本 | judge侧无arm标签；关键词+LLM-judge双通道，分歧仲裁规则预写 |
| A8 | 归档rawdata | §1.3临时文件复制入`rawdata/` |
| A9 | **臂有效性断言** | ON臂每run后断言`injected-block-state.json`更新且registryHash存在；OFF臂断言**无**该文件——违例即fail-fast |

## 6. 实验步骤

### Phase B：Smoke（1任务×2臂×1模型，共2 runs）
- 目的：验证WSL包络（内存/OOM）、驱动链、臂断言、JSONL完整性
- 退出：2 runs零崩溃、ON臂断言通过、单run墙钟≤30min、WSL内存峰值<80%
- 失败处理：调.wslconfig或减任务长度，重跑smoke

### Phase C：Pilot（5对，flash only）
- 目的：校准探针难度与指标方差
- 校准规则：双臂探针准确率均>90%→探针过易，加深（拉长任务/加干扰切换）；均<20%→任务不自洽，修fixture；臂内方差>臂间效应的3倍→加严配对（同种子更严）或N上调至40（预写规则，不算偷看效力）
- 退出：探针准确率落在20-90%带内、崩溃率<5%

### Phase D：主实验（30对×2模型=120 runs）
- 顺序：同模型容器内**ON/OFF交错**（T1-on,T1-off,T2-on,T2-off...）；两模型容器并行（不同provider）
- 调度：DeepSeek臂的runs尽量落谷时段（2-8点，¥1/¥4减半）；GLM-5.3-Flash无时段折扣随时可跑
- 每15对允许一次可行性窥视（§3规则）
- 每run记录：{arm, model, task_id, seed, opencode版本, 每turn JSON事件, 探针答案原文, tokens(输入/输出/cache), 墙钟, 臂断言结果}

### Phase E：盲评+分析
- 评分：探针答案+交付物经grader盲评（judge不知道arm）；关键词通道与judge通道分歧>10%时人工仲裁并记录
- 分析（预注册脚本，跑前不看不改）：
  - 主分析：每模型内配对Wilcoxon（探针准确率@turn25为主depth，10/40为分层）
  - 次分析：分层重读率斜率、跑题工具调用比、tokens/milestone、墙钟
  - 效应量：Cliff's delta + 95% bootstrap CI

### Phase F：报告+决策
- 产出实验报告（数据+图表+判定），更新主计划P2/P4状态
- 判定→行动映射见§8

## 7. 预期花费

### 费用估算（SiliconFlow按量计费，人民币——牌价核验于2026-11-27官方pricing页）

计算假设：总输入335M/输出13M（中位估计）；缓存命中占输入25%（SiliconFlow自动上下文缓存）；两模型各分一半预算；grader用Qwen3.5-35B（¥0.40/¥3.20）≈¥10。

| 情形 | GLM-5.3-Flash | DeepSeek-V4.1-Flash | 总计 |
|---|---:|---:|---:|
| 中位（DeepSeek全部谷时2-8点） | ≈¥128 | ≈¥152 | **≈¥290** |
| DeepSeek一半谷时 | ≈¥128 | ≈¥229 | ≈¥370 |
| 硬帽（450M/15M全峰值） | ≈¥169 | ≈¥400 | ≈¥590 |

**充值建议：¥400（覆盖中位+缓冲）；硬帽：¥600——余额消耗触帽即停线复盘。**

### 墙钟
- flash: 10-25s/turn → 单run 10-20min → 60 runs（含交错）≈ 12-20h
- 两模型容器并行 → **总墙钟 ≈ 12-20h**，DeepSeek臂的runs尽量排谷时段
- deepseek-v4.1-flash reasoning_effort=100偏慢，若>40s/turn：降为模型默认档并记录（两臂同降，不破坏配对）

## 8. 预期成果与判定→行动映射

| 结果 | 判定 | 行动 |
|---|---|---|
| H1成立（≥1模型+15pp且p<0.05） | 注入在GLM栈有效 | P3灰度按计划执行；P4翻转默认解锁 |
| H1不成立但H2/H3方向一致 | 效应弱或指标不敏感 | 加深探针重跑一次（预注册的唯一次迭代）；仍null→注入价值降级为"模型依赖"，P4不翻转，回到设计层（brief质量/anchor策略） |
| ON显著**劣于**OFF | 注入在GLM有害 | 停：根因分析（注入块干扰？压缩级？），P4不翻转；发现写入AGENTS.md经验 |
| 两模型结论分裂 | 模型依赖实锤 | C4按模型设默认（flash=compact或off，另一模型=on），per-model策略 |

**产出物**：①GLM栈因果结论+效应量；②容器化可复跑基准（发版回归资产）；③校准的漂移测量库（P3指标基建）；④rawdata归档+预注册文档（可审计）

## 9. 校正/迭代方案

| 触发 | 校正 | 次数上限 |
|---|---|---|
| 探针天花板/地板（Phase C） | 加深/修任务——**只允许在Pilot期改任务**，Phase D开始后任务冻结 | Pilot内迭代至退出条件，最多3轮 |
| 方差淹没效应（Pilot/中期窥视） | N升至40（预写规则）或收紧配对 | 1次 |
| 臂断言失败 | fail-fast停线，修fixture/配置后**该run作废重跑** | 不限（属故障非迭代） |
| 配额限速 | SiliconFlow按账号等级有RPM/TPM限制——长session尾段单请求~80K tokens，需TPM余量；被限速则退避+检查账号等级 | 不限 |
| 费用触帽（¥600） | 停线复盘：核对token计量与预算偏差，调整后再续 | 1次 |
| 崩溃率>5%（Phase C后） | 停线查环境（WSL内存/磁盘），修复后从中断点续跑 | 不限 |
| 结果与5月基准矛盾（GLM null vs Claude-era 33→98） | 模型依赖确认→per-model默认；**不得**用对方数据互相"证伪"——那是本实验要回答的问题 | — |

**不可篡改条款**：Phase D开跑后，任务库、探针、评分rubric、分析脚本冻结；任何修改=实验作废重声明（版本号+1，旧数据封存）。

## 10. 风险

| 风险 | 缓解 |
|---|---|
| WSL 2GB→16GB后与日常重载抢内存 | 实验窗口避开日常重载；smoke测内存峰值 |
| opencode非交互`-s`续接行为与TUI不一致 | Smoke阶段验证：续接session的注入断言+消息序列完整性 |
| fixture registry的brief质量差→ON臂注入内容弱 | fixture brief由高配模型预生成+人工抽查3条 |
| judge模型与某臂同源偏置 | judge用与两臂都不同源的模型；关键词通道独立存在 |
| Docker Desktop长时间运行不稳 | 分夜跑，每夜结果落盘即持久；崩溃从中断点续 |
| 30对仍不足以检出效应 | 预写N=40升级规则（§9）；若仍null，接受"现场无法检出"结论本身 |
