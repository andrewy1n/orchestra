/**
 * orchestra hook adapter for OpenCode.
 *
 * Handoff injection is an optimization, not a correctness requirement: the
 * orchestra skills call `orchestra hook-start` themselves when the handoff
 * was not injected. This plugin makes that automatic on OpenCode.
 *
 * It is optional. Delete this file (or install on a host without plugin
 * support) and the skills still work; `orchestra hook-stop` just
 * runs later or from the skill.
 */

import { spawn } from "node:child_process"
import { Plugin } from "@opencode/plugin"

const EDIT_TIMEOUT_MS = 120_000
const EDIT_KILL_GRACE_MS = 5_000

function runHook(command, cwd) {
  return new Promise((resolve) => {
    const child = spawn("orchestra", [command], {
      cwd,
      stdio: "ignore",
    })
    child.on("error", resolve)
    child.on("close", resolve)
  })
}

function editedFiles(event) {
  if (event.status !== "completed") return []
  let files = []
  if (event.tool === "edit" || event.tool === "write") {
    files = [event.input?.path]
  } else if (event.tool === "patch") {
    const applied = event.result?.output?.applied ?? []
    files = applied.filter((item) => item.type !== "delete").map((item) => item.target)
  }
  return files.filter((file) => typeof file === "string" && file !== "")
}

function runEditHook(cwd, file) {
  return new Promise((resolve) => {
    const child = spawn("orchestra", ["hook-edit", "--opencode"], {
      cwd,
      stdio: ["pipe", "pipe", "ignore"],
    })
    let output = ""
    let timedOut = false
    let killTimer
    const finish = (failure) => {
      clearTimeout(timer)
      clearTimeout(killTimer)
      child.stdout.destroy()
      const text = failure
        ? `orchestra edit checks did not pass: hook-edit ${failure}`
        : output.trim()
      resolve({ text, timedOut })
    }
    const timer = setTimeout(() => {
      timedOut = true
      child.kill("SIGINT")
      killTimer = setTimeout(() => {
        child.kill("SIGKILL")
        finish(`timed out after ${EDIT_TIMEOUT_MS / 1000}s`)
      }, EDIT_KILL_GRACE_MS)
    }, EDIT_TIMEOUT_MS)
    child.stdout.setEncoding("utf8")
    child.stdout.on("data", (chunk) => {
      output += chunk
    })
    child.on("error", (error) => finish(`failed: ${error.message}`))
    child.on("exit", () => {
      if (timedOut) finish(`timed out after ${EDIT_TIMEOUT_MS / 1000}s`)
    })
    child.on("close", (code, signal) => {
      finish(code === 0 ? null : `failed: exit ${signal ?? code}`)
    })
    child.stdin.on("error", () => {})
    child.stdin.end(JSON.stringify({ cwd, file }))
  })
}

function appendText(result, text) {
  const { content, output } = result
  if (typeof content === "string") {
    return { ...result, content: content ? `${content}\n\n${text}` : text }
  }
  const parts = content ? [...content] : []
  if (parts.length === 0 && output !== undefined) {
    parts.push({
      type: "text",
      text: typeof output === "string" ? output : JSON.stringify(output),
    })
  }
  return { ...result, content: [...parts, { type: "text", text }] }
}

async function checkEdit(cwd, event) {
  try {
    const feedback = []
    for (const file of editedFiles(event)) {
      const { text, timedOut } = await runEditHook(cwd, file)
      if (text) feedback.push(text)
      if (timedOut) break
    }
    if (feedback.length > 0) {
      event.result = appendText(event.result, feedback.join("\n\n"))
    }
  } catch (error) {
    console.error("orchestra: edit hook failed", error)
  }
}

export default Plugin.define({
  id: "orchestra-hooks",
  async setup(ctx) {
    const controller = new AbortController()
    let started = false

    void (async () => {
      try {
        for await (const event of ctx.event.subscribe({
          signal: controller.signal,
        })) {
          if (event.type === "session.created" && !started) {
            started = true
            await runHook("hook-start", ctx.location.directory)
            continue
          }
          if (event.type === "session.idle" || event.type === "session.deleted") {
            started = false
            await runHook("hook-stop", ctx.location.directory)
          }
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          console.error("orchestra: hook event stream failed", error)
        }
      }
    })()

    await ctx.tool.hook("execute.after", (event) =>
      checkEdit(ctx.location.directory, event),
    )

    return () => controller.abort()
  },
})
