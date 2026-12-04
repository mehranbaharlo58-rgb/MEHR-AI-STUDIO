# Local Agent Runtime

The ten specialist roles are registered workstreams. They become executable only when the MCP server can reach an operational local model.

## 1. Runtime requirements

- Run an OpenAI-compatible local inference server such as Ollama on the same host as the MEHR AI STUDIO MCP process.
- Keep the local API bound to loopback (127.0.0.1 or localhost).
- The local model must support text chat completions.
- Do not expose the Ollama port publicly. The local connector deliberately accepts only loopback HTTP for local runtimes.

If MEHR AI STUDIO runs on a remote cloud host, 127.0.0.1 refers to that host, not the user's laptop. A local model on a laptop is not reachable from a remote MCP server through localhost.

## 2. Register a local model

Call the existing MCP tool register_ai_model with a record like this (replace the model name with one installed locally):

```json
{
  "id": "ollama-local-llama",
  "name": "Ollama Local Llama",
  "provider": "Ollama Local",
  "category": "language",
  "capabilities": ["text-generation", "reasoning"],
  "task_tags": ["coding", "research", "analysis", "agents", "summarization"],
  "input_modalities": ["text"],
  "output_modalities": ["text"],
  "access_mode": "local_runtime",
  "availability": "local",
  "status": "configured",
  "model_id": "llama3.2",
  "endpoint": "http://127.0.0.1:11434/v1",
  "auth_required": false,
  "max_concurrency": 1
}
```

The model must already be downloaded and the local inference server must be running. Registration records configuration; it does not prove that inference works.

## 3. Execute a wave

1. Call list_project_agents to inspect the ten specialist scopes.
2. Call plan_project_agent_tasks to inspect the ten task assignments.
3. For one wave, call execute_project_agent_wave with a goal, a wave number from 1 to 3, optional context, and confirm_local_execution=true.
4. To run the complete sequence automatically, call run_project_agent_team with a goal, optional context, and confirm_local_execution=true. It runs waves 1–3 in order, passes bounded model-generated summaries to later waves, and stops if a wave fails.

The execution tool filters to operational local_runtime models with local/free availability. It builds adapters with empty hosted-provider defaults, so it cannot use the hosted API key or hosted fallback endpoint. It runs at most three workstreams concurrently, rotates first-choice local models across specialist tasks, and applies request timeouts and per-task failure isolation.

## 4. Wave sequence

- Wave 1: Product, Architecture, QA/release baseline (A1, A2, A10).
- Wave 2: OSS research, provider registry, realtime, media, security, construction, and UX (A3–A9 excluding A1/A2/A10).
- Wave 3: Architecture integration and QA re-check (A2, A10).

The full-team tool passes bounded summaries from earlier waves as context to later waves. It does not silently merge or execute code changes produced by model output. Human review remains required before changing source files, spending money, or deploying.

## 5. Verification boundary

CI verifies the code and tests, not the availability of the user's local Ollama process. A successful live smoke test requires the MCP server and local inference endpoint to be running on the same host and a local model to be registered and reachable.


## 6. Run history and recovery

The full-team tool now persists each run in the same local SQLite database used by MEHR AI STUDIO.

- `run_project_agent_team` returns a `run_id` when persistence is enabled.
- `read_project_agent_run` reads one run and its checkpoint state.
- `list_project_agent_runs` lists recent runs for the local tenant.
- If a run becomes `blocked`, call `resume_project_agent_team` with that `run_id` and `confirm_local_execution=true`. The store atomically claims the blocked run so a second caller cannot resume it concurrently.
- Recovery starts from the last fully completed wave. The blocked wave is retried as a whole; successful tasks from a partially failed wave can therefore be repeated as local inference.
- While a wave is executing, the runtime renews the persisted lease every 60 seconds. If the lease can no longer be renewed, the wave is cancelled and the run is blocked for recovery.
- A process interruption that leaves a run in `running` state can be reclaimed by `resume_project_agent_team` only after its persisted `updated_at` is at least 30 minutes old. A recently updated running run is not reclaimed, reducing the risk of stealing work from a live worker.
- Stale-run recovery is an explicit resume action; it is not a background watchdog. Do not manually edit the SQLite database to change run status.

Run history is tenant-scoped. The current MCP server uses the existing local single-user default tenant; this is not, by itself, a production multi-tenant authentication boundary.
