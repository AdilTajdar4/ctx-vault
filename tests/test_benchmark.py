"""Replay growing histories with real source and numbered source listings."""

from pathlib import Path

from ctx_vault.engine import meter, optimize
from ctx_vault.vault import encode


def benchmark():
    _, count = meter("tokens")
    messages = [
        {
            "role": "system",
            "content": "Review the local Python proxy. Preserve public interfaces.",
        }
    ]
    before = after = 0
    tasks = [
        (
            "vault",
            "How are identical files stored?",
            "The manifest uses SHA-256 references.",
        ),
        ("engine", "Explain relevance scoring.", "It counts matching unique terms."),
        (
            "proxy",
            "Where is the upstream selected?",
            "The request path selects a configured base URL.",
        ),
        (
            "vault",
            "Check transaction boundaries.",
            "The connection context commits each snapshot atomically.",
        ),
        (
            "engine",
            "Can history split a tool call?",
            "Grouping starts at ordinary user messages.",
        ),
        (
            "proxy",
            "Review streaming response handling.",
            "read1 forwards chunks as they arrive.",
        ),
        (
            "vault",
            "Trace session restoration.",
            "load expands manifest references in insertion order.",
        ),
        (
            "engine",
            "Check Anthropic breakpoints.",
            "Existing cache directives take precedence.",
        ),
        (
            "proxy",
            "Inspect request size limits.",
            "The handler checks Content-Length before reading.",
        ),
        (
            "vault",
            "Explain the metrics table.",
            "Each completed request records two counts and a cost delta.",
        ),
        (
            "engine",
            "Check retention of system instructions.",
            "Leading system and developer messages stay in place.",
        ),
        ("proxy", "How can I inspect savings?", "Open the HTML stats endpoint."),
    ]
    for i, (module, question, answer) in enumerate(tasks):
        path = Path(__file__).resolve().parents[1] / "ctx_vault" / f"{module}.py"
        source = path.read_text()
        messages.append(
            {
                "role": "user",
                "content": f"{question}\n{path.name}\n```python\n{source}```",
            }
        )
        for _ in range(2):
            body = {
                "model": "gpt-4o",
                "messages": messages,
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "parameters": {
                                "type": "object",
                                "properties": {"path": {"type": "string"}},
                            },
                        },
                    }
                ],
            }
            before += count(encode(body))
            after += count(encode(optimize(body)))
            if _ == 0:
                messages.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": str(i),
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": encode({"path": path.name}).decode(),
                                },
                            }
                        ],
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(i),
                        "content": "\n".join(
                            f"{n:4} {line}"
                            for n, line in enumerate(source.splitlines(), 1)
                        ),
                    }
                )
        messages.append({"role": "assistant", "content": answer})
    return before, after, 100 * (before - after) / before


def test_benchmark():
    assert benchmark()[2] > 30


if __name__ == "__main__":
    print(benchmark())
