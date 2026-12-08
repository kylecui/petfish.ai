/** Runtime heartbeat. */

import { mkdir, writeFile } from "node:fs/promises"
import { join } from "node:path"

export interface HeartbeatInput {
  runtime: "v1" | "v2"
  adapters: string[]
  version?: string
}

export interface HeartbeatDocument {
  ts: string
  runtime: "v1" | "v2"
  adapters: string[]
  pid: number
  version?: string
}

export async function writeHeartbeat(cwd: string, info: HeartbeatInput): Promise<void> {
  try {
    const directory = join(cwd, ".petfish", "gateway")
    await mkdir(directory, { recursive: true })
    const payload: HeartbeatDocument = {
      ts: new Date().toISOString(),
      runtime: info.runtime,
      adapters: [...info.adapters],
      pid: process.pid,
    }
    if (info.version) payload.version = info.version
    await writeFile(join(directory, "heartbeat.json"), JSON.stringify(payload, null, 2), "utf-8")
  } catch {
    // Heartbeat is observability only; never break initialization or chat.
  }
}
