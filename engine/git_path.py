"""Git path helpers shared by the local CLI and delivery adapters."""

from __future__ import annotations


def _encode_utf8_tolerant(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        return "".join(
            "\ufffd" if 0xD800 <= ord(c) <= 0xDFFF else c for c in text
        ).encode("utf-8")


def unquote_git_path(raw: str) -> str:
    """Unescape a git C-style quoted path (`"b/\\303\\251.txt"` → `b/é.txt`).

    Git quotes non-ASCII paths as octal byte escapes under the default
    core.quotepath; json.loads rejects those, so decode octal escapes
    to bytes and UTF-8-decode the result instead.
    """
    if len(raw) < 2 or raw[0] != '"' or raw[-1] != '"':
        return raw
    body = raw[1:-1]
    out = bytearray()
    i = 0
    simple = {"a": 7, "b": 8, "n": 10, "t": 9, "v": 11, "f": 12, "r": 13}
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in "01234567":
                j = i + 1
                while j < len(body) and j < i + 4 and body[j] in "01234567":
                    j += 1
                value = int(body[i + 1 : j], 8)
                if value <= 0xFF:
                    out.append(value)
                else:
                    # Git octal escapes encode one byte; an escape above
                    # 377 is malformed. Keep it as literal text instead
                    # of letting bytearray.append raise ValueError on
                    # hostile/corrupt paths (#1936).
                    out.extend(_encode_utf8_tolerant(body[i:j]))
                i = j
            elif nxt in simple:
                out.append(simple[nxt])
                i += 2
            else:  # \" and \\ (and any other escaped char, taken literally)
                out.extend(_encode_utf8_tolerant(nxt))
                i += 2
        else:
            out.extend(_encode_utf8_tolerant(ch))
            i += 1
    return out.decode("utf-8", errors="replace")
