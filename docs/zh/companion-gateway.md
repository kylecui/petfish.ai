# Companion Gateway

胖鱼的Companion Gateway是每条消息的自动入口。不靠agent"记得"去做——直接写在项目指令文件的最高优先级位置，每轮都跑。

## 工作原理

```
用户消息
    → [Companion Gateway]
          │
          ├─ Step 0: Mode Read (project-mode.yaml)
          ├─ Step 1: Topic Check (topic_detect MCP)
          ├─ Step 1.5: Failure Signal Detection (上轮错误检测)
          ├─ Step 2: Skill Sense (能力缺口检测)
          ├─ Step 2.5: Anti-Sycophancy Check (评价性问题)
          └─ Step 3: Proceed (正常处理)
```

### Step 0: 模式读取

PEtFiSh 支持两种运行时。Mode Read 根据上下文选择正确的运行时。

#### Step 0A: 本地模式读取

当运行时是本地的，或显式选择了本地适配器（OpenCode、Claude Code、Codex 等）时使用。

优先级：
1. `.opencode/project-mode.yaml` 或平台等价的模式文件
2. 本地项目配置
3. Session 覆盖
4. 默认值（`depth: balanced, rigor: false`）

每次session首条消息时读取 `.opencode/project-mode.yaml`（如存在）：

```yaml
depth: balanced       # urgent | balanced | thorough
rigor: false          # true | false (depth=thorough时强制为true)
```

**Depth** 控制调试、搜索和失败响应的激进程度：

| Depth | Bug处理 | 依赖问题 | 搜索策略 | 失败响应 |
|---|---|---|---|---|
| urgent | 先绕过，记TODO | 用替代方案 | 第一个可信结果 | 快速修→继续 |
| balanced | 正常调试流程 | 理解基础后修复 | 2-3来源 | 标准流程 |
| thorough | 必须找根因 | 全影响分析 | 多源交叉验证 | 证据驱动修复 |

**Rigor**（为true或被 `depth: thorough` 强制时）增加计划-评审纪律：3+步骤任务需要正式计划文件、Momus评审后才实施、显式声明假设。

**Session内切换**：用户说"紧急"/"仔细"/"严谨"等关键词时在当前session内切换模式，不写文件。下次session自动恢复。

文件不存在时默认 `depth: balanced, rigor: false`，不阻塞。

#### Step 0B: 在线模式读取

当运行时是在线的，或用户要求使用 ChatGPT Project / 托管聊天项目时使用。

优先级：
1. ChatGPT Project 指令
2. 上传的项目策略文件
3. 当前对话状态
4. 用户声明的模式
5. Session 推断

如果没有连接本地适配器，本地执行不可用。助手可以渲染命令或预览，但不得声称已执行。

在线运行时默认值：
- `depth: balanced`（从对话推断）
- `rigor: false`（没有本地文件系统存放计划文件）
- `execution_truth_default: advice_only`
- `filesystem: unavailable`

### Step 1: 话题检测

调用MCP的 `topic_detect`，看当前消息跟活跃话题什么关系。

三个风险等级：
- **low (0-30)**：没事，静默继续。
- **medium (31-60)**：回复开头说一句上下文范围。
- **high (61-100)**：暂停，告诉你话题漂了，建议fork/switch/reset。

MCP挂了？不卡你，静默降级。

### Step 1.5: 失败信号检测

扫描**上一轮assistant回复**和工具错误输出，匹配已知失败模式。命中且存在对应skill/pack时推荐安装。

**触发条件（全部满足）：**
1. 上一轮明确承认无法完成或工具返回已知错误模式。
2. 存在已知skill/pack可以解决该类失败。
3. 该信号本session未推荐过（去重）。
4. 对应skill/pack未安装。

**信号→Pack映射：**

| 失败模式 | 推荐Pack |
|---|---|
| 无法读取/解析PDF/PPTX | `ppt` |
| 部署/Docker失败 | `deploy` |
| 测试用例生成困难 | `testdocs` |
| 研究深度不足 | `research` |
| 上下文污染/漂移 | `context` |

