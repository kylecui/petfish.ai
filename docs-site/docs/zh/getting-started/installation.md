# 安装

PEtFiSh安装到你的AI编码助手的技能目录中，整个过程不到两分钟。

## 前置条件

- **一个AI编码助手** — OpenCode、Claude Code、Cursor、Codex、Copilot、Windsurf或Antigravity
- **`uv`** — Python包管理器（[安装uv](https://docs.astral.sh/uv/getting-started/installation/)）— 安装器通过PEP 723自动引导

## 一键安装

一条命令安装用户级运行时（skill、agent、plugin、MCP server）并写入 OpenCode 配置。包装脚本在缺少 `uv` 时为当前用户安装它，下载 `install.py`，再以 `--global` 运行。pack 内容来自最新 GitHub release，取不到时回退到 `master`。

**macOS 和 Linux：**

```bash
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack init,companion
```

POSIX 脚本已在 Linux 上验证，尚未在 macOS 上执行。

**Windows（PowerShell 5.1 或 7）：**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --pack init,companion
```

如果 macOS 或 Linux 上访问 GitHub 困难，在原始 URL 前加上镜像前缀：

```bash
curl -fsSL https://ghfast.top/https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --pack init,companion
```

## 快速安装

安装两个核心包 — `init`（项目初始化器）和`companion`（Companion Gateway + 内置技能）：

```bash
uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --pack init,companion --detect
```

`--detect`会自动检测你的AI平台。也可以用`--platform opencode`（或`claude`、`cursor`、`codex`、`copilot`、`windsurf`、`antigravity`）明确指定。

!!! note "自动版本管理"
    安装器会自动下载**最新稳定版本**，无需手动指定版本号。

## 选择Profile

安装`init`和`companion`后，在AI助手中运行`/initproject`选择一个profile。每个profile会自动安装对应的技能包：

| Profile | 自动安装的包 |
|---|---|
| `minimal` | `petfish` |
| `code` | `deploy`, `petfish`, `testdocs` |
| `course` | `course`, `petfish` |
| `ops` | `deploy`, `petfish` |
| `security` | `deploy`, `petfish`, `testdocs`, `trust` |
| `research` | `petfish`, `research` |
| `writing` | `petfish`, `ppt` |
| `comprehensive` | `course`, `deploy`, `petfish`, `ppt`, `testdocs`, `trust`, `context`, `research`, `reflect` |

也可以手动安装单个包：

```bash
uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --pack deploy --detect
```

## 可用技能包

| 包 | 用途 | 技能数 |
|---|---|---|
| `init` | 项目初始化器和`/initproject`向导 | 1 |
| `companion` | Companion Gateway、`/petfish`、内置生命周期技能 | 2 |
| `course` | 课程大纲、内容、实验、QA/QC工作流 | 15 |
| `deploy` | 部署、CI/CD、健康检查、回滚、运维 | 7 |
| `testdocs` | 测试用例和使用文档生成 | 2 |
| `petfish` | 工程写作风格 | 1 |
| `ppt` | 演示文稿设计 | 2 |
| `calibrate` | 评审反迎合校准 | 1 |
| `context` | 话题治理和上下文隔离 | 1 |
| `trust` | 技能信任治理引擎 | 1 |
| `research` | 研究工作台 — 覆盖8个领域的50个技能 | 50 |
| `reflect` | 结构化反思与纠正行动 | 1 |

## 平台支持

PEtFiSh支持8个AI编码平台：

| 平台 | 技能目录 | 指令文件 |
|---|---|---|
| OpenCode | `.opencode/skills/` | `AGENTS.md` |
| Claude Code | `.claude/skills/` | `CLAUDE.md` |
| Codex | `.agents/skills/` | `AGENTS.md` |
| Cursor | `.cursor/skills/` | `.cursor/rules/*.mdc` |
| GitHub Copilot | `.github/skills/` | `.github/copilot-instructions.md` |
| Windsurf | `.windsurf/skills/` | `.windsurfrules` |
| Antigravity | `.agents/skills/` | `AGENTS.md` + `GEMINI.md` |
| Universal | `.agents/skills/` | `AGENTS.md` |

## 重启生效

!!! warning "安装后需要重启AI助手"
    大多数AI编码平台在会话启动时加载技能。安装完成后，**退出并重新启动**AI助手才能生效。

    安装后首次启动 OpenCode 需要下载插件 SDK，可能要等一两分钟。

    | 平台 | 重启方式 |
    |---|---|
    | OpenCode | `Ctrl+C`，然后`opencode`（或`opencode -s <session_id>`恢复会话） |
    | Claude Code | `/exit`或`Ctrl+C`，然后`claude --continue` |
    | Cursor / Copilot / Windsurf | `Ctrl+Shift+P` → "Reload Window" |
    | Codex | `Ctrl+C`并重新启动（技能可能动态重载） |

## 验证安装

重启后，在AI助手中运行`/petfish`。你应该能看到已安装的包和技能数量。

## 升级

**macOS 和 Linux：**

```bash
curl -fsSL https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.sh | sh -s -- --upgrade
```

**Windows（PowerShell 5.1 或 7）：**

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/kylecui/petfish.ai/master/bootstrap.ps1))) --upgrade
```

或者，已安装 `uv` 时，用 `--force` 重新运行安装命令升级：

```bash
uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --pack all --force
```

或运行`/petfish upgrade`查看升级命令。

## OpenCode v2

!!! note "OpenCode v2"
    与 v1 并列支持 OpenCode v2，安装器在安装时选择插件布局。已有安装用 `install.py --upgrade --global --opencode-runtime v2`（或 `v1`）切换；在 `--offline` 下或 `--pack` 过滤漏掉拥有插件文件的 pack 时拒绝执行。详见安装指南中的 [OpenCode v2](https://github.com/kylecui/petfish.ai/blob/master/docs/agent-install.md)。

## 常见问题

??? tip "找不到uv"
    安装uv：<https://docs.astral.sh/uv/getting-started/installation/>

??? tip "平台自动检测识别错误"
    使用`--platform <name>`明确指定：
    ```bash
    uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --pack init,companion --platform opencode
    ```

??? tip "网络问题（中国大陆/受限防火墙）"
    安装器内置镜像回退（`ghfast.top` → `ghproxy.com`），带重试。如果所有镜像都失败，可以克隆仓库后离线安装：
    ```bash
    git clone https://github.com/kylecui/petfish.ai.git
    uv run ./petfish.ai/install.py --pack <alias> --platform <PLATFORM> --target . --offline
    ```

## 私有仓库

对于私有或企业GitHub仓库：

```bash
GITHUB_TOKEN=xxx uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --pack init,companion
```
