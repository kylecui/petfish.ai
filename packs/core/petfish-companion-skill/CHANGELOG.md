# CHANGELOG — petfish-companion-skill

所有重要变更记录在此。版本号遵循语义化版本（仅pack内部版本，独立于PEtFiSh项目版本）。

## [1.14.0] — 2026-12-14

### Added
- **OpenCode v2 双运行时支持** — 包内新增 `.opencode/plugin/v2/{companion-gateway,governance,model-router,epistemic}/index.ts` 适配器与 `.opencode/plugin/lib/v2-helpers.ts`，与 `lib/plugin/`、`.opencode/plugin/` 保持三份字节一致；适配器通过 `../../lib/<module>` 复用共享逻辑，不运行时导入 `@opencode/plugin`。
- pack manifest 新增可选 `plugins_v2` 通道：`["companion-gateway", "governance", "model-router", "epistemic"]`；v1 `plugins` 与 `plugin_count` 保持不变，默认 options 仍以 v1 条目为单一来源。

### Changed
- pack 版本 1.13.0 → 1.14.0。
- `scripts/pre_release_check.py` 增加 v2 适配器契约与多副本一致性校验，并对 v1/v2 双运行时分别执行安装与 installed-payload 检查。

### QA
- 待 Wave 4 验证：完整 pytest 套件、TypeScript 插件测试套件、`pre_release_check.py`（v1 与 v2 本地门禁）。

## [1.13.0] — 2026-12-10

### Added
- **治理插件（governance.ts，默认启用）** — 面向 `sisyphus` 与 `atlas` 的角色守卫：阻断 `.sisyphus/`、`.petfish/`、`.opencode/` 之外的直接写入，每轮读取预算为4次，阻断可变 shell 命令；每个实例写入一次 `.petfish/gateway/heartbeat.json`。
- **认知插件（epistemic.ts，opt-in，默认关闭）** — 基于 `lib/strata`、`thrash`、`provenance` 与 `routing` 的认知回路。
- **11个原生 OpenCode agent** — `.opencode/agents/` 下的扁平 `.md` 文件（`sisyphus`/`atlas` 可作主 Agent，其余为子 Agent）；不锁定模型、无机器特定路径。
- **`model-router` 插件** — 按 provider 家族设置有效的 reasoning effort（GLM/Kimi 为 `low|high|max`，DeepSeek 为 `none|low|high|max`；`medium` 回退到 `high`）；从不更改模型、provider 或 temperature；失败时放行。
- **共享 `injectBlock` helper** — 使 companion、gateway 与认知插件的系统提示注入幂等，重启后的会话不再重复注入。

### Changed
- 安装器随包分发插件资源（含插件入口所需的 `lib/`）与扁平 agent 文件；不覆盖已有用户文件，卸载只移除 registry 记录的本次安装拥有的文件。
- pack manifest：companion 1.12.0 → 1.13.0，agent_count 0 → 11，plugin_count 1 → 4。
- `scripts/pre_release_check.py` 新增 installed-payload 与 companion-parity 校验，并强制版本号严格递增。

### QA
- Windows 上 `pytest` 736 passed；Linux 容器运行 732 passed，4 skipped。一次真实的非 force 安装注册了10个插件资源与11个 agent。

## [1.3.0] — 2026-06-18

### Added
- **Gateway Step 2.6: Reading-Notes Check** — agent读文件前先查笔记，避免重复阅读
- **Staleness检测** — file_mtime + file_size stat比对（1次stat调用，不读内容）
- **Gateway Trace可观测性** — 每轮回复开头输出结构化trace行 + 追加JSONL
- **verify_trace.py** — trace验证脚本（纯stdlib）
- **reading_notes_lint.py** — 阅读笔记JSONL验证器（纯stdlib）
- **SKILL.md Section 10** — 阅读笔记完整行为规范（何时记/不记/检索/staleness/格式）

### Changed
- Gateway Trace格式增加 `step2.6=notes:hit/total` 字段
- pack AGENTS.md增加阅读笔记行为指令 + staleness检测说明

### QA
- verify_trace.py: 2/2 trace entries PASS
- reading_notes_lint.py: 3/3 valid entries PASS, 4/4 invalid entries rejected

## [1.2.0] — 2026-06-18

### Added
- **Contract-Driven Gateway Atoms** — 5个Gateway步骤形式化为机制原子
  - step0-mode-read: depth/rigor schema校验
  - step1-topic-check: topic relation分类
  - step1.5-failure-signal: 失败信号regex检测
  - step2-skill-sense: skill缺口关键词检测
  - step2.5-anti-sycophancy: 评价性问题检测（detection级）
  - gateway-macro: 跨步骤carried obligations
- **6个契约文件**（contracts/）+ **6个fixture文件**（fixtures/）+ **6个验证器**（validators/）
- **references/contract-methodology.md** — 完整方法论 + claim boundary
- **实施纪律（最小代码原则）** — 先读后写 + 六问，编码到AGENTS.md（用户侧强制）

### Changed
- `fish-calibrate` TRIGGERS扩展：新增"好吗"、"合理"、"你觉得"等评价性关键词
- 根AGENTS.md + pack AGENTS.md增加实施纪律 + 契约驱动行为章节

### Fixed
- **修复循环实证**：Phase 3验证器捕获calibrate TRIGGERS缺失中文评价性问句模式 → 修复 → 回归通过

### QA
- 42/42 contract validator checks PASS
- skill-sense eval回归: 20/20 PASS (accuracy 1.0000)
- failure-signal eval回归: 15/15 PASS (accuracy 1.0000)
- install管线验证: shutil.copytree递归分发contracts/fixtures/validators

## [1.1.0] — 2026-06-10

### Changed
- 随v1.7.0项目release发布，companion pack初始版本记录