输出格式：
```
💡 检测到上轮失败信号 — <pack> skill可以处理此类问题。安装: /petfish install <pack>
```

### Step 2: 能力感知

三层检测，看你是不是缺了什么能力。

**Tier 1 — 关键词匹配**：基于 `catalog_query.py` 里的TRIGGERS表做匹配。你说"部署"，它知道推荐deploy pack。三个条件同时满足才推荐：消息命中关键词 + 该pack没装 + 本session没推荐过。

核心包（init、companion、petfish、toolchain）直接从petfish.ai安装。可选包（course、research、deploy等）通过petfish-market分发——安装命令自动解析，用户无感知。

**Tier 2 — 意图感知**：Tier 1没命中时，判断你是不是在要一个需要外部集成的能力——发邮件、画甘特图、接监控——而agent自己和已装的skill都做不了。触发时建议 `/petfish search <关键词>`。

**Tier 3 — 没事**：什么都没检测到，闭嘴。

推荐挂在回复末尾，不打断你。每个领域每session最多提醒一次。

> **v1.4说明**：可选pack（course、research、deploy等）通过petfish-market分发。当Skill Sense推荐可选pack时，安装命令通过market解析——用户体验相同，底层解析路径不同。

### Step 2.5: 反迎合检查

在回答评价性问题（"好吗?"、"对吗?"、"what do you think?"）之前：

1. **暂停**。不要立即同意。
2. 定义"好"在此语境下的含义（rubric-first）。
3. 找到至少**一个**提案可能错误的原因。
4. 然后再形成结论。

如果真诚努力后找不到反论 → 同意是合理的。
如果跳过此步骤 → 你在迎合用户。

**主动性与Rigor绑定：**

| Rigor | Anti-Sycophancy Level |
|---|---|
| off | 仅对显式评价性问题（"好吗?", "对吗?"） |
| on | 也对隐式寻求认可 + 技术断言进行检查 |

### Step 3: 正常处理

Gateway跑完，进入正常工作。

### 交互后更新

这轮交互有实质成果（改了代码、输出了文档、做了决定）？调用 `topic_update` 更新话题状态。

## Debug模式

在 `.petfish/fish-trail/config.yaml` 里配置：

```yaml
companion_gateway:
  debug: true
```

- `debug: true`：每次都把Gateway决策过程打出来（开发用）。
- `debug: false`（默认）：只在medium/high风险或有推荐时才显示。

Debug输出长这样：

```
🐟 [gateway] topic: relation=continue, risk=12 (low), confidence=0.92 → silent
🐟 [gateway] skill: no gap → pass

🐟 [gateway] topic: relation=switch, risk=67 (high), confidence=0.85 → suggest fork
🐟 [gateway] skill: gap=deploy (detected "Docker部署") → recommend

🐟 [gateway] topic: relation=continue, risk=5 (low), confidence=0.95 → silent
🐟 [gateway] skill: tier2 gap detected (intent="发邮件通知", need="邮件服务集成") → suggest search
```

## 依赖

Gateway靠两个东西：

**1. context-state MCP** — 在 `opencode.json` 里配置：
```json
{
  "mcp": {
    "context-state": {
      "type": "local",
      "command": ["uv", "run", "python", ".opencode/skills/fish-trail/mcp/context-state/server.py"]
    }
  }
}
```

**2. catalog_query.py TRIGGERS** — companion skill里的关键词匹配表：
```
.opencode/skills/fish-brain/scripts/catalog_query.py
```

## 安装

用一条命令装 `companion` + `context` pack，Gateway自动生效。

**Windows PowerShell 5.1 或 PowerShell 7：**
```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --pack companion,context
```

**Linux、WSL、macOS：**
```bash
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack companion,context
```

