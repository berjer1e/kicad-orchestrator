"""Unified lossless S-expression parser, block scanner, and KiCad symbol library merger."""

from __future__ import annotations

import re
from typing import Any


class QuotedStr(str):
    """String subclass distinguishing quoted S-expression literals from bare atoms."""


def parse_sexpr(text: str) -> list[Any]:
    """Parse KiCad S-expression text into nested Python lists preserving quoted strings."""
    stack: list[list[Any]] = [[]]
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "(":
            node: list[Any] = []
            stack[-1].append(node)
            stack.append(node)
            i += 1
            continue
        if ch == ")":
            if len(stack) > 1:
                stack.pop()
            i += 1
            continue
        if ch == '"':
            i += 1
            chars: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    chars.append("\n" if nxt == "n" else ("\t" if nxt == "t" else nxt))
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    break
                chars.append(c)
                i += 1
            stack[-1].append(QuotedStr("".join(chars)))
            continue
        start = i
        while i < n and text[i] not in " \t\r\n()\"":
            i += 1
        stack[-1].append(text[start:i])
    root = stack[0]
    return root[0] if len(root) == 1 and isinstance(root[0], list) else root


def first_child(node: list[Any], tag: str) -> list[Any] | None:
    """Return the first direct child list whose tag matches `tag`, or `None`."""
    for item in node[1:] if isinstance(node, list) else ():
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


def child_nodes(node: list[Any], tag: str) -> list[list[Any]]:
    """Return all direct child lists whose tag matches `tag`."""
    return [
        item
        for item in (node[1:] if isinstance(node, list) else ())
        if isinstance(item, list) and item and item[0] == tag
    ]


def check_sexpr_balance(text: str) -> tuple[bool, str | None]:
    """Verify balanced parentheses and closed string quotes across an S-expression document."""
    depth = 0
    quoted = False
    escaped = False
    saw_open = False
    for idx, ch in enumerate(text):
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
        else:
            if ch == '"':
                quoted = True
            elif ch == "(":
                depth += 1
                saw_open = True
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    return False, f"Unexpected ')' at offset {idx}."
    if quoted:
        return False, "Unterminated quoted string in S-expression."
    if not saw_open:
        return False, "Empty or non-S-expression content."
    if depth != 0:
        return False, f"Unbalanced parentheses: {depth} unclosed '('."
    return True, None


def extract_top_level_blocks(
    text: str,
    target_tags: set[str],
) -> list[tuple[int, int, str, str]]:
    """Extract depth-1 `(tag ...)` spans `(start, end, tag, raw_block)` from a KiCad S-expression file."""
    blocks: list[tuple[int, int, str, str]] = []
    n = len(text)
    depth = 0
    quoted = False
    escaped = False
    i = 0
    while i < n:
        ch = text[i]
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
            i += 1
            continue
        if ch == '"':
            quoted = True
            i += 1
            continue
        if ch == "(":
            depth += 1
            if depth == 2:
                start = i
                j = i + 1
                while j < n and text[j] in " \t\r\n":
                    j += 1
                tag_start = j
                while j < n and text[j] not in " \t\r\n()\"":
                    j += 1
                tag = text[tag_start:j]
                if tag in target_tags:
                    cur_depth = 1
                    k = i + 1
                    q2 = False
                    e2 = False
                    while k < n and cur_depth > 0:
                        c2 = text[k]
                        if q2:
                            if e2:
                                e2 = False
                            elif c2 == "\\":
                                e2 = True
                            elif c2 == '"':
                                q2 = False
                        elif c2 == '"':
                            q2 = True
                        elif c2 == "(":
                            cur_depth += 1
                        elif c2 == ")":
                            cur_depth -= 1
                        k += 1
                    blocks.append((start, k, tag, text[start:k]))
                    depth -= 1
                    i = k
                    continue
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            i += 1
            continue
        i += 1
    return blocks


_TOP_SYM_NAME_RE = re.compile(r'^\(symbol\s+"([^"]+)"')


def extract_symbol_blocks(lib_text: str) -> list[tuple[str, str]]:
    """Extract all top-level `(symbol "<name>" ...)` blocks from a `.kicad_sym` file."""
    result: list[tuple[str, str]] = []
    for _start, _end, _tag, block in extract_top_level_blocks(lib_text, {"symbol"}):
        m = _TOP_SYM_NAME_RE.match(block)
        if m:
            result.append((m.group(1), block))
    return result


def merge_kicad_symbol_lib(existing_text: str, incoming_text: str) -> tuple[str, list[str]]:
    """Merge top-level `(symbol ...)` definitions from `incoming_text` into `existing_text` without losing existing symbols."""
    incoming_syms = extract_symbol_blocks(incoming_text)
    if not incoming_syms:
        return existing_text, []

    incoming_map = {name: block for name, block in incoming_syms}
    incoming_names = [name for name, _ in incoming_syms]

    if not existing_text.strip() or "(kicad_symbol_lib" not in existing_text:
        return incoming_text, incoming_names

    existing_spans = extract_top_level_blocks(existing_text, {"symbol"})
    replaced: set[str] = set()
    parts: list[str] = []
    last = 0
    for start, end, _tag, block in existing_spans:
        m = _TOP_SYM_NAME_RE.match(block)
        sym_name = m.group(1) if m else ""
        if sym_name and sym_name in incoming_map:
            parts.append(existing_text[last:start])
            parts.append(incoming_map[sym_name])
            last = end
            replaced.add(sym_name)
    parts.append(existing_text[last:])
    updated = "".join(parts)

    to_append = [block for name, block in incoming_syms if name not in replaced]
    if to_append:
        close_idx = updated.rfind(")")
        if close_idx == -1:
            return incoming_text, incoming_names
        indented_blocks = []
        for blk in to_append:
            indented = "\n".join(("\t" + ln if ln.strip() else ln) for ln in blk.splitlines())
            indented_blocks.append(indented)
        prefix = updated[:close_idx].rstrip()
        updated = prefix + "\n" + "\n".join(indented_blocks) + "\n)\n"

    return updated, incoming_names
