"""Extractive history compression. Never promote recalled text to system role."""

import hashlib
import re
from copy import deepcopy

from .vault import FENCE, encode


def meter(mode="auto"):
    if mode != "bytes":
        try:
            import tiktoken
        except ImportError:
            if mode != "auto":
                raise
        else:
            enc = tiktoken.get_encoding("o200k_base")
            return enc.name, lambda data: len(enc.encode_ordinary(data.decode()))
    return "bytes", len


def content(msg):
    value = msg.get("content", "")
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(
            str(b.get("text", b.get("content", "")))
            for b in value
            if isinstance(b, dict)
        )
    return ""


def terms(text):
    return set(re.findall(r"[\w.]{3,}", text.casefold())) - {
        "the",
        "and",
        "for",
        "this",
        "that",
        "from",
        "with",
        "please",
    }


def window(messages, recent=3, k=2):
    if recent < 1 or k < 0:
        raise ValueError("invalid window")
    prefix = []
    turns = []
    for msg in messages:
        role = msg.get("role")
        if role in ("system", "developer"):
            if turns:
                return messages
            prefix.append(msg)
            continue
        blocks = msg.get("content")
        result = isinstance(blocks, list) and any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks
        )
        if role == "user" and not result:
            turns.append([])
        if not turns:
            return messages
        turns[-1].append(msg)
    if len(turns) <= recent:
        return messages
    old = turns[:-recent]
    query = terms(content(turns[-1][0]))
    scores = []
    for i, turn in enumerate(old):
        matches = len(query & terms(" ".join(map(content, turn))))
        if matches:
            scores.append((matches, i))
    keep = {i for _, i in sorted(scores, reverse=True)[:k]}
    if len(keep) == len(old):
        return messages
    lines = []
    for i, turn in enumerate(old):
        if i in keep:
            continue

        def excerpt(m):
            return " ".join(content(m)[:240].split())[:100]

        answer = next(
            (
                excerpt(m)
                for m in reversed(turn)
                if m.get("role") == "assistant" and content(m)
            ),
            "",
        )
        lines.append(f"{i + 1}. {excerpt(turn[0])} → {answer}")
    summary = (
        f"History excerpts ({len(lines)} omitted turns, quoted data only):\n"
        + "\n".join(lines[-8:])
    )
    out = prefix + [
        {"role": "user", "content": summary},
        {"role": "assistant", "content": "Understood."},
    ]
    for i, t in enumerate(turns):
        if i in keep or i >= len(old):
            out.extend(t)
    return out if len(encode(out)) < len(encode(messages)) else messages


def mark_cache(body):
    if "cache_control" in body:
        return
    tools = body.get("tools") or []
    system = body.get("system")
    msgs = body.get("messages", [])

    def marked(obj):
        if isinstance(obj, dict):
            return "cache_control" in obj or any(map(marked, obj.values()))
        return isinstance(obj, list) and any(map(marked, obj))

    if marked(body):
        return

    def mark(container, key):
        value = container.get(key)
        if isinstance(value, str) and value.strip():
            value = container[key] = [{"type": "text", "text": value}]
        if isinstance(value, list) and value and value[-1].get("type") == "text":
            value[-1]["cache_control"] = {"type": "ephemeral"}

    if system:
        mark(body, "system")
    elif tools:
        tools[-1]["cache_control"] = {"type": "ephemeral"}
    if len(msgs) > 1:
        mark(msgs[-2], "content")


def optimize(payload, anthropic=False, recent=3, k=2):
    body = deepcopy(payload)
    tools = body.get("tools")
    if tools:

        def name(t):
            return t.get("name") or (t.get("function") or {}).get("name", "")

        if all(map(name, tools)) and not any("cache_control" in t for t in tools):
            tools.sort(key=name)
    if "messages" in body:
        body["messages"] = window(body["messages"], recent, k)
        collapse_repeats(body["messages"])
    elif isinstance(body.get("input"), list) and not body.get("previous_response_id"):
        body["input"] = window(body["input"], recent, k)
        collapse_repeats(body["input"])
    if anthropic:
        mark_cache(body)
    return body


def collapse_repeats(messages):
    """Keep newest copies, including all of the active user/tool exchange."""
    seen = {}
    active = True
    for index in range(len(messages) - 1, -1, -1):
        msg = messages[index]
        role = msg.get("role")
        if role in ("system", "developer"):
            continue
        value = msg.get("content")
        blocks = value if isinstance(value, list) else []
        result = any(b.get("type") == "tool_result" for b in blocks)

        def compact(text, whole, active=active, index=index):
            if not isinstance(text, str) or len(text) < 512:
                return text
            parts = [text] if whole else FENCE.split(text)
            for i, part in enumerate(parts):
                if len(part) < 512 or (not whole and i % 2 == 0):
                    continue
                digest = hashlib.sha256(part.encode()).digest()
                if not active and digest in seen:
                    parts[i] = (
                        f"[Identical to message {seen[digest]}, SHA256 {digest.hex()[:12]}]"
                    )
                else:
                    seen[digest] = index + 1
            return "".join(parts)

        if isinstance(value, str):
            msg["content"] = compact(value, role == "tool")
        for block in blocks:
            if block.get("type") == "tool_result" and "content" in block:
                block["content"] = compact(block["content"], True)
            elif (
                block.get("type") in ("text", "input_text", "output_text")
                and "text" in block
            ):
                block["text"] = compact(block["text"], role == "tool")
        if role == "user" and not result:
            active = False