包装器确保 `uv` 用户级可用，并委托 `uv run install.py --global`。OpenCode 的用户级目录是 `~/.config/opencode`，包含 `agents/`、`plugin/`（含 `plugin/lib/`）、`mcp/<server>/`、`skills/`、`commands/`、`skill-index.json`、`installed-packs.json`。它只在 `opencode.json` 中追加该 pack 的 MCP server（指向 `uv` 与 server 脚本的绝对路径）、需要选项的 `plugin` 元组，以及 `--default-agent` 给定时的 `default_agent`；其他条目绝不删除或改写，首次修改前写带时间戳的备份并只保留最新三份。无需选项的插件不注册——OpenCode 1.18.x 会自动扫描插件目录。

Gateway规则通过已注册的插件注入；项目级安装还会额外合并一段 `AGENTS.md`。

## 验证

验证关键词匹配：
```bash
uv run python .opencode/skills/fish-brain/scripts/catalog_query.py --search "Docker"
# 应返回 deploy pack
```

验证失败信号检测：
```bash
uv run python .opencode/skills/fish-brain/scripts/catalog_query.py --check-failures "无法读取PDF文件"
# 应返回 ppt pack 推荐
```

验证MCP连接：
```bash
uv run python .opencode/skills/fish-trail/mcp/context-state/server.py
# 应启动JSON-RPC server
```

跑测试：
```bash
uv run pytest tests/test_companion_gateway.py -v
```

## 原生Agents

`companion` pack（1.13.0）随包分发11个原生OpenCode agent，以扁平`.md`文件安装到`.opencode/agents/`下。

- **可作主Agent的编排者**：`sisyphus`（默认全周期编排者）与`atlas`（并行任务编排者）。
- **子Agent**：`oracle`、`metis`、`momus`、`prometheus`、`explore`、`librarian`、`sisyphus-junior`、`multimodal-looker`、`hephaestus`。
- 7个顾问/观察类子Agent（`oracle`、`metis`、`momus`、`prometheus`、`explore`、`librarian`、`multimodal-looker`）拒绝`edit`、`write`、`patch`。

随包文件是可移植的：不锁定模型（每个agent继承会话模型），不含机器特定路径。要为某个agent绑定模型，在**项目**`opencode.json`的单数顶层`agent`键下设置：

```json
{
  "agent": {
    "sisyphus": { "model": "provider/model-id" }
  }
}
```

安装器仅在传 `--default-agent` 时写入 `default_agent`（仅 OpenCode 平台）。要让每次会话都以sisyphus人设启动，传 `--default-agent sisyphus`；否则在workspace的`opencode.json`里加`"default_agent": "sisyphus"`（或加到用户级`~/.config/opencode/opencode.json`以作用于所有工作区）。

## 在其他工作区使用运行时（Using the runtime in another workspace）

- **用户级（推荐）** —— 一条命令包装器使用 `--global`，把运行时部署到 `~/.config/opencode` 并注册进 `~/.config/opencode/opencode.json`。`--upgrade` 只刷新自有文件；`--uninstall --pack companion` 精确移除安装内容。
- **按工作区** —— 用显式目标运行安装器：
  ```bash
  uv run <path to install.py> --pack companion --target <workspace>
  ```
  目标目录必须已存在。安装器会把插件条目合并进已有的`opencode.json`。agent文件、manifest注册的插件入口及其`lib/`资源在不带`--force`时不会被覆盖，而升级到更新版本的pack会自动应用`--force`；MCP服务器目录和legacy `system-prompt-rules.ts`入口在每次安装时都会重新部署。传 `--default-agent sisyphus` 可写入 `default_agent`，否则安装器保持不动。
- **手动复制（回退）** —— 把11个agent文件复制到`~/.config/opencode/agents/`，把`governance.ts`、`epistemic.ts`、`companion-gateway.ts`和整个`lib/`目录复制到`~/.config/opencode/plugin/`，在`~/.config/opencode/opencode.json`的`plugin`下用绝对路径注册它们，并在那里设置`default_agent`。`lib/`必须与入口文件相邻，否则治理插件无法初始化。此方式已在Windows（隔离profile）和Linux上用OpenCode 1.18.3验证。
- **注意** —— 如果某工作区已存在不同的`.opencode/plugin/lib/policy.ts`，安装器会原样保留，治理插件将无法初始化。删除该文件或用`--force`重装。

