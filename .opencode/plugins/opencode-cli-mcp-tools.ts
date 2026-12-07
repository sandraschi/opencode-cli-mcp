import { Plugin } from "@opencode/plugin"

const API = "http://127.0.0.1:10951/api"

async function fetchJson<T>(path: string, signal?: AbortSignal): Promise<{ ok: true; data: T } | { ok: false; error: string }> {
  try {
    const resp = await fetch(`${API}${path}`, { signal })
    if (!resp.ok) {
      return { ok: false, error: `HTTP ${resp.status} from ${API}${path}` }
    }
    const body = (await resp.json()) as { success?: boolean; data: T }
    return { ok: true, data: body.data }
  } catch (err: any) {
    return {
      ok: false,
      error: `opencode-cli-mcp API (${API}) is not reachable: ${err?.message || err}`,
    }
  }
}

export default Plugin.define({
  id: "opencode-cli-mcp-tools",
  async setup(ctx) {
    const reg = await ctx.tool.transform((tools) => {
      // 1. fleet_status
      tools.add({
        name: "fleet_status",
        description: "Check which MCP fleet servers are currently running on localhost",
        input: {
          type: "object",
          properties: {
            filter: { type: "string", description: "Optional substring filter for app names" },
            aliveOnly: { type: "boolean", description: "Show only running servers (default true)" },
          },
          additionalProperties: false,
        },
        async execute(raw, context) {
          const args = (raw || {}) as { filter?: string; aliveOnly?: boolean }
          const aliveOnly = args.aliveOnly ?? true
          const res = await fetchJson<{
            apps: Array<{ port: number; name: string; alive: boolean; label: string }>
          }>("/fleet", context.signal)
          if (!res.ok) return { content: res.error }
          let apps = res.data?.apps || []
          if (aliveOnly) apps = apps.filter((a) => a.alive)
          if (args.filter) {
            const needle = args.filter.toLowerCase()
            apps = apps.filter((a) => a.name.toLowerCase().includes(needle))
          }
          if (apps.length === 0) return { content: "No matching fleet apps found." }
          return {
            content: apps
              .map((a) => `${a.alive ? "[ok]" : "[down]"} ${a.name} :${a.port}${a.label ? ` (${a.label})` : ""}`)
              .join("\n"),
          }
        },
      })

      // 2. fleet_launch
      tools.add({
        name: "fleet_launch",
        description: "Check or launch a fleet application by port number",
        input: {
          type: "object",
          properties: {
            port: { type: "number", description: "Port number of the fleet app to check/launch" },
          },
          required: ["port"],
          additionalProperties: false,
        },
        async execute(raw, context) {
          const args = raw as { port: number }
          const res = await fetchJson<{
            apps: Array<{ port: number; name: string; alive: boolean; label: string }>
          }>("/fleet", context.signal)
          if (!res.ok) return { content: res.error }
          const app = (res.data?.apps || []).find((a) => a.port === args.port)
          if (!app) return { content: `No app found on port ${args.port}` }
          if (app.alive) return { content: `${app.name} is already running on port ${args.port}` }
          return {
            content: `${app.name} on port ${args.port} is offline. Launch it from the fleet dashboard or start script.`,
          }
        },
      })

      // 3. providers
      tools.add({
        name: "providers",
        description: "List configured LLM providers and check opencode server health",
        input: { type: "object", properties: {}, additionalProperties: false },
        async execute(_raw, context) {
          const res = await fetchJson<{
            health?: { status: string }
            sessions?: number
            config?: { providers?: Record<string, unknown> }
          }>("/opencode/status", context.signal)
          if (!res.ok) return { content: "opencode serve / opencode-cli-mcp is not running." }
          const parts: string[] = []
          if (res.data?.health) parts.push(`Server: ${res.data.health.status}`)
          if (res.data?.sessions !== undefined) parts.push(`Active sessions: ${res.data.sessions}`)
          if (res.data?.config?.providers) {
            const provs = Object.keys(res.data.config.providers)
            if (provs.length) parts.push(`Providers: ${provs.join(", ")}`)
          }
          return { content: parts.join("\n") || "Server reachable but no details available." }
        },
      })

      // 4. runs_list
      tools.add({
        name: "runs_list",
        description: "List recent agent runs dispatched by the MCP server",
        input: {
          type: "object",
          properties: {
            limit: { type: "number", description: "Max runs to return (default 10)" },
          },
          additionalProperties: false,
        },
        async execute(raw, context) {
          const args = (raw || {}) as { limit?: number }
          const limit = args.limit ?? 10
          const res = await fetchJson<{
            runs: Array<{
              job_id: string
              prompt: string
              status: string
              exit_code: number | null
              created_at: number
            }>
          }>("/runs", context.signal)
          if (!res.ok) return { content: res.error }
          if (!res.data?.runs?.length) return { content: "No agent runs found." }
          const limited = res.data.runs.slice(0, limit)
          return {
            content: limited
              .map((r) => {
                const ts = new Date(r.created_at * 1000).toISOString().slice(0, 19)
                return `[${r.status}] ${r.job_id} - "${r.prompt.slice(0, 60)}" ${r.exit_code !== null ? `(exit ${r.exit_code})` : ""} ${ts}`
              })
              .join("\n"),
          }
        },
      })

      // 5. runs_status
      tools.add({
        name: "runs_status",
        description: "Get status of a specific agent run by job ID",
        input: {
          type: "object",
          properties: {
            jobId: { type: "string", description: "The job ID to check" },
          },
          required: ["jobId"],
          additionalProperties: false,
        },
        async execute(raw, context) {
          const args = raw as { jobId: string }
          const res = await fetchJson<{
            run: {
              job_id: string
              prompt: string
              status: string
              stdout: string
              stderr: string
              exit_code: number | null
              created_at: number
              completed_at: number | null
            }
          }>(`/runs/${encodeURIComponent(args.jobId)}`, context.signal)
          if (!res.ok) return { content: `Run '${args.jobId}' not found (${res.error}).` }
          const r = res.data.run
          const ts = new Date(r.created_at * 1000).toISOString().slice(0, 19)
          let out = `Run ${r.job_id}: ${r.status}\nPrompt: "${r.prompt}"\nStarted: ${ts}`
          if (r.completed_at) out += `\nCompleted: ${new Date(r.completed_at * 1000).toISOString().slice(0, 19)}`
          if (r.exit_code !== null) out += `\nExit code: ${r.exit_code}`
          if (r.stdout) out += `\n\nOutput:\n${r.stdout.slice(0, 2000)}`
          if (r.stderr) out += `\n\nStderr:\n${r.stderr.slice(0, 1000)}`
          return { content: out }
        },
      })

      // 6. sessions_list
      tools.add({
        name: "sessions_list",
        description: "List all active and recent opencode sessions",
        input: { type: "object", properties: {}, additionalProperties: false },
        async execute(_raw, context) {
          const res = await fetchJson<{
            sessions: Array<{ id: string; title?: string; created_at?: string }>
          }>("/opencode/sessions", context.signal)
          if (!res.ok) return { content: res.error }
          if (!res.data?.sessions?.length) return { content: "No sessions found." }
          return {
            content: res.data.sessions
              .map((s) => `- ${s.id} ${s.title ? `"${s.title}"` : ""}`)
              .join("\n"),
          }
        },
      })

      // 7. sessions_diff
      tools.add({
        name: "sessions_diff",
        description: "Show files created, modified, and deleted in an opencode session",
        input: {
          type: "object",
          properties: {
            sessionId: { type: "string", description: "The session ID to diff" },
          },
          required: ["sessionId"],
          additionalProperties: false,
        },
        async execute(raw, context) {
          const args = raw as { sessionId: string }
          const res = await fetchJson<{ diff: Record<string, string[]> }>(
            `/opencode/sessions/${encodeURIComponent(args.sessionId)}/diff`,
            context.signal,
          )
          if (!res.ok) return { content: `Session ${args.sessionId} not found (${res.error}).` }
          const d = res.data?.diff || {}
          const parts: string[] = []
          if (d.created?.length) parts.push("Created:\n" + d.created.map((f) => `  + ${f}`).join("\n"))
          if (d.modified?.length) parts.push("Modified:\n" + d.modified.map((f) => `  ~ ${f}`).join("\n"))
          if (d.deleted?.length) parts.push("Deleted:\n" + d.deleted.map((f) => `  - ${f}`).join("\n"))
          return { content: parts.join("\n\n") || "No file changes in this session." }
        },
      })

      // 8. sessions_files
      tools.add({
        name: "sessions_files",
        description: "List all files touched (read, created, modified) in an opencode session",
        input: {
          type: "object",
          properties: {
            sessionId: { type: "string", description: "The session ID to inspect" },
          },
          required: ["sessionId"],
          additionalProperties: false,
        },
        async execute(raw, context) {
          const args = raw as { sessionId: string }
          const res = await fetchJson<{ files: Array<{ path: string; change_type?: string }> }>(
            `/opencode/sessions/${encodeURIComponent(args.sessionId)}/files`,
            context.signal,
          )
          if (!res.ok) return { content: `Session ${args.sessionId} not found (${res.error}).` }
          if (!res.data?.files?.length) return { content: "No files touched in this session." }
          return {
            content: res.data.files.map((f) => `  ${f.change_type ?? "?"} ${f.path}`).join("\n"),
          }
        },
      })

      // 9. system
      tools.add({
        name: "system",
        description: "Get system resource information: CPU usage, memory, GPU name, platform",
        input: { type: "object", properties: {}, additionalProperties: false },
        async execute(_raw, context) {
          const res = await fetchJson<{
            cpu: number
            memory: { total: number; used: number; percent: number }
            platform: string
            gpu: string
          }>("/system", context.signal)
          if (!res.ok) return { content: res.error }
          const d = res.data
          const fmt = (bytes: number) =>
            bytes > 1073741824 ? `${(bytes / 1073741824).toFixed(1)} GB` : `${(bytes / 1048576).toFixed(0)} MB`
          return {
            content: [
              `Platform: ${d.platform}`,
              `CPU: ${d.cpu}%`,
              `Memory: ${fmt(d.memory.used)} / ${fmt(d.memory.total)} (${d.memory.percent}%)`,
              `GPU: ${d.gpu}`,
            ].join("\n"),
          }
        },
      })

      // 10. tools
      tools.add({
        name: "tools",
        description:
          "List all MCP tools available in the opencode-cli-mcp server. Use this to discover what capabilities the MCP server exposes.",
        input: {
          type: "object",
          properties: {
            search: {
              type: "string",
              description: "Optional substring filter to find specific tools by name or description",
            },
          },
          additionalProperties: false,
        },
        async execute(raw, context) {
          const args = (raw || {}) as { search?: string }
          const res = await fetchJson<{ tools: Array<{ name: string; description: string }> }>(
            "/tools",
            context.signal,
          )
          if (!res.ok) return { content: res.error }
          let list = res.data?.tools || []
          if (args.search) {
            list = list.filter(
              (t) => t.name.includes(args.search!) || t.description.includes(args.search!),
            )
          }
          return { content: list.map((t) => `- \`${t.name}\` - ${t.description}`).join("\n") }
        },
      })
    })

    return async () => {
      await reg.dispose()
    }
  },
})
