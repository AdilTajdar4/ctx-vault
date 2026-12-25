import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

from ctx_vault.engine import meter, optimize, window
from ctx_vault.vault import Vault


def test_persistence(tmp_path):
    path = tmp_path / "db"
    vault = Vault(path)
    fence = '```py\nprint("世界")\n```'
    output = "log line\n" * 500
    items = [
        {"content": str(i) + fence, "tool": output, "nested": [1, None, True, {}, ""]}
        for i in range(4)
    ]
    for item in items:
        vault.save("a", item)
    vault.save("b", items[0])
    assert Vault(path).load("a") == [(x, None) for x in items]
    with vault.connect() as db:
        for s in (fence, output):
            assert db.execute(
                "SELECT data FROM blobs WHERE hash=?",
                (hashlib.sha256(s.encode()).hexdigest(),),
            ).fetchall() == [(s.encode(),)]


def test_writers(tmp_path):
    v = Vault(tmp_path / "db")
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda i: v.save("s", {"i": i}), range(32)))
    assert sorted(x["i"] for x, _ in v.load("s")) == list(range(32))


def test_cache():
    body = {
        "system": "Static",
        "messages": [
            {"role": "assistant", "content": "Earlier"},
            {"role": "user", "content": "Now"},
        ],
    }
    result = optimize(body, True)
    for block in (result["system"][0], result["messages"][0]["content"][0]):
        assert block["cache_control"] == {"type": "ephemeral"}
    assert optimize(result, True) == result
    assert body["system"] == "Static"
    assert optimize(body) == body
    body["cache_control"] = {"type": "ephemeral"}
    assert optimize(body, True) == body


def test_tools():
    body = {"tools": [{"name": "z"}, {"name": "a"}], "messages": []}
    assert optimize(body, True)["tools"] == [
        {"name": "a"},
        {"name": "z", "cache_control": {"type": "ephemeral"}},
    ]
    assert optimize(body)["tools"][0]["name"] == "a"


def test_retrieval():
    prefix = [{"role": "developer", "content": "policy"}]
    pair = [
        {"role": "user", "content": "sqlite checkpoint"},
        {"role": "assistant", "tool_calls": [{"id": "call"}]},
        {"role": "tool", "content": "result", "tool_call_id": "call"},
    ]
    latest = {"role": "user", "content": "checkpoint"}
    messages = (
        prefix
        + pair
        + [{"role": "user", "content": "filler " * 200} for _ in range(15)]
        + [latest]
    )
    result = window(messages, 1, 1)
    assert result[0] == prefix[0] and result[-4:] == pair + [latest]
    assert "omitted turns" in result[1]["content"]
    assert window(messages + prefix, 1, 1) == messages + prefix
    with pytest.raises(ValueError):
        window(messages, 0)


def test_anthropic_results():
    tail = [
        {"role": "user", "content": "new"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "a"}]},
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "a", "content": "data"}],
        },
    ]
    assert window([{"role": "user", "content": "x" * 500}] + tail, 1, 0)[-3:] == tail
    assert meter("bytes")[1]("λ".encode()) == 2


def test_repeated_retained_blocks():
    code = "```py\n" + "print(1)\n" * 100 + "```"
    output = "trace\n" * 300
    pair = [
        {"role": "user", "content": "inspect " + code},
        {"role": "tool", "content": output},
    ]
    result = optimize({"messages": pair + [{**m} for m in pair]})["messages"]
    assert result[-2:] == pair
    assert all("Identical" in m["content"] for m in result[:2])


def test_stateful_responses():
    body = {
        "previous_response_id": "id",
        "input": [{"role": "user", "content": "word " * 400} for _ in range(10)],
    }
    assert optimize(body) == body
