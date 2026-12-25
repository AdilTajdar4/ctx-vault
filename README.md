# ctx-vault

A loopback Python proxy for long coding conversations. Keep full request history in SQLite and send a smaller context window to your model. MIT licensed, Python 3.10+, zero required runtime dependencies.

**53.50% fewer local input tokens** on the included 24-request replay. Savings depend on how often you resend files and logs.

## Start

From this checkout, in a virtual environment:

```sh
python -m pip install '.[tokens]'
ctx-vault --rate 1.00
```

Open [the dashboard](http://127.0.0.1:8787/stats.html) or run `curl http://127.0.0.1:8787/stats`. The HTML view refreshes every five seconds. JSON is also available at `/stats.json`.

The tokens extra uses tiktoken and downloads its vocabulary on first use. For a fully offline local engine, install with `pip install .` and run `ctx-vault --mode bytes`. Byte mode reports bytes and leaves cost null. Auto mode chooses tokens when tiktoken is installed.

```sh
curl http://127.0.0.1:8787/v1/chat/completions \
  -H "Authorization: Bearer $OPENAI_API_KEY" \
  -H 'Content-Type: application/json' -H 'X-Ctx-Session: review' \
  -d '{"model":"gpt-4o","messages":[{"role":"user","content":"Explain SQLite WAL in one sentence."}]}'
```

This sends a real, potentially billable request. Clients keep their own keys. The proxy forwards credentials to the configured upstream.

## How it works

```mermaid
flowchart LR
    A[IDE or API client] --> B[Loopback proxy]
    B -->|Full request| C[(SQLite vault)]
    B --> D[Recent turns + relevant history + excerpts]
    D --> E[Collapse repeated code and tool output]
    E --> F[Stable tools and cache breakpoints]
    F --> G[Provider API]
    G -->|JSON or SSE| B
    B -->|Reply and counts| C
    C --> H[Live stats]
```

- **Storage.** Each string and Markdown fence is addressed by SHA-256. A snapshot links the original JSON structure to shared blobs. Successful responses are stored as raw bytes, including SSE frames.
- **Selection.** Send full history each time. The default window keeps three recent user turns and up to two older turns ranked by shared terms with the latest prompt. Tool exchanges travel with their initiating turn. Leading system and developer instructions stay first. A rolling digest quotes up to eight recently omitted questions and answers in a synthetic exchange. Tune with `--recent 5 --k 3`.
- **Repetition.** Older copies of identical fenced blocks or tool strings of at least 512 characters become short references to a later copy. The active exchange stays intact. Compression is lossy. Keep critical constraints in system instructions and check model output against the original files.
- **Caching.** Named tools have deterministic ordering. [Anthropic](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) gets ephemeral breakpoints on eligible system or tool prefixes and preceding text unless cache directives already exist. [OpenAI](https://developers.openai.com/api/docs/guides/prompt-caching) and compatible APIs keep static instructions ahead of changing history. Cache eligibility and hits depend on the provider. Breakpoints can increase short requests.

## Connect a client

Use the same machine and network namespace as the proxy. Start with one upstream configuration per port.

| Client | Setup |
| --- | --- |
| [Claude Code](https://code.claude.com/docs/en/llm-gateway-rollout) | Run `ANTHROPIC_BASE_URL=http://127.0.0.1:8787 claude` with API-key authentication. |
| [Codex](https://developers.openai.com/codex/config-reference/) | Merge [codex.toml](examples/codex.toml) into `~/.codex/config.toml`, export `OPENAI_API_KEY` and restart. Uses HTTP Responses. Requests with `previous_response_id` skip history compression. |
| VS Code | Merge [vscode.json](examples/vscode.json) into workspace settings and open a new terminal. Environment settings apply to terminal clients. |
| [Continue](https://docs.continue.dev/customize/model-providers/top-level/openai) | Merge [continue.yaml](examples/continue.yaml) into `~/.continue/config.yaml` and set the local `OPENAI_API_KEY` secret. |
| Cursor | Use Continue in Cursor or a terminal client. For builds that support local OpenAI base URL overrides, use `http://127.0.0.1:8787/v1`. Remote relays cannot reach loopback. |
| [Open WebUI](https://docs.openwebui.com/getting-started/quick-start/connect-a-provider/starting-with-openai/) | Under Admin Settings → Connections, add an OpenAI connection with that same URL and key. Use a host-native install or host networking. |
| Chrome | At `chrome://extensions` enable Developer mode → Load unpacked → select [examples/chrome](examples/chrome). Click to open stats. The extension has no access to your chats. Use Open WebUI for browser chat. |

For [Gemini](https://ai.google.dev/gemini-api/docs/openai), run the following and use an OpenAI Chat client with a Gemini model ID and Gemini API key on port 8788.

```sh
ctx-vault --port 8788 --openai https://generativelanguage.googleapis.com/v1beta/openai
```

For another compatible service, supply its API root including the version path, e.g. `--openai http://127.0.0.1:11434/v1`. Override the Claude root with `--anthropic`. Supported routes are POST `/v1/chat/completions`, `/v1/responses`, `/v1/messages` and GET `/v1/models` (OpenAI upstream). Use JSON requests with Content-Length up to 32 MiB. WebSockets, compressed requests, native Gemini endpoints and provider-specific auxiliary routes are outside scope.

## Reproduce the benchmark

```sh
python -m pip install -e '.[test]'
pytest -q
python -m tests.test_benchmark
```

| Workload | Before | After | Saved |
| --- | ---: | ---: | ---: |
| 12 coding turns, 24 cumulative prompts | 563,074 | 261,825 | 301,249 (53.5008%) |

[The replay](tests/test_benchmark.py) uses scripted questions and answers, real source from three modules in this checkout, and numbered file contents as tool results. Each turn sends history before and after the tool runs. Source edits change the counts. The tests use real SQLite files and local HTTP sockets. No provider keys are required.

Counts are exact **o200k_base tokens in compact UTF-8 JSON** before and after transformation. Provider chat templates, image processing, billing tokenizers and caching can yield different totals. The dashboard aggregates completed HTTP 2xx replies by unit. Savings equal the count difference divided by original count. Estimated USD uses the difference times `--rate` per million input tokens (default $1), excluding output charges and cache pricing. This benchmark measures prompt size only.

## Local data

The default database is `~/.ctx-vault/history.sqlite`. Set `--db PATH` for project isolation. Use a stable `X-Ctx-Session` header to group snapshots, or reuse the generated response header. Session IDs group archives only. Requests never silently import history from another call.

```python
from ctx_vault.vault import Vault
from ctx_vault.engine import optimize

history = Vault("~/.ctx-vault/history.sqlite").load("review")
request, raw_reply = history[-1]
preview = optimize(request, recent=3, k=2)
```

Use on a trusted single-user machine. The listener binds to 127.0.0.1 and has no local authentication. Never expose it publicly. Headers are excluded from snapshots, but prompts, replies and embedded secrets persist in plaintext, including requests whose upstream call failed. Protect the database directory and backups. Retention is indefinite. To purge, stop all instances and remove the database and its adjacent WAL and SHM files.
