// Tests for the role-scoped orchestrator policy module.
// Run with a Node that supports type stripping, e.g.:
//   node --experimental-strip-types --test lib/plugin/lib/policy.test.ts
// (Node >= 22.6; the machine default `node` is v20, so a newer installed Node is used.)
import { test } from "node:test"
import assert from "node:assert/strict"

import {
  isMutatingBash,
  isAllowedMetaPath,
  checkPolicy,
  DEFAULT_MAX_ORCHESTRATOR_READS,
} from "./policy.ts"

test("isMutatingBash: redirect write commands are flagged", () => {
  const flagged = [
    "cmd > file",
    "cmd >> file",
    "2>file",
    "echo hi>out",
    "ls >out.txt",
  ]
  for (const cmd of flagged) {
    assert.equal(isMutatingBash(cmd), true, `expected flagged: ${JSON.stringify(cmd)}`)
  }
})

test("isMutatingBash: arrows, tags, fd-dup and comparisons are NOT flagged", () => {
  const notFlagged = [
    'Write-Output ("{0} -> {1}" -f $a, $b)',
    '"a => b"',
    "<pf-gov-compatible/>",
    "1>&2",
    "x >= y",
  ]
  for (const cmd of notFlagged) {
    assert.equal(isMutatingBash(cmd), false, `expected NOT flagged: ${JSON.stringify(cmd)}`)
  }
})

test("isAllowedMetaPath: relative paths", () => {
  assert.equal(isAllowedMetaPath(".petfish/x"), true)
  assert.equal(isAllowedMetaPath("lib/x.ts"), false)
})

test("isAllowedMetaPath: absolute paths are root-stripped before whitelist check", () => {
  assert.equal(isAllowedMetaPath("D:/proj/.petfish/x", "D:/proj"), true)
  assert.equal(isAllowedMetaPath("D:/proj/lib/x.ts", "D:/proj"), false)
})

test("isAllowedMetaPath: backslashes are normalized to forward slashes", () => {
  assert.equal(isAllowedMetaPath("D:\\proj\\.sisyphus\\plan.md", "D:/proj"), true)
})

test("checkPolicy: non-orchestrator is never scoped (write allowed)", () => {
  const result = checkPolicy("explore", "write", { filePath: "lib/x.ts" })
  assert.equal(result.allowed, true)
  assert.equal(result.reason, "non-orchestrator role")
})

test("checkPolicy: orchestrator write to a non-meta path is blocked", () => {
  const result = checkPolicy("sisyphus", "write", { filePath: "lib/x.ts" })
  assert.equal(result.allowed, false)
})

test("checkPolicy: orchestrator write to a meta path with projectRoot is allowed", () => {
  const result = checkPolicy(
    "sisyphus",
    "write",
    { filePath: "D:/proj/.sisyphus/plan.md" },
    { projectRoot: "D:/proj" },
  )
  assert.equal(result.allowed, true)
})

test("checkPolicy: orchestrator read budget allows reads 1..N and blocks read N+1", () => {
  const maxOrchestratorReads = 4
  // The i-th read is performed when (i - 1) reads are already used.
  for (let i = 1; i <= maxOrchestratorReads; i++) {
    const result = checkPolicy(
      "sisyphus",
      "read",
      { filePath: "lib/x.ts" },
      { maxOrchestratorReads, readCount: i - 1 },
    )
    assert.equal(result.allowed, true, `read #${i} should be allowed`)
  }
  const overflow = checkPolicy(
    "sisyphus",
    "read",
    { filePath: "lib/x.ts" },
    { maxOrchestratorReads, readCount: maxOrchestratorReads },
  )
  assert.equal(overflow.allowed, false, `read #${maxOrchestratorReads + 1} should be blocked`)
})

test("checkPolicy: the read budget honours the passed maxOrchestratorReads", () => {
  const maxOrchestratorReads = 2
  assert.equal(
    checkPolicy("atlas", "read", {}, { maxOrchestratorReads, readCount: maxOrchestratorReads - 1 }).allowed,
    true,
  )
  assert.equal(
    checkPolicy("atlas", "read", {}, { maxOrchestratorReads, readCount: maxOrchestratorReads }).allowed,
    false,
  )
})

test("checkPolicy: read budget defaults to DEFAULT_MAX_ORCHESTRATOR_READS", () => {
  assert.equal(DEFAULT_MAX_ORCHESTRATOR_READS, 4)
  assert.equal(
    checkPolicy("sisyphus", "read", {}, { readCount: DEFAULT_MAX_ORCHESTRATOR_READS - 1 }).allowed,
    true,
  )
  assert.equal(
    checkPolicy("sisyphus", "read", {}, { readCount: DEFAULT_MAX_ORCHESTRATOR_READS }).allowed,
    false,
  )
})

test("checkPolicy: orchestrator mutating bash is blocked, git status is allowed", () => {
  const blocked = checkPolicy("sisyphus", "bash", { command: "rm -rf build" })
  assert.equal(blocked.allowed, false)

  const allowed = checkPolicy("sisyphus", "bash", { command: "git status" })
  assert.equal(allowed.allowed, true)
})

test("isMutatingBash: git subcommand table (read-only merge-base is not 'merge')", () => {
  const flagged = [
    "git commit -m x",
    "git push origin dev",
    "git merge feature",
    "git checkout dev",
    "git reset --hard",
    "git add -A",
  ]
  for (const cmd of flagged) {
    assert.equal(isMutatingBash(cmd), true, `expected flagged: ${JSON.stringify(cmd)}`)
  }
  const notFlagged = [
    "git merge-base --is-ancestor A B",
    "git log --oneline",
    "git status --short",
    "git fetch --all",
    "git diff --stat",
    "git describe --tags",
    "git for-each-ref refs/tags",
    "git show HEAD:file",
    "git rev-list --count HEAD",
  ]
  for (const cmd of notFlagged) {
    assert.equal(isMutatingBash(cmd), false, `expected NOT flagged: ${JSON.stringify(cmd)}`)
  }
})

test("isAllowedMetaPath: root-strip is case-insensitive on Windows only", () => {
  // On Windows the root prefix comparison ignores case; on a case-sensitive
  // filesystem (Linux) a different-case directory is a different directory.
  // The `win32`-true branch runs on this Windows machine; the Linux expectation
  // (win32 === false) is exercised by the Linux CI job / container run.
  const win32 = process.platform === "win32"
  assert.equal(isAllowedMetaPath("/home/u/proj/.petfish/x", "/home/u/proj"), true)
  assert.equal(isAllowedMetaPath("/home/u/PROJ/.petfish/x", "/home/u/proj"), win32)
  assert.equal(isAllowedMetaPath("D:/proj/.sisyphus/p.md", "d:/proj"), win32)
})