## 治理插件（编排守卫）

治理插件（`governance.ts`）默认启用。它只约束**编排类**agent——默认`sisyphus`与`atlas`，通过`.opencode/project-mode.yaml`的`orchestrator_agents`配置。对被约束的agent：

- 阻断对`.sisyphus/`、`.petfish/`、`.opencode/`之外路径的直接编辑/写入；
- 每用户轮次把直接`read`/`grep`/`glob`（含`ls`）限制为`max_orchestrator_reads`次（默认`4`）；
- 阻断可变shell命令（如`git commit`、`git merge`、`rm`），只读shell（如`git merge-base`）放行。

守卫模式由`.opencode/project-mode.yaml`中的`orchestrator_guard`键控制——`strict`、`warn`或`off`（文件不存在时默认`strict`）。要在运行时关闭守卫，在`.opencode/project-mode.yaml`中设`orchestrator_guard: off`。要完全停用治理插件，在`opencode.json`中把它`plugin`元组的`enabled`选项设为`false`：当`options.enabled === false`时插件立即返回。守卫拦截时会提示编排者通过`task()`委派，而不是绕过。

`.opencode/project-mode.yaml`不存在时，`governance.ts`使用`lib/config.ts`中的以下内置默认值：

```ts
export const DEFAULT_PROJECT_CONFIG = {
  depth: "balanced",
  rigor: false,
  orchestrator_guard: "strict",
  max_orchestrator_reads: 4,
  orchestrator_agents: ["sisyphus", "atlas"],
  thrashing: {
    theta_f: 2,
    theta_d: 3,
    theta_r: 0.35,
    warmup_turns: 2,
    max_resets: 3,
  },
  epistemic: {
    enabled: false,
    enforce_reset: false,
    mcp_url: "http://127.0.0.1:8787/mcp/epistemic",
    mcp_timeout_ms: 1500,
  },
}
```

## 认知插件（Epistemic）

认知插件（`epistemic.ts`）为可选，默认关闭。在`.opencode/project-mode.yaml`中启用：

```yaml
epistemic:
  enabled: true          # 默认 false
  enforce_reset: false   # 默认 false
  mcp_url: http://127.0.0.1:8787/mcp/epistemic
  mcp_timeout_ms: 1500
```

它加入V1来源标记、thrashing升级与受控上下文重置。任何实况消息变更失败时一律回退到未修改的消息流。`enforce_reset`为true时，已证实的thrashing事件要求重置而非仅告警。该插件仅由`.opencode/project-mode.yaml`中的`epistemic.enabled`（默认`false`）控制：`epistemic.ts`在启动时读取该配置文件，当其不为`true`时立即返回。它从不读取其`plugin`元组上的选项，因此在`opencode.json`里设置`epistemic.ts`选项没有效果——应改为修改`.opencode/project-mode.yaml`中的`epistemic.enabled`。

## OpenCode 1.18.x权限模型

本节权限模型仅适用于OpenCode **1.18.x**。

- Agent frontmatter的`permission:`（**单数**对象映射）生效。7个顾问/观察类agent声明`permission: { edit: deny, write: deny, patch: deny }`。
- 外部目录授权应写在**项目**配置的`agent.<id>.permission.external_directory`下，即path → `allow`的对象映射：

```json
{
  "agent": {
    "sisyphus": {
      "permission": {
        "external_directory": { "/absolute/path/*": "allow" }
      }
    }
  }
}
```

**已知陷阱（OpenCode 1.18.x）**：

- V2文档中的`permissions:`（复数）规则列表键在agent文件里会被解析但**无效**（inert）。这样写的规则静默不生效。
- 复数`agents`配置键会被拒绝。

