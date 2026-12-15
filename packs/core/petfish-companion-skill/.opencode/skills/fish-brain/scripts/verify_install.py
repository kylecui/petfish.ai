#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# ///
"""PEtFiSh 安装体检 — 可视化验证升级后的全部新能力是否真正参与运行。

用法（项目根目录）:
    uv run .opencode/skills/fish-brain/scripts/verify_install.py
    # 或免升级直接用最新版体检:
    uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/.opencode/skills/fish-brain/scripts/verify_install.py

检查项（互相独立，单项失败不影响其余）:
    1. 插件文件        5个TS插件是否齐（含 companion-gateway.ts）
    2. 插件注册        opencode.json 的 plugin 数组 ≥2（rules+gateway）
    2b. 话题注入       （装了 context pack 才查）inject 实际关闭 → WARN+修复命令；汇总附 topic 插件状态表
    3. MCP 注册        skill-vault（v3.3.0+）等 MCP server 注册
    4. vault 自检      skill-vault server.py --selftest 子进程实测
    5. 网关版本        companion-gateway.ts 含 domains+Skill Vault（防陈旧副本）
    6. 规则文件        petfish-companion.md 含 Gateway Trace；petfish-toolchain.md 独立存在
    7. 索引质量        skill-index 的 domains/pack归属/market 条目
    8. pack 版本       registry 关键版本清单 + 最新 release 提示
    9. 新命令         /petfish load（v3.4.0+）
   10. course 能力    （装了才查）outline-constraints/双门禁/测评skill/交互件

退出码: 全PASS=0，任何FAIL=1（WARN不影响）。
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
O = ROOT / ".opencode"

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"
ICONS = {PASS: "✓", FAIL: "✗", WARN: "⚠", SKIP: "–"}
results: list[tuple[str, str, str]] = []  # (status, name, detail)


def record(status: str, name: str, detail: str = "") -> None:
    results.append((status, name, detail))


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def head(msg: str) -> None:
    print(f"\n{msg}")


UNKNOWN = "unknown"
TOPIC_INJECT = "system-prompt-context-inject.ts"
TOPIC_PACK_PLUGIN_DIR = Path("packs") / "core" / "fish-trail" / ".opencode" / "plugin"
STATE_FILE = Path(".petfish") / "fish-trail" / "injected-block-state.json"
STATE_TIME_KEYS = ("lastInjectedAt", "last_injected_at", "updatedAt", "updated_at", "injectedAt", "injected_at")


def _plugin_basename(name: str) -> str:
    return name[:-3] if name.endswith(".ts") else name


def plugin_file_path(plugin_dir: Path, name: str, runtime: str = "v1") -> Path:
    if runtime == "v2":
        return plugin_dir / _plugin_basename(name) / "index.ts"
    return plugin_dir / name


def plugin_present(plugin_dir: Path, name: str, runtime: str = "v1") -> bool:
    return plugin_file_path(plugin_dir, name, runtime).is_file()


def plugin_registration(config, name: str, runtime: str = "v1") -> "tuple[bool, bool | None]":
    """opencode.json 里 name 的 (是否注册, enabled)。

    v1: 查 ``plugin`` 数组（string 或 ``[path, options]`` tuple）。
    v2: 查 ``plugins`` 数组（``{"package", "options"}`` dict）。
    enabled=None 即无 enabled 键或纯字符串注册（legacy=ON）。
    """
    if runtime == "v2":
        entries = config.get("plugins") if isinstance(config, dict) else None
        target = _plugin_basename(name)
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            package = entry.get("package")
            if not isinstance(package, str):
                continue
            tail = package.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if tail != target:
                continue
            opts = entry.get("options")
            enabled = opts.get("enabled") if isinstance(opts, dict) else None
            return True, None if enabled is None else bool(enabled)
        return False, None
    entries = config.get("plugin") if isinstance(config, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        path, opts = entry, None
        if isinstance(entry, list) and entry:
            path = entry[0]
            opts = entry[1] if len(entry) > 1 else None
        if isinstance(path, str) and path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] == name:
            enabled = opts.get("enabled") if isinstance(opts, dict) else None
            return True, None if enabled is None else bool(enabled)
    return False, None


def plugin_version(path: Path) -> str:
    """PLUGIN_VERSION = "x.y.z" 常量；文件缺失或无常量 → unknown。"""
    try:
        found = re.search(r'PLUGIN_VERSION(?:\s*:\s*[\w.]+)?\s*=\s*["\']([^"\']+)["\']', path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return UNKNOWN
    return found.group(1) if found else UNKNOWN


def format_ts(value) -> str:
    if isinstance(value, bool):
        return UNKNOWN
    if isinstance(value, (int, float)):
        value = value / 1000 if value > 1e11 else value
        try:
            return datetime.fromtimestamp(value).isoformat(timespec="seconds")
        except (OSError, ValueError, OverflowError):
            return UNKNOWN
    return str(value) if value else UNKNOWN


def last_injection(root: Path) -> str:
    """最近注入时间：优先 injected-block-state.json 内的时间字段，否则取该文件 mtime；缺失/不可解析 → unknown。"""
    state_file = root / STATE_FILE
    state = read_json(state_file)
    if not isinstance(state, dict):
        return UNKNOWN
    stamp = next((state[k] for k in STATE_TIME_KEYS if state.get(k) is not None), None)
    if stamp is None:
        try:
            stamp = state_file.stat().st_mtime
        except OSError:
            return UNKNOWN
    return format_ts(stamp)


# ---------------------------------------------------------------- 1. 插件文件
head("🐟 PEtFiSh 安装体检 (verify_install)")
print("─" * 62)
# 运行时由 registry 记录决定：缺省/v1 → .opencode/plugin；v2 → .opencode/petfish-plugins/v2
registry = read_json(O / "installed-packs.json")
RUNTIME = "v2" if isinstance(registry, dict) and registry.get("opencode_runtime") == "v2" else "v1"
# 必需插件：任何安装都应存在（v3.1 起的基线）
REQUIRED_PLUGINS = [
    "companion-gateway.ts",
    "system-prompt-rules.ts",
]
# 话题插件：只随 fish-trail(context) pack 分发，且默认 enabled:false（opt-in）。
# fish-trail-compaction 已封存（随包分发为 .ts.disabled，不再部署），故不列入期望。
OPTIONAL_TOPIC_PLUGINS = [
    "system-prompt-context-inject.ts",
    "topic-context-filter.ts",
]
plugin_dir = (O / "petfish-plugins" / "v2") if RUNTIME == "v2" else (O / "plugin")
if plugin_dir.is_dir():
    present = [p for p in REQUIRED_PLUGINS if plugin_present(plugin_dir, p, RUNTIME)]
    topic_present = [p for p in OPTIONAL_TOPIC_PLUGINS if plugin_present(plugin_dir, p, RUNTIME)]
    known = set(REQUIRED_PLUGINS) | set(OPTIONAL_TOPIC_PLUGINS)
    if RUNTIME == "v2":
        known_bases = {_plugin_basename(p) for p in known}
        extra = [p.name for p in plugin_dir.iterdir() if p.is_dir() and p.name not in known_bases]
    else:
        extra = [p.name for p in plugin_dir.glob("*.ts") if p.name not in known]
    if len(present) == len(REQUIRED_PLUGINS):
        detail = f"{len(present)}/{len(REQUIRED_PLUGINS)} 必需齐"
        if topic_present:
            detail += f"；topic {len(topic_present)}/2（context pack，默认关闭）"
        else:
            detail += "；未装 topic 插件（正常：未装/未启用 context pack）"
        if extra:
            detail += f"（额外: {', '.join(extra)}）"
        record(PASS, "插件文件", detail)
    else:
        missing = [p for p in REQUIRED_PLUGINS if p not in present]
        record(FAIL, "插件文件", f"缺 {', '.join(missing)} — 重跑升级 --force")
else:
    missing_dir = ".opencode/petfish-plugins/v2/ 目录不存在" if RUNTIME == "v2" else ".opencode/plugin/ 目录不存在"
    record(FAIL, "插件文件", missing_dir)
    del REQUIRED_PLUGINS[:]  # 后续插件检查会跳过

# ---------------------------------------------------------------- 2. 插件注册
cfg = read_json(ROOT / "opencode.json")
if RUNTIME == "v2":
    if cfg and isinstance(cfg.get("plugins"), list):
        n = len(cfg["plugins"])
        record(PASS if n >= 2 else FAIL, "插件注册", f"opencode.json \"plugins\" 注册 {n} 项" + ("" if n >= 2 else " — 应≥2（rules+gateway），重跑升级 --force"))
    elif cfg:
        record(FAIL, "插件注册", "opencode.json 无 plugins 数组")
    else:
        record(FAIL, "插件注册", "opencode.json 不存在或不可解析")
elif cfg and isinstance(cfg.get("plugin"), list):
    n = len(cfg["plugin"])
    record(PASS if n >= 2 else FAIL, "插件注册", f"opencode.json 注册 {n} 项" + ("" if n >= 2 else " — 应≥2（rules+gateway），重跑升级 --force"))
elif cfg:
    record(FAIL, "插件注册", "opencode.json 无 plugin 数组")
else:
    record(FAIL, "插件注册", "opencode.json 不存在或不可解析")

# ---------------------------------------------------------------- 2b. 话题注入（装了 context pack 才查）
topic_files = [p for p in OPTIONAL_TOPIC_PLUGINS if plugin_present(plugin_dir, p, RUNTIME)]
ctx_installed = bool(topic_files) or (
    isinstance(registry, dict) and isinstance(registry.get("packs"), dict) and bool(registry["packs"].get("fish-trail"))
)
inject_registered, inject_enabled = plugin_registration(cfg, TOPIC_INJECT, RUNTIME)
if not ctx_installed:
    record(SKIP, "话题注入", "未装 context pack（fish-trail）")
elif not plugin_present(plugin_dir, TOPIC_INJECT, RUNTIME):
    if RUNTIME == "v2":
        record(WARN, "话题注入", f"context pack 已装但缺 {_plugin_basename(TOPIC_INJECT)}/index.ts — 重跑升级 --force 补齐插件文件")
    else:
        record(WARN, "话题注入", f"context pack 已装但缺 {TOPIC_INJECT} — 重跑升级 --force 补齐插件文件")
elif not inject_registered:
    if RUNTIME == "v2":
        record(WARN, "话题注入", f"{_plugin_basename(TOPIC_INJECT)} 未在 opencode.json 的 \"plugins\" 注册（注入关闭）— 在 \"plugins\" 数组加一项: {{\"package\": \"./.opencode/petfish-plugins/v2/{_plugin_basename(TOPIC_INJECT)}\", \"options\": {{\"enabled\": true}}}}")
    else:
        record(WARN, "话题注入", f"{TOPIC_INJECT} 未在 opencode.json 注册（注入关闭）— 在 \"plugin\" 数组加一行: [\".opencode/plugin/{TOPIC_INJECT}\", {{\"enabled\": true}}]")
elif inject_enabled is False:
    if RUNTIME == "v2":
        record(WARN, "话题注入", f"inject enabled:false（注入关闭）— 在 opencode.json 的 \"plugins\" 项里把 {_plugin_basename(TOPIC_INJECT)} 的 \"options.enabled\" 设为 true")
    else:
        record(WARN, "话题注入", f"inject enabled:false（注入关闭）— 在 opencode.json 的 plugin tuple 里把 {TOPIC_INJECT} 的 \"enabled\" 设为 true")
else:
    record(PASS, "话题注入", "inject 开启（enabled=true）" if inject_enabled else "inject 开启（tuple 无 enabled 键=legacy 默认开）")

# ---------------------------------------------------------------- 3. MCP 注册
if cfg and isinstance(cfg.get("mcp"), dict):
    mcps = list(cfg["mcp"].keys())
    has_vault = "skill-vault" in mcps
    detail = f"{', '.join(mcps)}"
    if has_vault:
        record(PASS, "MCP 注册", detail)
    else:
        record(FAIL, "MCP 注册", f"缺 skill-vault（v3.3.0+核心），现有: {detail}")
else:
    record(FAIL, "MCP 注册", "opencode.json 无 mcp 配置")

# ---------------------------------------------------------------- 4. vault 自检
vault_server = O / "mcp" / "skill-vault" / "server.py"
if vault_server.is_file():
    try:
        r = subprocess.run(
            [sys.executable, str(vault_server), "--selftest"],
            capture_output=True, text=True, timeout=60,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        if r.returncode == 0 and "all pass" in (r.stdout or ""):
            record(PASS, "vault 自检", "四工具/去重/白名单/容错 全过")
        else:
            record(FAIL, "vault 自检", ((r.stdout or "") + (r.stderr or "")).strip()[-160:])
    except Exception as exc:
        record(FAIL, "vault 自检", f"执行失败: {exc}")
else:
    record(FAIL, "vault 自检", ".opencode/mcp/skill-vault/server.py 不存在")

# ---------------------------------------------------------------- 5. 网关版本（防陈旧）
gw = plugin_file_path(plugin_dir, "companion-gateway.ts", RUNTIME)
if gw.is_file():
    text = gw.read_text(encoding="utf-8", errors="replace")
    has_domains = "skill-index.json" in text and "domains" in text
    has_vault_blk = "Skill Vault" in text
    has_autosearch = "marketplace_search" in text
    marks = []
    if not has_domains:
        marks.append("domains匹配(缺失=旧版网关!)")
    if not has_vault_blk:
        marks.append("发现块注入")
    if not has_autosearch:
        marks.append("自动搜索提示")
    if marks:
        record(FAIL, "网关版本", f"旧副本，缺: {'; '.join(marks)} — 重跑升级 --force")
    else:
        record(PASS, "网关版本", "domains匹配+发现块+自动搜索（v3.4.x新网关）")
else:
    record(SKIP, "网关版本", "无 companion-gateway.ts（插件检查已FAIL）")

# ---------------------------------------------------------------- 6. 规则文件
rules = O / "agents-rules"
if rules.is_dir():
    companion_md = rules / "petfish-companion.md"
    toolchain_md = rules / "petfish-toolchain.md"
    n_rules = len(list(rules.glob("*.md")))
    gt = companion_md.is_file() and "Gateway Trace" in companion_md.read_text(encoding="utf-8", errors="replace")
    if gt and toolchain_md.is_file():
        record(PASS, "规则文件", f"Gateway Trace ✓ + petfish-toolchain.md 独立 ✓（共{n_rules}个规则文件）")
    else:
        misses = []
        if not gt:
            misses.append("petfish-companion.md 缺 Gateway Trace（L1冲突未修复态!）")
        if not toolchain_md.is_file():
            misses.append("petfish-toolchain.md 不存在（工具链规则未独立）")
        record(FAIL, "规则文件", "; ".join(misses) + " — 重跑升级 --force")
else:
    record(FAIL, "规则文件", ".opencode/agents-rules/ 不存在")

# ---------------------------------------------------------------- 7. 索引质量
idx = read_json(O / "skill-index.json")
if idx and isinstance(idx.get("skills"), list):
    n_skills = len(idx["skills"])
    domains = idx.get("domains") or {}
    attributed = sum(1 for s in idx["skills"] if isinstance(s, dict) and s.get("pack"))
    market = len(((idx.get("available_packs") or {}).get("market")) or [])
    notes = []
    status = PASS
    if n_skills == 0:
        record(FAIL, "索引质量", "0 skills"); idx = None
    else:
        if not domains:
            status = FAIL; notes.append("domains=0（域匹配全灭 — v3.4.1前的安装器）")
        if attributed == 0:
            status = FAIL if domains else WARN
            notes.append("pack归属=0（缺口判定退化）")
        if market == 0:
            if status == PASS: status = WARN
            notes.append("market=0（离线安装或旧索引）")
        record(status, "索引质量", f"{n_skills} skills / {len(domains)} domains / {attributed}归属 / market {market}"
                + ("；" + "；".join(notes) if notes else ""))
else:
    record(FAIL, "索引质量", ".opencode/skill-index.json 缺失或不可解析")

# ---------------------------------------------------------------- 8. pack 版本
reg = read_json(O / "installed-packs.json")
latest = ""
try:
    with urllib.request.urlopen(
        "https://api.github.com/repos/kylecui/petfish.ai/releases/latest", timeout=5
    ) as resp:
        latest = json.loads(resp.read().decode()).get("tag_name", "")
except Exception:
    pass
if reg and isinstance(reg.get("packs"), dict):
    key = ["petfish-companion-skill", "petfish-toolchain-skill", "opencode-course-skills-pack", "fish-trail"]
    vers = {k: (reg["packs"].get(k) or {}).get("version", "未装") for k in key}
    detail = " ".join(f"{k.split('-')[0]}={v}" for k, v in vers.items() if v != "未装")
    note = f"；最新release: {latest}（对照 /petfish upgrade）" if latest else "；（离线，未查最新release）"
    record(PASS, "pack 版本", detail + note)
else:
    record(FAIL, "pack 版本", "installed-packs.json 缺失")

# ---------------------------------------------------------------- 9. 新命令
pf = O / "commands" / "petfish.md"
if pf.is_file():
    t = pf.read_text(encoding="utf-8", errors="replace")
    if "/petfish load" in t or "petfish load" in t:
        record(PASS, "新命令", "/petfish load 已分发（v3.4.0+）")
    else:
        record(WARN, "新命令", "petfish.md 无 load 子命令（v3.4.0前版本）")
else:
    record(SKIP, "新命令", "未装 companion pack")

# ---------------------------------------------------------------- 10. course 能力（装了才查）
cs = O / "skills" / "course-quality-assurance"
if cs.is_dir():
    checks = {
        "outline-constraints": (cs / "references" / "outline-constraints" / "schema.json").is_file(),
        "测评skill": (O / "skills" / "course-assessment-design" / "SKILL.md").is_file(),
        "反馈skill": (O / "skills" / "course-delivery-review" / "SKILL.md").is_file(),
        "教学法参考": (O / "skills" / "course-content-authoring" / "references" / "pedagogy-compact.md").is_file(),
        "/course-slides": (O / "commands" / "course-slides.md").is_file(),
        "交互件参考": (O / "skills" / "course-lab-design" / "references" / "interactive-artifacts.md").is_file(),
    }
    missing = [k for k, v in checks.items() if not v]
    if missing:
        record(FAIL, "course 能力", f"缺: {', '.join(missing)} — course pack < 1.5.0，重跑升级 --force")
    else:
        record(PASS, "course 能力", "约束/测评/反馈/教学法/课件桥/交互件 6/6")
else:
    record(SKIP, "course 能力", "未装 course pack")

# ---------------------------------------------------------------- 汇总
print("─" * 62)
n_pass = sum(1 for s, _, _ in results if s == PASS)
n_fail = sum(1 for s, _, _ in results if s == FAIL)
n_warn = sum(1 for s, _, _ in results if s == WARN)
n_skip = sum(1 for s, _, _ in results if s == SKIP)
for status, name, detail in results:
    print(f"  [{ICONS[status]}{status:^4}] {name:<8} {detail}")
if topic_files or ctx_installed:
    print("  topic 插件状态:")
    print(f"    {'plugin':<34}{'shipped':<10}{'installed':<11}{'enabled':<16}last-inject")
    for name in OPTIONAL_TOPIC_PLUGINS:
        registered, enabled = plugin_registration(cfg, name, RUNTIME)
        state = "unregistered" if not registered else "absent(=ON)" if enabled is None else "true" if enabled else "false"
        last = last_injection(ROOT) if name == TOPIC_INJECT else "-"
        if RUNTIME == "v2":
            shipped_file = ROOT / "packs" / "core" / "fish-trail" / ".opencode" / "plugin" / "v2" / _plugin_basename(name) / "index.ts"
        else:
            shipped_file = ROOT / TOPIC_PACK_PLUGIN_DIR / name
        installed_file = plugin_file_path(plugin_dir, name, RUNTIME)
        print(f"    {name:<34}{plugin_version(shipped_file):<10}"
              f"{plugin_version(installed_file):<11}{state:<16}{last}")
print("─" * 62)
verdict = "安装健康 — 全部新能力就位" if n_fail == 0 else f"{n_fail} 项失败 — 重跑升级: uv run https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py --pack all --force --platform <平台>"
print(f"结果: {n_pass} PASS / {n_warn} WARN / {n_fail} FAIL / {n_skip} SKIP — {verdict}")
print("提示: 升级后需重启AI编码工具，插件/技能在session启动时加载。")
sys.exit(0 if n_fail == 0 else 1)
