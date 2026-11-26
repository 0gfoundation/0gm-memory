// 0gm-msa-memory for OpenCode: saves each session to 0GM-CMSA memory when it goes idle.
//
// It uses the `experimental.idle` session hook, which OpenCode runs when a session finishes its model work and has
// no pending input, just before it goes idle, and waits for. (The `session.idle` event comes too late for
// `opencode run`, whose server stops as the session goes idle.) The hook hands the session ID to
// `0gm-msa-memory hook`, which starts a detached worker: it exports the session with `opencode session export`,
// redacts secrets, buffers it and saves to the wallet once the buffer is big enough. Re-saving a session adds only
// its new messages. Nothing here waits on the network, and a failure never affects OpenCode.
//
// It runs `0gm-msa-memory` if installed (uv tool install / pipx install 0gm-msa-memory), else `uvx 0gm-msa-memory`.
import { spawn } from "node:child_process"

function start(command, args, payload) {
  return new Promise((resolve) => {
    let child
    try {
      child = spawn(command, args, { detached: true, stdio: ["pipe", "ignore", "ignore"] })
    } catch {
      return resolve(false)
    }
    child.once("error", () => resolve(false))
    child.once("spawn", () => {
      child.stdin.end(JSON.stringify(payload))
      child.unref()
      resolve(true)
    })
  })
}

async function save(sessionID, directory) {
  const payload = { hook_event_name: "OpenCodeSessionIdle", opencode_session_id: sessionID, cwd: directory }
  if (await start("0gm-msa-memory", ["hook"], payload)) return
  if (await start("uvx", ["0gm-msa-memory", "hook"], payload)) return
  console.error("0gm-msa-memory: neither 0gm-msa-memory nor uvx is on PATH; install it with: uv tool install 0gm-msa-memory")
}

export default {
  id: "0gm-msa-memory",
  async setup(ctx) {
    const directory = ctx.location?.directory ?? process.cwd()
    await ctx.session.hook("experimental.idle", async (input) => {
      if (input?.sessionID) await save(input.sessionID, directory)
    })
  },
}