frontmatter用`permission`（单数），项目配置用`agent`（单数）。PEtFiSh开发仓库的`scripts/env_switch.py verify`（开发工具，不随任何pack安装）会标出无效的复数`permissions:`键。

## 开发仓库工具（不随包分发）

下面三个标准库脚本只存在于PEtFiSh**开发仓库**，不随任何pack安装。它们在开发仓库根目录运行，且从不打印provider凭据。

### `scripts/env_switch.py`

查看、切换、验证与回滚环境。子命令：`status`、`switch`、`verify`、`rollback`。

```bash
uv run scripts/env_switch.py status [--json]
uv run scripts/env_switch.py switch [--form {gateway,direct}] [--guard {strict,warn,off}] \
    [--depth {urgent,balanced,thorough}] [--rigor {on,off}] [--epistemic {on,off}] \
    [--runtime {auto,v1,v2}] [--stack {native,omo}] [--default-agent NAME] \
    [--profile {daily,research,paper,solo,native}] [--dry-run] [--json]
uv run scripts/env_switch.py verify [--allow-legacy] [--quick] [--json]
uv run scripts/env_switch.py rollback [--target {all,opencode.json,project-mode.yaml}] [--json]
```

`switch`写前先备份，并把变更记录到`.petfish/backups/switch-manifest.json`。Profile：`daily`（直连provider、strict守卫、认知关闭）、`research`（gateway、strict守卫、balanced、认知开启）、`paper`（gateway、strict守卫、thorough+rigor、认知enforce）、`solo`（守卫与认知均关闭）、`native`（原生栈、直连provider、sisyphus默认）。显式flag覆盖profile预设。`verify --quick`跳过耗时的effective-permissions子进程检查。

### `scripts/verify_container.py`

在Linux容器内跑测试套件（或任意命令），所以绿灯意味着"在Linux上通过"，而不只是"在开发者机器上通过"。

```bash
uv run python scripts/verify_container.py [--runner {auto,docker,host}] [--build] [--no-build] [--stream] [-- <command...>]
```

- 默认命令：Docker runner中执行`python -m pytest tests/ -q`。
- `--runner auto`（默认）仅当`docker version`与`docker compose version`都成功时才用Docker；否则打印恰好一行`WARN`并回退到host runner。
- `--runner docker`不回退——Docker不可用时退出码为`3`。
- `--runner host`在本地主机运行同一命令。

### `scripts/prompt_evolution.py`

面向`.opencode/agent/*.md`提示词的门禁式、可审计Prompt CI。子命令：`collect`、`propose`、`validate`、`apply`、`rollback`、`status`。

```bash
uv run scripts/prompt_evolution.py collect [--traces-dir TRACES_DIR] [--gateway-dir GATEWAY_DIR] [--loop-ledger LOOP_LEDGER] [--window-days WINDOW_DAYS] [--json]
uv run scripts/prompt_evolution.py propose --agent AGENT --evidence EVIDENCE [--json]
uv run scripts/prompt_evolution.py validate --proposal PROPOSAL [--timeout TIMEOUT] [--json]
uv run scripts/prompt_evolution.py apply --proposal PROPOSAL [--yes] [--json]
uv run scripts/prompt_evolution.py rollback --agent AGENT [--json]
uv run scripts/prompt_evolution.py status [--json]
```

`collect`从`$PETFISH_EPISTEMIC_DIR/traces`读取epistemic traces（默认用同级`epistemic-harness`检出目录）。`apply`不带`--yes`时是dry-run；校验通过的低/中风险提案原子替换提示词，高风险提案即使带`--yes`也一律转入pending-review。除显式`apply`/`rollback`目标外，写入都留在`.petfish/prompt-evolution/`下。`collect`默认：`--window-days 30`、`--gateway-dir .petfish/gateway`、`--loop-ledger .pi/loop_ledger.jsonl`。
