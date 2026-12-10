"""
Extracts a JSON value from model output. Open models often wrap JSON in code
fences, prepend prose, or emit <think> blocks before answering. Returns None
when no parseable JSON object or array is found; the caller decides what that
means. Nothing here guesses at content.
"""

import json
import re
from typing import Any

_MISSING = object()


def extract_json(text: str) -> Any:
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()

    direct = _try_parse(cleaned)
    if direct is not _MISSING:
        return direct

    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence:
        fenced = _try_parse(fence.group(1).strip())
        if fenced is not _MISSING:
            return fenced

    # Fall back to the first balanced {...} or [...] span.
    for opener in "{[":
        start = cleaned.find(opener)
        if start == -1:
            continue
        end = _balanced_end(cleaned, start)
        if end != -1:
            span = _try_parse(cleaned[start : end + 1])
            if span is not _MISSING:
                return span
    return None


def _try_parse(s: str) -> Any:
    try:
        return json.loads(s)
    except ValueError:
        return _MISSING


def _balanced_end(s: str, start: int) -> int:
    opener = s[start]
    closer = "}" if opener == "{" else "]"
    depth, in_string, escaped = 0, False, False
    for i in range(start, len(s)):
        ch = s[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return i
    return -1
