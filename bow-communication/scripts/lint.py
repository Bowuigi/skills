#!/usr/bin/env python3
"""Shared linter for bow-communication, simple-english (STE), and writing-for-agents."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import sys
from typing import Any


PLACEHOLDER = "\uE000"

PROFILE_PACKS: dict[str, set[str]] = {
    "chat": {"lint", "com"},
    "doc": {"lint", "com", "ste"},
    "skill": {"lint", "com", "ste", "agent"},
}

UNIT_TOKENS: set[str] = {
    "ms", "s", "sec", "secs", "second", "seconds",
    "min", "mins", "minute", "minutes",
    "h", "hr", "hrs", "hour", "hours",
    "day", "days", "week", "weeks", "month", "months", "year", "years",
    "b", "kb", "mb", "gb", "tb", "pb", "kib", "mib", "gib", "tib",
    "bit", "bits", "byte", "bytes",
    "px", "pt", "em", "rem", "vh", "vw",
    "hz", "khz", "mhz", "ghz",
    "mm", "cm", "m", "km", "kg", "g", "mg", "lb", "lbs", "oz", "ft", "in", "mi",
    "v", "mv", "kv", "a", "ma", "w", "kw", "mw", "c", "f", "k", "deg",
    "rpm", "fps", "bps", "kbps", "mbps", "gbps",
    "pixel", "pixels", "line", "lines", "word", "words",
    "char", "chars", "character", "characters", "percent",
}


@dataclass
class Finding:
    path: str
    line: int
    col: int
    severity: str
    rule: str
    message: str
    fix: str | None = None


@dataclass
class Config:
    disable: set[str] = field(default_factory=set)
    synonym_groups: list[list[str]] = field(default_factory=list)
    done_marker: str = "Done when"
    strict: bool = False


@dataclass
class Block:
    kind: str
    start_line: int
    end_line: int
    lines: list[tuple[int, int, str]]
    wc_lines: list[tuple[int, int, str]]
    ordered: bool = False
    indent: int = 0
    marker_end_col: int = 0
    level: int = 0


@dataclass
class LinkRef:
    line: int
    col: int
    text: str
    target: str


@dataclass
class Suppressions:
    file_disabled: set[str] = field(default_factory=set)
    line_disabled: dict[int, set[str]] = field(default_factory=dict)
    range_disabled: list[tuple[int, int, set[str] | None]] = field(default_factory=list)
    missing_reason_findings: list[Finding] = field(default_factory=list)

    def is_suppressed(self, rule_id: str, line: int) -> bool:
        if rule_id in self.file_disabled:
            return True
        if rule_id in self.line_disabled.get(line, ()):
            return True
        active = False
        for start_line, end_line, rules in self.range_disabled:
            if start_line <= line <= end_line:
                if rules is None or rule_id in rules:
                    active = True
        return active


@dataclass
class Document:
    path: str
    raw_text: str
    lines: list[str]
    masked_lines: list[str]
    wordcount_lines: list[str]
    frontmatter: dict[str, Any] | None
    frontmatter_lines: dict[str, int]
    frontmatter_end_line: int
    blocks: list[Block]
    links: list[LinkRef]
    suppressions: Suppressions
    line_kind: list[str] = field(default_factory=list)


@dataclass
class Rule:
    id: str
    severity: str
    packs: set[str]
    source: str
    doc: str
    check: Callable[[Document, Config], Iterable[Finding]]


class ConfigError(Exception):
    """Raised when .bow-lint.json or --config is missing or malformed."""


# ---------------------------------------------------------------------------
# Frontmatter parsing (YAML subset)
# ---------------------------------------------------------------------------

def _unquote_yaml_scalar(value: str) -> Any:
    if len(value) >= 2 and (
        (value[0] == '"' and value[-1] == '"')
        or (value[0] == "'" and value[-1] == "'")
    ):
        inner = value[1:-1]
        if value[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
        else:
            inner = inner.replace("''", "'")
        return inner
    lower = value.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    return value


def _parse_frontmatter(lines: list[str]) -> tuple[dict[str, Any] | None, dict[str, int], int]:
    if len(lines) < 2 or not re.fullmatch(r"---\s*", lines[0]):
        return None, {}, 0
    end_idx = -1
    for i in range(1, len(lines)):
        if re.fullmatch(r"(?:---|\.\.\.)\s*", lines[i]):
            end_idx = i
            break
    if end_idx == -1:
        return None, {}, 0

    data: dict[str, Any] = {}
    key_lines: dict[str, int] = {}
    fm_lines = lines[1:end_idx]
    i = 0
    while i < len(fm_lines):
        raw = fm_lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        # Indented sub-lines belong to a nested block/list/scalar under previous key
        if raw[0].isspace():
            i += 1
            continue
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", raw)
        if not m:
            i += 1
            continue
        key = m.group(1)
        rest = m.group(2).strip()
        key_lines[key] = i + 2  # 1-based line number in original document

        if rest in ("|", "|-", "|+", ">", ">-", ">+"):
            fold = rest.startswith(">")
            block_parts: list[str] = []
            j = i + 1
            base_indent: int | None = None
            while j < len(fm_lines):
                sub = fm_lines[j]
                if not sub.strip():
                    block_parts.append("")
                    j += 1
                    continue
                indent = len(sub) - len(sub.lstrip(" "))
                if indent == 0:
                    break
                if base_indent is None:
                    base_indent = indent
                block_parts.append(sub[min(indent, base_indent):])
                j += 1
            while block_parts and block_parts[-1] == "":
                block_parts.pop()
            if fold:
                data[key] = " ".join(part.strip() for part in block_parts if part.strip())
            else:
                data[key] = "\n".join(block_parts)
            i = j
            continue

        if rest == "":
            # Nested mapping or list; store safely without letting sub-keys overwrite top-level keys
            nested: dict[str, Any] = {}
            j = i + 1
            while j < len(fm_lines):
                sub = fm_lines[j]
                if not sub.strip() or sub.strip().startswith("#"):
                    j += 1
                    continue
                if not sub[0].isspace():
                    break
                sub_m = re.match(r"^\s+([A-Za-z0-9_-]+)\s*:(.*)$", sub)
                if sub_m:
                    nested[sub_m.group(1)] = _unquote_yaml_scalar(sub_m.group(2).strip())
                j += 1
            data[key] = nested if nested else ""
            i = j
            continue

        data[key] = _unquote_yaml_scalar(rest)
        i += 1

    return data, key_lines, end_idx + 1


# ---------------------------------------------------------------------------
# Suppression comments & Markdown masking
# ---------------------------------------------------------------------------

_DIRECTIVE_PREFIXES = (
    "bow-lint-disable-next-line",
    "bow-lint-disable-file",
    "bow-lint-disable",
    "bow-lint-enable",
)


def _parse_suppression_comment(
    path: str,
    comment_body: str,
    start_line: int,
    start_col: int,
    suppressions: Suppressions,
    open_ranges: list[tuple[int, set[str] | None]],
) -> None:
    stripped = comment_body.strip()
    matched_kind: str | None = None
    for kind in _DIRECTIVE_PREFIXES:
        if stripped == kind or (
            stripped.startswith(kind) and stripped[len(kind)].isspace()
        ):
            matched_kind = kind
            break
    if matched_kind is None:
        return

    rest = stripped[len(matched_kind):].strip()
    if matched_kind == "bow-lint-enable":
        rules_set: set[str] | None
        if not rest:
            rules_set = None
        else:
            rule_part = rest.split(":", 1)[0]
            tokens = [t for t in re.split(r"[\s,]+", rule_part.strip()) if t]
            rules_set = set(tokens) if tokens else None
        # Close matching open ranges at start_line (re-enables from start_line + 1)
        remaining_open: list[tuple[int, set[str] | None]] = []
        for r_start, r_rules in open_ranges:
            if rules_set is None:
                suppressions.range_disabled.append((r_start, start_line, r_rules))
            else:
                if r_rules is None:
                    # Unbounded disable-all range stays open for other rules, close only if all
                    remaining_open.append((r_start, r_rules))
                else:
                    leftover = r_rules - rules_set
                    closed = r_rules & rules_set
                    if closed:
                        suppressions.range_disabled.append((r_start, start_line, closed))
                    if leftover:
                        remaining_open.append((r_start, leftover))
        open_ranges[:] = remaining_open
        return

    if ":" in rest:
        rule_part, reason = rest.split(":", 1)
        reason = reason.strip()
    else:
        rule_part = rest
        reason = ""

    rule_tokens = [t for t in re.split(r"[\s,]+", rule_part.strip()) if t]
    if not rule_tokens:
        return
    rule_set = set(rule_tokens)

    if not reason:
        suppressions.missing_reason_findings.append(
            Finding(
                path=path,
                line=start_line,
                col=start_col,
                severity="warning",
                rule="lint/suppress-reason",
                message="Suppression comment lacks ': <reason>'.",
                fix="Add ': <reason>' after the rule list.",
            )
        )

    if matched_kind == "bow-lint-disable-next-line":
        target_line = start_line + 1
        suppressions.line_disabled.setdefault(target_line, set()).update(rule_set)
    elif matched_kind == "bow-lint-disable-file":
        suppressions.file_disabled.update(rule_set)
    elif matched_kind == "bow-lint-disable":
        open_ranges.append((start_line + 1, rule_set))


def _find_closing_backticks(line: str, start_idx: int, tick_count: int) -> int:
    pos = start_idx
    n = len(line)
    while pos < n:
        if line[pos] == "`":
            run_start = pos
            while pos < n and line[pos] == "`":
                pos += 1
            if pos - run_start == tick_count and run_start > start_idx:
                return run_start
        else:
            pos += 1
    return -1


def _mask_inline_code_line(line: str) -> str:
    chars = list(line)
    n = len(chars)
    pos = 0
    while pos < n:
        if chars[pos] == "`":
            tick_start = pos
            while pos < n and chars[pos] == "`":
                pos += 1
            tick_count = pos - tick_start
            close_start = _find_closing_backticks(line, pos, tick_count)
            if close_start != -1:
                close_end = close_start + tick_count
                chars[tick_start] = PLACEHOLDER
                for k in range(tick_start + 1, close_end):
                    chars[k] = " "
                pos = close_end
        else:
            pos += 1
    return "".join(chars)


def _parse_paren_target(line: str, open_paren_idx: int) -> tuple[int, str] | None:
    """Parse (...) link/image target starting at open_paren_idx.

    Returns (close_paren_idx, raw_target_inner) or None if unclosed.
    """
    n = len(line)
    if open_paren_idx >= n or line[open_paren_idx] != "(":
        return None
    pos = open_paren_idx + 1
    while pos < n and line[pos].isspace():
        pos += 1
    if pos < n and line[pos] == "<":
        end_angle = pos + 1
        while end_angle < n:
            if line[end_angle] == "\\" and end_angle + 1 < n:
                end_angle += 2
                continue
            if line[end_angle] == ">":
                break
            end_angle += 1
        if end_angle >= n:
            return None
        target = line[pos + 1:end_angle]
        scan = end_angle + 1
        while scan < n and line[scan] != ")":
            if line[scan] in ('"', "'"):
                q = line[scan]
                scan += 1
                while scan < n:
                    if line[scan] == "\\" and scan + 1 < n:
                        scan += 2
                        continue
                    if line[scan] == q:
                        scan += 1
                        break
                    scan += 1
            else:
                scan += 1
        if scan < n and line[scan] == ")":
            return scan, target.strip()
        return None

    depth = 1
    scan = open_paren_idx + 1
    while scan < n:
        ch = line[scan]
        if ch == "\\" and scan + 1 < n:
            scan += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                inner = line[open_paren_idx + 1:scan].strip()
                # Strip optional trailing title "..." or '...'
                title_m = re.match(r'^(\S+?)(?:\s+(?:"[^"]*"|\'[^\']*\'))?$', inner)
                target = title_m.group(1) if title_m else inner
                return scan, target
        scan += 1
    return None


def _mask_links_and_urls_line(
    masked_line: str,
    raw_line: str,
    line_num: int,
    links_out: list[LinkRef] | None,
) -> str:
    chars = list(masked_line)
    n = len(chars)

    # 1. Images: ![alt](target)
    pos = 0
    while pos < n - 1:
        if chars[pos] == "!" and chars[pos + 1] == "[":
            # Check not escaped
            if pos > 0 and chars[pos - 1] == "\\":
                pos += 1
                continue
            close_bracket = -1
            scan = pos + 2
            while scan < n:
                if chars[scan] == "\\" and scan + 1 < n:
                    scan += 2
                    continue
                if chars[scan] == "]":
                    close_bracket = scan
                    break
                scan += 1
            if close_bracket != -1 and close_bracket + 1 < n and chars[close_bracket + 1] == "(":
                parsed = _parse_paren_target("".join(chars), close_bracket + 1)
                if parsed is not None:
                    close_paren, target = parsed
                    alt_text = raw_line[pos + 2:close_bracket]
                    if links_out is not None:
                        links_out.append(LinkRef(line=line_num, col=pos + 1, text=alt_text, target=target))
                    fill = PLACEHOLDER if alt_text else " "
                    chars[pos] = fill
                    for k in range(pos + 1, close_paren + 1):
                        chars[k] = " "
                    pos = close_paren + 1
                    continue
        pos += 1

    # 2. Inline links: [link text](target)
    pos = 0
    while pos < n:
        if chars[pos] == "[" and not (pos > 0 and chars[pos - 1] in ("\\", "!")):
            close_bracket = -1
            scan = pos + 1
            while scan < n:
                if chars[scan] == "\\" and scan + 1 < n:
                    scan += 2
                    continue
                if chars[scan] == "[":
                    # Nested unescaped '[' invalidates outer link start
                    break
                if chars[scan] == "]":
                    close_bracket = scan
                    break
                scan += 1
            if close_bracket != -1 and close_bracket + 1 < n and chars[close_bracket + 1] == "(":
                parsed = _parse_paren_target("".join(chars), close_bracket + 1)
                if parsed is not None:
                    close_paren, target = parsed
                    link_text = raw_line[pos + 1:close_bracket]
                    if links_out is not None:
                        links_out.append(LinkRef(line=line_num, col=pos + 1, text=link_text, target=target))
                    chars[pos] = " "
                    for k in range(close_bracket, close_paren + 1):
                        chars[k] = " "
                    pos = close_paren + 1
                    continue
        pos += 1

    # 3. Reference links: [link text][ref] or [link text][]
    cur = "".join(chars)
    for m in re.finditer(r"\[([^\]\n]+)\](\[[^\]\n]*\])", cur):
        start, end = m.span()
        if start > 0 and chars[start - 1] == "\\":
            continue
        chars[start] = " "
        close_text_bracket = start + 1 + len(m.group(1))
        for k in range(close_text_bracket, end):
            chars[k] = " "

    # 4. Autolinks: <https?://...> or <mailto:...>
    cur = "".join(chars)
    for m in re.finditer(r"<(?:https?://[^\s>]+|mailto:[^>]+)>", cur):
        start, end = m.span()
        chars[start] = PLACEHOLDER
        for k in range(start + 1, end):
            chars[k] = " "

    # 5. Bare URLs: https?://... (stripping trailing sentence punctuation [.,;:?!]+)
    cur = "".join(chars)
    for m in re.finditer(r"https?://[^\s<>\"'\)]+", cur):
        start, end = m.span()
        url_text = cur[start:end].rstrip(".,;:?!'\"")
        if not url_text:
            continue
        actual_end = start + len(url_text)
        chars[start] = PLACEHOLDER
        for k in range(start + 1, actual_end):
            chars[k] = " "

    return "".join(chars)


def _mask_wordcount_line(line: str) -> str:
    # 1. Double-quoted text
    line = re.sub(
        r'"[^"\n]*"',
        lambda m: PLACEHOLDER + " " * (len(m.group(0)) - 1),
        line,
    )
    # 2. Parenthetical text (innermost-first)
    while True:
        new_line, n = re.subn(
            r"\([^()\n]*\)",
            lambda m: PLACEHOLDER + " " * (len(m.group(0)) - 1),
            line,
        )
        line = new_line
        if n == 0:
            break
    return line


def _leading_indent(raw: str) -> int:
    col = 0
    for ch in raw:
        if ch == " ":
            col += 1
        elif ch == "\t":
            col += 4 - (col % 4)
        else:
            break
    return col


def _mask_document(
    path: str,
    lines: list[str],
    fm_end_line: int,
) -> tuple[list[str], list[str], list[str], list[LinkRef], Suppressions]:
    n_lines = len(lines)
    masked = list(lines)
    line_kind = ["content"] * n_lines
    line_masked = [False] * n_lines

    # 1. YAML frontmatter
    for i in range(fm_end_line):
        masked[i] = " " * len(lines[i])
        line_kind[i] = "frontmatter"
        line_masked[i] = True

    # 2 & 3. Fenced code blocks & indented code blocks
    in_fence = False
    fence_char = ""
    fence_len = 0
    in_indented = False
    indented_min_indent = 4
    list_stack: list[int] = []
    prev_blank_or_start_or_fm = True

    for i in range(fm_end_line, n_lines):
        raw = lines[i]
        is_blank = raw.strip() == ""
        col_indent = _leading_indent(raw)

        if in_fence:
            masked[i] = " " * len(raw)
            line_kind[i] = "fence"
            line_masked[i] = True
            if re.match(rf"^\s*{re.escape(fence_char)}{{{fence_len},}}\s*$", raw):
                in_fence = False
            prev_blank_or_start_or_fm = False
            in_indented = False
            continue

        if in_indented:
            if is_blank:
                masked[i] = " " * len(raw)
                line_kind[i] = "indented_code"
                line_masked[i] = True
                prev_blank_or_start_or_fm = True
                continue
            if col_indent >= indented_min_indent:
                masked[i] = " " * len(raw)
                line_kind[i] = "indented_code"
                line_masked[i] = True
                prev_blank_or_start_or_fm = False
                continue
            in_indented = False

        # Check opening fence (must not have backtick inside info string for ```)
        fence_m = re.match(r"^\s*(`{3,}|~{3,})(.*)$", raw)
        if fence_m:
            fc = fence_m.group(1)[0]
            info = fence_m.group(2)
            if not (fc == "`" and "`" in info):
                while list_stack and list_stack[-1] > col_indent:
                    list_stack.pop()
                in_fence = True
                fence_char = fc
                fence_len = len(fence_m.group(1))
                masked[i] = " " * len(raw)
                line_kind[i] = "fence"
                line_masked[i] = True
                prev_blank_or_start_or_fm = False
                continue

        if is_blank:
            line_kind[i] = "blank"
            prev_blank_or_start_or_fm = True
            continue

        list_m = re.match(r"^(\s*)(?:[-*+]|\d+[.)])\s+", raw)
        if list_m:
            marker_indent = _leading_indent(list_m.group(1))
            content_indent = marker_indent + (len(list_m.group(0)) - len(list_m.group(1)))
            while list_stack and list_stack[-1] > marker_indent:
                list_stack.pop()
            list_stack.append(content_indent)
            prev_blank_or_start_or_fm = False
            continue

        if prev_blank_or_start_or_fm:
            active_indent = list_stack[-1] if list_stack else None
            required_indent = (active_indent + 4) if active_indent is not None else 4
            if col_indent >= required_indent:
                in_indented = True
                indented_min_indent = required_indent
                masked[i] = " " * len(raw)
                line_kind[i] = "indented_code"
                line_masked[i] = True
                prev_blank_or_start_or_fm = False
                continue
            while list_stack and list_stack[-1] > col_indent:
                list_stack.pop()
        elif not raw[0].isspace():
            list_stack.clear()

        prev_blank_or_start_or_fm = False

    # 4. HTML comments & suppression directives (outside masked blocks & inline code)
    suppressions = Suppressions()
    open_ranges: list[tuple[int, set[str] | None]] = []
    in_comment = False
    comment_start_line = 0
    comment_start_col = 0
    comment_parts: list[str] = []

    for i in range(fm_end_line, n_lines):
        if line_masked[i]:
            continue
        raw = lines[i]
        chars = list(masked[i])
        n = len(raw)
        pos = 0
        had_comment = False

        if in_comment:
            had_comment = True
            end_idx = raw.find("-->", pos)
            if end_idx == -1:
                comment_parts.append(raw)
                for k in range(n):
                    chars[k] = " "
                masked[i] = "".join(chars)
                if masked[i].strip() == "":
                    line_kind[i] = "comment"
                continue
            comment_parts.append(raw[:end_idx])
            _parse_suppression_comment(
                path,
                "\n".join(comment_parts),
                comment_start_line,
                comment_start_col,
                suppressions,
                open_ranges,
            )
            for k in range(0, end_idx + 3):
                chars[k] = " "
            in_comment = False
            comment_parts = []
            pos = end_idx + 3

        while pos < n:
            if raw[pos] == "`":
                tick_start = pos
                while pos < n and raw[pos] == "`":
                    pos += 1
                close_idx = _find_closing_backticks(raw, pos, pos - tick_start)
                if close_idx != -1:
                    pos = close_idx + (pos - tick_start)
                continue
            if raw.startswith("<!--", pos):
                had_comment = True
                end_idx = raw.find("-->", pos + 4)
                if end_idx != -1:
                    body = raw[pos + 4:end_idx]
                    _parse_suppression_comment(
                        path,
                        body,
                        i + 1,
                        pos + 1,
                        suppressions,
                        open_ranges,
                    )
                    for k in range(pos, end_idx + 3):
                        chars[k] = " "
                    pos = end_idx + 3
                    continue
                else:
                    in_comment = True
                    comment_start_line = i + 1
                    comment_start_col = pos + 1
                    comment_parts = [raw[pos + 4:]]
                    for k in range(pos, n):
                        chars[k] = " "
                    pos = n
                    break
            pos += 1

        masked[i] = "".join(chars)
        if had_comment and masked[i].strip() == "":
            line_kind[i] = "comment"

    for r_start, r_rules in open_ranges:
        suppressions.range_disabled.append((r_start, n_lines + 1, r_rules))

    # 5. Link reference definitions
    for i in range(fm_end_line, n_lines):
        if line_masked[i] or line_kind[i] == "comment":
            continue
        if re.match(r"^\s{0,3}\[[^\]]+\]:\s*\S+.*$", masked[i]):
            masked[i] = " " * len(masked[i])
            line_kind[i] = "link_def"
            line_masked[i] = True

    # 6. Inline code spans
    for i in range(fm_end_line, n_lines):
        if line_masked[i] or line_kind[i] in ("blank", "comment"):
            continue
        masked[i] = _mask_inline_code_line(masked[i])

    # 7. Links, images, autolinks, bare URLs
    links: list[LinkRef] = []
    for i in range(fm_end_line, n_lines):
        if line_masked[i] or line_kind[i] in ("blank", "comment"):
            continue
        masked[i] = _mask_links_and_urls_line(masked[i], lines[i], i + 1, links)

    # 4.2 wordcount_lines
    wordcount_lines = [
        _mask_wordcount_line(masked[i]) if not line_masked[i] and line_kind[i] not in ("blank", "comment") else masked[i]
        for i in range(n_lines)
    ]

    return masked, wordcount_lines, line_kind, links, suppressions


# ---------------------------------------------------------------------------
# Block parser
# ---------------------------------------------------------------------------

_HR_RE = re.compile(r"^\s{0,3}(?:(\*\s*){3,}|(-\s*){3,}|(_\s*){3,})$")
_ATX_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})(?:\s+(.*))?$")
_SETEXT_RE = re.compile(r"^\s{0,3}(=+|-+)\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
_LIST_ITEM_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(?:\[([ xX])\]\s+)?(.*)$")
_BLOCKQUOTE_RE = re.compile(r"^(\s{0,3}>\s?)(.*)$")


def _is_table_start(masked_lines: list[str], line_kind: list[str], idx: int) -> bool:
    line = masked_lines[idx]
    if line_kind[idx] != "content" or "|" not in line:
        return False
    if line.lstrip().startswith("|"):
        return True
    if idx + 1 < len(masked_lines) and line_kind[idx + 1] == "content":
        if "|" in masked_lines[idx + 1] and _TABLE_SEP_RE.match(masked_lines[idx + 1]):
            return True
    return False


def _parse_blocks(
    masked_lines: list[str],
    wordcount_lines: list[str],
    line_kind: list[str],
) -> list[Block]:
    blocks: list[Block] = []
    n = len(masked_lines)
    i = 0

    while i < n:
        kind = line_kind[i]
        line = masked_lines[i]
        wc_line = wordcount_lines[i]

        if kind in ("frontmatter", "blank", "comment"):
            i += 1
            continue

        if kind in ("fence", "indented_code", "link_def"):
            start = i
            lines_list: list[tuple[int, int, str]] = []
            wc_list: list[tuple[int, int, str]] = []
            while i < n and line_kind[i] == kind:
                lines_list.append((i + 1, 1, masked_lines[i]))
                wc_list.append((i + 1, 1, wordcount_lines[i]))
                i += 1
            blocks.append(
                Block(
                    kind=kind,
                    start_line=start + 1,
                    end_line=i,
                    lines=lines_list,
                    wc_lines=wc_list,
                )
            )
            continue

        # Setext heading check? Handled if single-line paragraph precedes it,
        # OR check ATX heading
        atx_m = _ATX_HEADING_RE.match(line)
        if atx_m and (atx_m.group(2) is not None or line.strip() == atx_m.group(1)):
            text = (atx_m.group(2) or "").rstrip()
            text = re.sub(r"\s+#+\s*$", "", text)
            col_start = (atx_m.start(2) + 1) if atx_m.group(2) is not None else (atx_m.start(1) + 1)
            wc_slice = wordcount_lines[i][col_start - 1:]
            wc_slice = re.sub(r"\s+#+\s*$", "", wc_slice.rstrip())
            blocks.append(
                Block(
                    kind="heading",
                    start_line=i + 1,
                    end_line=i + 1,
                    lines=[(i + 1, col_start, text)],
                    wc_lines=[(i + 1, col_start, wc_slice)],
                    level=len(atx_m.group(1)),
                )
            )
            i += 1
            continue

        # Horizontal rule
        if _HR_RE.match(line):
            blocks.append(
                Block(
                    kind="hr",
                    start_line=i + 1,
                    end_line=i + 1,
                    lines=[(i + 1, 1, line)],
                    wc_lines=[(i + 1, 1, wc_line)],
                )
            )
            i += 1
            continue

        # Table
        if _is_table_start(masked_lines, line_kind, i):
            start = i
            t_lines: list[tuple[int, int, str]] = []
            t_wc: list[tuple[int, int, str]] = []
            while i < n and line_kind[i] == "content" and "|" in masked_lines[i]:
                if _ATX_HEADING_RE.match(masked_lines[i]) or _LIST_ITEM_RE.match(masked_lines[i]) or _BLOCKQUOTE_RE.match(masked_lines[i]):
                    break
                t_lines.append((i + 1, 1, masked_lines[i]))
                t_wc.append((i + 1, 1, wordcount_lines[i]))
                i += 1
            blocks.append(
                Block(
                    kind="table",
                    start_line=start + 1,
                    end_line=i,
                    lines=t_lines,
                    wc_lines=t_wc,
                )
            )
            continue

        # Blockquote
        bq_m = _BLOCKQUOTE_RE.match(line)
        if bq_m:
            start = i
            bq_lines: list[tuple[int, int, str]] = []
            bq_wc: list[tuple[int, int, str]] = []
            while i < n and line_kind[i] == "content":
                m_sub = _BLOCKQUOTE_RE.match(masked_lines[i])
                if not m_sub:
                    break
                col_off = m_sub.start(2) + 1
                bq_lines.append((i + 1, col_off, m_sub.group(2)))
                bq_wc.append((i + 1, col_off, wordcount_lines[i][m_sub.start(2):]))
                i += 1
            blocks.append(
                Block(
                    kind="blockquote",
                    start_line=start + 1,
                    end_line=i,
                    lines=bq_lines,
                    wc_lines=bq_wc,
                )
            )
            continue

        # List item
        li_m = _LIST_ITEM_RE.match(line)
        if li_m:
            start = i
            indent = len(li_m.group(1))
            ordered = li_m.group(2)[0].isdigit()
            marker_end_col = li_m.start(4) + 1
            li_lines: list[tuple[int, int, str]] = [(i + 1, marker_end_col, li_m.group(4))]
            li_wc: list[tuple[int, int, str]] = [(i + 1, marker_end_col, wordcount_lines[i][li_m.start(4):])]
            i += 1
            while i < n and line_kind[i] == "content":
                cur = masked_lines[i]
                if (
                    _LIST_ITEM_RE.match(cur)
                    or _ATX_HEADING_RE.match(cur)
                    or _HR_RE.match(cur)
                    or _BLOCKQUOTE_RE.match(cur)
                    or _is_table_start(masked_lines, line_kind, i)
                ):
                    break
                li_lines.append((i + 1, 1, cur))
                li_wc.append((i + 1, 1, wordcount_lines[i]))
                i += 1
            blocks.append(
                Block(
                    kind="list_item",
                    start_line=start + 1,
                    end_line=i,
                    lines=li_lines,
                    wc_lines=li_wc,
                    ordered=ordered,
                    indent=indent,
                    marker_end_col=marker_end_col,
                )
            )
            continue

        # Paragraph (may turn into Setext heading if 1 line followed by === or ---)
        start = i
        p_lines: list[tuple[int, int, str]] = []
        p_wc: list[tuple[int, int, str]] = []
        turned_setext = False
        while i < n and line_kind[i] == "content":
            cur = masked_lines[i]
            if len(p_lines) == 1:
                setext_m = _SETEXT_RE.match(cur)
                if setext_m:
                    level = 1 if setext_m.group(1)[0] == "=" else 2
                    blocks.append(
                        Block(
                            kind="heading",
                            start_line=start + 1,
                            end_line=i + 1,
                            lines=p_lines,
                            wc_lines=p_wc,
                            level=level,
                        )
                    )
                    i += 1
                    turned_setext = True
                    break
            if (
                _ATX_HEADING_RE.match(cur)
                or _HR_RE.match(cur)
                or _LIST_ITEM_RE.match(cur)
                or _BLOCKQUOTE_RE.match(cur)
                or _is_table_start(masked_lines, line_kind, i)
            ):
                break
            p_lines.append((i + 1, 1, cur))
            p_wc.append((i + 1, 1, wordcount_lines[i]))
            i += 1

        if not turned_setext and p_lines:
            blocks.append(
                Block(
                    kind="paragraph",
                    start_line=start + 1,
                    end_line=i,
                    lines=p_lines,
                    wc_lines=p_wc,
                )
            )

    return blocks


# ---------------------------------------------------------------------------
# Sentence splitter and STE word counter
# ---------------------------------------------------------------------------

_ABBR_RE = re.compile(r"(?<![A-Za-z])(?:e\.g|i\.e|etc|vs)\.$", re.IGNORECASE)
_INITIAL_RE = re.compile(r"\b[A-Za-z]\.$")
_AFTER_END_RE = re.compile(r"^[)\"'\]*_]*\s+[*_\"'\[]*[A-Z]")
_LIST_LINE_START_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def split_sentences(text: str) -> list[tuple[str, int, int]]:
    """Split text into (sentence_text, line_offset, col_offset) tuples."""
    if not text or not text.strip():
        return []

    line_starts = [0]
    for idx, ch in enumerate(text):
        if ch == "\n":
            line_starts.append(idx + 1)

    def _offset_of(pos: int) -> tuple[int, int]:
        li = bisect_right(line_starts, pos) - 1
        return li, pos - line_starts[li]

    # Identify indices where a new line begins with a Markdown list marker
    list_break_positions: set[int] = set()
    list_marker_dots: set[int] = set()
    for ls in line_starts:
        line_end = text.find("\n", ls)
        line_slice = text[ls:] if line_end == -1 else text[ls:line_end]
        if _LIST_LINE_START_RE.match(line_slice):
            list_break_positions.add(ls)
            dot_m = re.match(r"^\s*\d+\.", line_slice)
            if dot_m:
                list_marker_dots.add(ls + dot_m.end() - 1)

    sentences: list[tuple[str, int, int]] = []
    n = len(text)
    sent_start: int | None = None
    i = 0

    def _emit(end_pos: int) -> None:
        nonlocal sent_start
        if sent_start is None:
            return
        raw_seg = text[sent_start:end_pos].strip()
        if raw_seg:
            # Advance sent_start to first non-whitespace char
            s_pos = sent_start
            while s_pos < end_pos and text[s_pos].isspace():
                s_pos += 1
            lo, co = _offset_of(s_pos)
            sentences.append((raw_seg, lo, co))
        sent_start = None

    while i < n:
        if i in list_break_positions and sent_start is not None:
            _emit(i)

        ch = text[i]
        if sent_start is None:
            if ch.isspace():
                i += 1
                continue
            sent_start = i

        if ch in ".!?" and i not in list_marker_dots:
            is_abbr = False
            if ch == ".":
                prefix = text[max(0, i - 10):i + 1]
                if _ABBR_RE.search(prefix) or _INITIAL_RE.search(prefix):
                    is_abbr = True

            if not is_abbr:
                tail = text[i + 1:]
                m_after = _AFTER_END_RE.match(tail)
                if m_after:
                    # Include closing quotes/brackets/emphasis in current sentence
                    close_len = 0
                    while i + 1 + close_len < n and text[i + 1 + close_len] in ")\"']*_":
                        close_len += 1
                    _emit(i + 1 + close_len)
                    i = i + 1 + close_len
                    continue
        i += 1

    if sent_start is not None:
        _emit(n)

    return sentences


def count_words(text: str, *, already_masked: bool = False) -> int:
    """Count words according to STE rules (8.5, 8.6, 8.7)."""
    if not text:
        return 0
    if not already_masked:
        masked_parts: list[str] = []
        for raw_line in text.replace("\r\n", "\n").split("\n"):
            m_line = _mask_inline_code_line(raw_line)
            m_line = _mask_links_and_urls_line(m_line, raw_line, 1, None)
            m_line = _mask_wordcount_line(m_line)
            masked_parts.append(m_line)
        text = " ".join(masked_parts)

    # Strip Markdown list markers on single items or lines
    text = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?", "", text, flags=re.MULTILINE)

    strip_chars = ".,;:!?*\"'()[]{}_"
    tokens: list[str] = []
    for raw_tok in text.split():
        tok = raw_tok.strip(strip_chars)
        if not tok:
            continue
        if re.fullmatch(r"[^\w\uE000]+", tok):
            continue
        tokens.append(tok)

    count = 0
    idx = 0
    num_re = re.compile(r"^\d+(?:[.,]\d+)?%?$")
    while idx < len(tokens):
        if (
            idx + 1 < len(tokens)
            and num_re.match(tokens[idx])
            and tokens[idx + 1].lower() in UNIT_TOKENS
        ):
            count += 1
            idx += 2
        else:
            count += 1
            idx += 1
    return count


# ---------------------------------------------------------------------------
# Rules: lint & com packs
# ---------------------------------------------------------------------------

def _check_suppress_reason(doc: Document, config: Config) -> Iterable[Finding]:
    return doc.suppressions.missing_reason_findings


def _check_com_em_dash(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        col = line.find("\u2014")
        while col != -1:
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=col + 1,
                    severity="error",
                    rule="com/em-dash",
                    message="Em dash '\u2014' used outside code.",
                    fix="Use a comma, colon, parentheses, or a new sentence.",
                )
            )
            col = line.find("\u2014", col + 1)
    return findings


_FLATTERY_PHRASES: tuple[str, ...] = (
    "you're absolutely right",
    "you are absolutely right",
    "that's a great point",
    "that is a great point",
    "what a great question",
    "fantastic question",
    "wonderful question",
    "i hope this helps",
    "excellent point",
    "great question",
    "good question",
    "hope this helps",
    "happy to help",
    "glad to help",
    "glad you asked",
    "you nailed it",
    "spot on",
)


def _phrase_pattern(phrases: tuple[str, ...]) -> re.Pattern[str]:
    ordered = sorted(phrases, key=len, reverse=True)
    parts = [re.escape(p).replace("'", "['\u2019]") for p in ordered]
    return re.compile(r"\b(?:" + "|".join(parts) + r")\b", re.IGNORECASE)


_FLATTERY_RE = _phrase_pattern(_FLATTERY_PHRASES)


def _check_com_flattery(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _FLATTERY_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="com/flattery",
                    message=f"Flattery or sycophancy phrase '{m.group(0)}'.",
                    fix="Remove the flattery and state the answer directly.",
                )
            )
    return findings


_FAKE_EMPATHY_PHRASES: tuple[str, ...] = (
    "apologize for any inconvenience",
    "i understand how frustrating",
    "i understand your frustration",
    "sorry for any inconvenience",
    "sorry for the inconvenience",
    "i know how frustrating",
    "that must be frustrating",
    "i'm terribly sorry",
    "i am terribly sorry",
    "sincerely apologize",
    "deeply apologize",
    "sorry you feel",
    "sorry to hear",
)

_FAKE_EMPATHY_RE = _phrase_pattern(_FAKE_EMPATHY_PHRASES)


def _check_com_fake_empathy(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _FAKE_EMPATHY_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="com/fake-empathy",
                    message=f"Fake empathy phrase '{m.group(0)}'.",
                    fix="Acknowledge any error in one short sentence and state the fix or impact.",
                )
            )
    return findings


_NOT_X_ITS_Y_RE = re.compile(
    r"(?:\b(?:it['\u2019]s|it is|this is|that['\u2019]s|that is)\s+not\b[^.!?\n]{1,120},\s*(?:it['\u2019]s|it is|but)\b"
    r"|\bnot\s+just\b[^.!?\n]{1,120}(?:,\s*but\b|\bbut\s+(?:also\b)?))",
    re.IGNORECASE,
)


def _check_com_not_x_its_y(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _NOT_X_ITS_Y_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="warning",
                    rule="com/not-x-its-y",
                    message="Contrastive 'not X, it's Y' / 'not just X, but Y' framing.",
                    fix="State directly what it is or does.",
                )
            )
    return findings


_CLOSING_RECAP_RE = re.compile(
    r"^(?:in summary|to summarize|in short|overall|to recap)[*_]*(?:[,:]|\s)",
    re.IGNORECASE,
)


def _check_com_closing_recap(doc: Document, config: Config) -> Iterable[Finding]:
    if not doc.blocks:
        return []
    last = doc.blocks[-1]
    if last.kind != "paragraph" or not last.lines:
        return []
    first_line_num, first_col, first_text = last.lines[0]
    leading_ws = len(first_text) - len(first_text.lstrip())
    trimmed = first_text.lstrip().lstrip("*_")
    if _CLOSING_RECAP_RE.match(trimmed):
        return [
            Finding(
                path=doc.path,
                line=first_line_num,
                col=first_col + leading_ws,
                severity="warning",
                rule="com/closing-recap",
                message="Closing recap paragraph repeats earlier content.",
                fix="Delete the recap if the message already states the answer first.",
            )
        ]
    return []


def _check_com_long_list_item(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for block in doc.blocks:
        if block.kind != "list_item":
            continue
        wc_text = " ".join(text for _, _, text in block.wc_lines)
        words = count_words(wc_text, already_masked=True)
        if words > 25:
            findings.append(
                Finding(
                    path=doc.path,
                    line=block.start_line,
                    col=block.indent + 1,
                    severity="warning",
                    rule="com/long-list-item",
                    message=f"List item has {words} words (limit 25).",
                    fix="Shorten the item to about one line, or split it into sub-items.",
                )
            )
    return findings


def _find_question_marks(masked_lines: list[str]) -> list[tuple[int, int]]:
    positions: list[tuple[int, int]] = []
    for line_idx, line in enumerate(masked_lines):
        col = line.find("\u2753")
        while col != -1:
            positions.append((line_idx, col))
            col = line.find("\u2753", col + 1)
    return positions


def _check_com_round_size(doc: Document, config: Config) -> Iterable[Finding]:
    questions = _find_question_marks(doc.masked_lines)
    if len(questions) > 4:
        line_idx, col_idx = questions[4]
        return [
            Finding(
                path=doc.path,
                line=line_idx + 1,
                col=col_idx + 1,
                severity="error",
                rule="com/round-size",
                message=f"Question round has {len(questions)} questions (limit 4).",
                fix="Ask at most 4 questions per round.",
            )
        ]
    return []


def _check_com_round_recommendation(doc: Document, config: Config) -> Iterable[Finding]:
    questions = _find_question_marks(doc.masked_lines)
    if not questions:
        return []
    findings: list[Finding] = []
    n_lines = len(doc.masked_lines)
    for idx, (q_line, q_col) in enumerate(questions):
        next_q_line = questions[idx + 1][0] if idx + 1 < len(questions) else n_lines
        found_arrow = False
        for scan_line in range(q_line + 1, next_q_line):
            if "\u27A1" in doc.masked_lines[scan_line]:
                found_arrow = True
                break
        if not found_arrow and idx + 1 < len(questions) and questions[idx + 1][0] > q_line:
            next_col = questions[idx + 1][1]
            if "\u27A1" in doc.masked_lines[next_q_line][:next_col]:
                found_arrow = True
        if not found_arrow:
            findings.append(
                Finding(
                    path=doc.path,
                    line=q_line + 1,
                    col=q_col + 1,
                    severity="error",
                    rule="com/round-recommendation",
                    message="Question '\u2753' has no '\u27A1\uFE0F' recommended answer before the next question.",
                    fix="Add a '\u27A1\uFE0F <recommended answer>' line under the question.",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Rules: ste pack (ASD-STE100 / simple-english)
# ---------------------------------------------------------------------------

def _hyphen_safe_pattern(terms: Iterable[str]) -> re.Pattern[str]:
    ordered = sorted(terms, key=len, reverse=True)
    parts = [re.escape(t).replace("'", "['\u2019]") for t in ordered]
    return re.compile(r"(?<![A-Za-z0-9-])(?:" + "|".join(parts) + r")(?![A-Za-z0-9-])", re.IGNORECASE)


def _block_sentence_locations(
    block: Block,
    use_wordcount: bool = False,
) -> list[tuple[str, int, int, list[int], list[tuple[int, int, str]]]]:
    """Return [(sent_text, sent_start_in_block, doc_line, block_line_starts, lines_ref), ...]."""
    src_lines = block.wc_lines if use_wordcount else block.lines
    if not src_lines:
        return []
    block_text = "\n".join(text for _, _, text in src_lines)
    block_line_starts = [0]
    for idx, ch in enumerate(block_text):
        if ch == "\n":
            block_line_starts.append(idx + 1)

    sents = split_sentences(block_text)
    results: list[tuple[str, int, int, list[int], list[tuple[int, int, str]]]] = []
    for sent_text, lo, co in sents:
        start_in_block = block_line_starts[lo] + co
        doc_line = src_lines[lo][0]
        results.append((sent_text, start_in_block, doc_line, block_line_starts, src_lines))
    return results


def _pos_to_doc_coords(
    pos_in_block: int,
    block_line_starts: list[int],
    src_lines: list[tuple[int, int, str]],
) -> tuple[int, int]:
    b_line = bisect_right(block_line_starts, pos_in_block) - 1
    b_col_off = pos_in_block - block_line_starts[b_line]
    doc_line, base_col, _ = src_lines[b_line]
    return doc_line, base_col + b_col_off


_CONTRACTION_RE = re.compile(
    r"\b(?:\w+(?:['\u2019]ll|['\u2019]re|['\u2019]ve|n['\u2019]t)|"
    r"(?:he|she|it|that|there|here|what|who|where|when|why|how|let)['\u2019]s)\b",
    re.IGNORECASE,
)


def _check_ste_contraction(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _CONTRACTION_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/contraction",
                    message=f"Contraction '{m.group(0)}' is not allowed (STE 4.2).",
                    fix="Expand the contraction.",
                )
            )
    return findings


_PERFECT_TENSE_RE = re.compile(r"\b(?:has|have|had)\s+been\b", re.IGNORECASE)


def _check_ste_perfect_tense(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _PERFECT_TENSE_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/perfect-tense",
                    message=f"Complex tense '{m.group(0)}' (STE 3.4).",
                    fix="Use simple past or simple present active voice.",
                )
            )
    return findings


_PERFECT_ED_EXCLUDE: set[str] = {
    "been", "red", "bed", "shed", "sled", "hundred", "need", "speed", "seed",
    "feed", "proceed", "succeed", "exceed", "bleed", "breed", "weed", "creed",
    "deed", "greed", "heed", "reed", "steed",
}

_PERFECT_IRREGULAR: tuple[str, ...] = (
    "broken", "built", "chosen", "done", "driven", "eaten", "fallen",
    "forgotten", "given", "gone", "grown", "hidden", "known", "shown",
    "spoken", "stolen", "taken", "thrown", "worn", "written",
)

_PERFECT_TENSE_GUESS_RE = re.compile(
    r"\b(?:has|have)\s+(?:not\s+|never\s+|already\s+)?"
    r"(?:([a-z]+ed)|(?:" + "|".join(_PERFECT_IRREGULAR) + r"))\b",
    re.IGNORECASE,
)


def _check_ste_perfect_tense_guess(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _PERFECT_TENSE_GUESS_RE.finditer(line):
            ed_word = m.group(1)
            if ed_word and ed_word.lower() in _PERFECT_ED_EXCLUDE:
                continue
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="warning",
                    rule="ste/perfect-tense-guess",
                    message=f"Possible present perfect '{m.group(0)}' (STE 3.4).",
                    fix="Use simple past instead of present perfect.",
                )
            )
    return findings


_MODAL_FIXES: dict[str, str] = {
    "should": "Use 'must' for a requirement, 'if' for a conditional, or state as fact.",
    "would": "Use 'can', or restructure as 'If X occurs, Y occurs.'",
    "may": "Use 'can' for possibility or permission.",
    "might": "Use 'can' for possibility.",
    "could": "Use 'can' for possibility.",
    "shall": "Use 'must' for a requirement or 'will' for future.",
}

_MODAL_RE = _hyphen_safe_pattern(_MODAL_FIXES.keys())
_CALENDAR_MAY_PRE_RE = re.compile(r"\b(?:in|on|before|after|since|until)\s+$", re.IGNORECASE)
_CALENDAR_MAY_POST_RE = re.compile(r"^\s+\d")


def _check_ste_modal(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _MODAL_RE.finditer(line):
            word = m.group(0)
            if word == "May" and (
                _CALENDAR_MAY_POST_RE.match(line[m.end():])
                or _CALENDAR_MAY_PRE_RE.search(line[:m.start()])
            ):
                continue
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/modal",
                    message=f"Banned modal '{word}' (STE 3.2).",
                    fix=_MODAL_FIXES[word.lower()],
                )
            )
    return findings


_PROGRESSIVE_PASSIVE_RE = re.compile(r"\b(?:is|are|was|were)\s+being\b", re.IGNORECASE)


def _check_ste_progressive_passive(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _PROGRESSIVE_PASSIVE_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/progressive-passive",
                    message=f"Progressive passive '{m.group(0)}' (STE 3.4, 3.5).",
                    fix="Use active voice and simple tense.",
                )
            )
    return findings


_ING_CLAUSE_RE = re.compile(r",\s*(?:making|allowing|enabling|ensuring)\b", re.IGNORECASE)


def _check_ste_ing_clause(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _ING_CLAUSE_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/ing-clause",
                    message=f"Trailing '-ing' clause '{m.group(0).strip()}' (STE 3.5).",
                    fix="Start a new sentence with a real subject.",
                )
            )
    return findings


_ING_CLAUSE_EXACT: set[str] = {"making", "allowing", "enabling", "ensuring"}
_ING_CLAUSE_NOUNS: set[str] = {
    "anything", "everything", "something", "nothing", "thing", "string", "ring",
    "king", "wing", "spring", "morning", "evening", "ceiling", "during",
}
_ING_CLAUSE_GUESS_RE = re.compile(r",\s*([a-z]+ing)\b", re.IGNORECASE)


def _check_ste_ing_clause_guess(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _ING_CLAUSE_GUESS_RE.finditer(line):
            word = m.group(1).lower()
            if word in _ING_CLAUSE_EXACT or word in _ING_CLAUSE_NOUNS:
                continue
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="warning",
                    rule="ste/ing-clause-guess",
                    message=f"Possible '-ing' verb clause ', {m.group(1)}' (STE 3.5).",
                    fix="If this is a participle clause, start a new sentence with a real subject.",
                )
            )
    return findings


_HTML_ENTITY_END_RE = re.compile(r"&[a-zA-Z0-9#]+;$")


def _check_ste_semicolon(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        pos = line.find(";")
        while pos != -1:
            if not _HTML_ENTITY_END_RE.search(line[:pos + 1]):
                findings.append(
                    Finding(
                        path=doc.path,
                        line=line_idx + 1,
                        col=pos + 1,
                        severity="error",
                        rule="ste/semicolon",
                        message="Semicolon ';' is not allowed (STE 8.1).",
                        fix="Write two sentences instead.",
                    )
                )
            pos = line.find(";", pos + 1)
    return findings


_LATIN_ABBR_FIXES: dict[str, str] = {
    "e.g.": "Use 'for example'.",
    "i.e.": "Use 'that is'.",
    "etc.": "Delete 'etc.' and name the items or write 'and more'.",
}
_LATIN_ABBR_RE = re.compile(r"(?<![a-zA-Z])(?:e\.g\.|i\.e\.|etc\.)(?![a-zA-Z])", re.IGNORECASE)


def _check_ste_latin_abbr(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _LATIN_ABBR_RE.finditer(line):
            matched = m.group(0)
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/latin-abbr",
                    message=f"Latin abbreviation '{matched}' (STE GR-6).",
                    fix=_LATIN_ABBR_FIXES[matched.lower()],
                )
            )
    return findings


STE_FILLERS: tuple[str, ...] = (
    "it is worth noting that",
    "it's important to",
    "it is important to",
    "crucially",
    "simply",
    "just",
    "easily",
    "seamlessly",
    "effortlessly",
    "robust",
    "powerful",
    "comprehensive",
    "performant",
    "is designed to",
    "are designed to",
    "aims to",
    "state-of-the-art",
)
_STE_FILLER_RE = _hyphen_safe_pattern(STE_FILLERS)


def _check_ste_filler(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _STE_FILLER_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/filler",
                    message=f"Filler word or phrase '{m.group(0)}' (STE Checklist, word swaps).",
                    fix="Delete it, or give a measurable property.",
                )
            )
    return findings


STE_WORD_SWAPS: dict[str, str] = {
    "leverage": "use",
    "leverages": "use",
    "leveraged": "used",
    "utilize": "use",
    "utilizes": "use",
    "utilized": "used",
    "in order to": "to",
    "prior to": "before",
    "functionality": "function, feature",
    "enable you to": "you can",
    "enables you to": "you can",
    "enabled you to": "you can",
    "allow you to": "you can",
    "allows you to": "you can",
    "allowed you to": "you can",
    "facilitate": "help, make possible",
    "facilitates": "help, make possible",
    "facilitated": "helped, made possible",
    "dive into": "read, examine",
    "dives into": "read, examine",
    "dived into": "read, examined",
    "dove into": "read, examined",
    "diving into": "reading, examining",
    "delve into": "read, examine",
    "delves into": "read, examine",
    "delved into": "read, examined",
    "delving into": "reading, examining",
    "when it comes to": "for",
    "in the event that": "if",
    "due to the fact that": "because",
    "as needed": "state the condition",
    "as necessary": "state the condition",
    "and/or": "pick one, or write 'X, or Y, or both'",
    "gracefully handle": "say what it does",
    "gracefully handles": "say what it does",
    "gracefully handled": "say what it did",
    "out of the box": "by default",
    "under the hood": "internally",
    "blazingly fast": "fast (give the number)",
    "streamline": "make simpler, make faster",
    "streamlines": "make simpler, make faster",
    "streamlined": "made simpler, made faster",
    "plethora": "many",
    "myriad": "many",
    "address the issue": "corrects the fault, removes the error",
    "addresses the issue": "corrects the fault, removes the error",
    "addressed the issue": "corrected the fault, removed the error",
    "tackle": "corrects the fault, removes the error",
    "tackles": "corrects the fault, removes the error",
    "tackled": "corrected the fault, removed the error",
    "however": "but",
    "therefore": "thus, as a result",
    "since": "because",
    "any": "delete or restructure",
    "now": "at this time (or delete)",
    "need to": "must (or imperative / 'it is necessary to')",
    "needs to": "must (or imperative / 'it is necessary to')",
    "have to": "must (or imperative / 'it is necessary to')",
    "has to": "must (or imperative / 'it is necessary to')",
    "had to": "must (or imperative / 'it was necessary to')",
    "perform": "do",
    "performs": "do",
    "performed": "did",
    "insert": "put",
    "inserts": "put",
    "inserted": "put",
    "reach": "get, get to",
    "reaches": "get, get to",
    "reached": "got, got to",
    "avoid": "prevent",
    "avoids": "prevent",
    "avoided": "prevented",
    "repeat": "do ... again",
    "repeats": "do ... again",
    "repeated": "did ... again",
    "acceptable": "permitted (or give the limit)",
}

_STE_WORD_SWAP_RE = _hyphen_safe_pattern(STE_WORD_SWAPS.keys())
_SINCE_PRE_RE = re.compile(r"\bever\s+$", re.IGNORECASE)
_SINCE_POST_RE = re.compile(
    r"^\s+(?:\d{4}\b|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
    r"(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b|"
    r"(?:then|last|yesterday)\b)",
    re.IGNORECASE,
)
_REPEATED_PRE_RE = re.compile(
    r"\b(?:a|an|the|this|that|these|those|my|your|our|their|its|his|her|"
    r"of|for|with|from|in|on|by|and|or|to|no|many|multiple|several)\s+$",
    re.IGNORECASE,
)
_REPEATED_FOLLOWING_WORD_RE = re.compile(r"^\s+[A-Za-z]")
_REPEATED_VERB_OBJ_RE = re.compile(
    r"^\s+(?:the|a|an|it|this|that|these|those|them|him|her|"
    r"my|your|our|their|its|his|each|every|all|both|some|any|no|"
    r"to|until|if|when|what)\b",
    re.IGNORECASE,
)


def _check_ste_word_swap(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _STE_WORD_SWAP_RE.finditer(line):
            matched = m.group(0)
            key = matched.lower()
            if key == "since" and (
                _SINCE_PRE_RE.search(line[:m.start()])
                or _SINCE_POST_RE.match(line[m.end():])
            ):
                continue
            if (
                key == "repeated"
                and _REPEATED_PRE_RE.search(line[:m.start()])
                and _REPEATED_FOLLOWING_WORD_RE.match(line[m.end():])
                and not _REPEATED_VERB_OBJ_RE.match(line[m.end():])
            ):
                continue
            replacement = STE_WORD_SWAPS[key]
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/word-swap",
                    message=f"Replace '{matched}' with '{replacement}' (STE Word swaps, recurring errors).",
                    fix=f"Use '{replacement}'.",
                )
            )
    return findings


_ABOVE_BELOW_RE = re.compile(
    r"\bthe\s+(?:example|section|table|list|step|figure|diagram)s?\s+(?:above|below)\b",
    re.IGNORECASE,
)


def _check_ste_above_below(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _ABOVE_BELOW_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/above-below",
                    message=f"Directional reference '{m.group(0)}' (STE Recurring errors).",
                    fix="Name the target, or write '...that follows'.",
                )
            )
    return findings


_COMPLETE_ADJ_RE = re.compile(
    r"\b(?:is|are|was|were|be|becomes?|became)\s+complete\b",
    re.IGNORECASE,
)


def _check_ste_complete_adj(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _COMPLETE_ADJ_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/complete-adj",
                    message=f"'{m.group(0)}' uses 'complete' as an adjective (STE Recurring errors).",
                    fix="Use 'completed', 'full', or 'finished'.",
                )
            )
    return findings


_TRAILING_COND_RE = re.compile(r"\b(?:if|when)\b", re.IGNORECASE)
_HAS_WORD_RE = re.compile(r"[A-Za-z0-9\uE000]")
_AS_IF_RE = re.compile(r"\bas\s+$", re.IGNORECASE)
_LEADING_LIST_MARKER_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")


def _check_ste_trailing_condition(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    dm = config.done_marker.strip()
    for block in doc.blocks:
        if block.kind not in ("paragraph", "list_item", "blockquote"):
            continue
        for sent_text, sent_start, _, b_starts, src_lines in _block_sentence_locations(block, use_wordcount=False):
            masked_sent = "\n".join(_mask_wordcount_line(line) for line in sent_text.split("\n"))
            lm = _LEADING_LIST_MARKER_RE.match(masked_sent)
            marker_end = lm.end() if lm else 0
            if dm:
                after_marker = masked_sent[marker_end:]
                stripped_after = after_marker.lstrip()
                if stripped_after.lower().startswith(dm.lower()):
                    rest = stripped_after[len(dm):]
                    if not rest or not (rest[0].isalnum() or rest[0] == "_"):
                        ws_len = len(after_marker) - len(stripped_after)
                        marker_end += ws_len + len(dm)
            for m in _TRAILING_COND_RE.finditer(masked_sent):
                if m.start() < marker_end:
                    continue
                prefix = masked_sent[marker_end:m.start()]
                if not _HAS_WORD_RE.search(prefix):
                    continue
                if m.group(0).lower() == "if" and _AS_IF_RE.search(prefix):
                    continue
                doc_line, doc_col = _pos_to_doc_coords(sent_start + m.start(), b_starts, src_lines)
                findings.append(
                    Finding(
                        path=doc.path,
                        line=doc_line,
                        col=doc_col,
                        severity="warning",
                        rule="ste/trailing-condition",
                        message=f"Trailing condition '{m.group(0)}' in mid-sentence (STE 5.4).",
                        fix="Put the condition at the start of the sentence before the command, followed by a comma.",
                    )
                )
    return findings


def _check_ste_sentence_length(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for block in doc.blocks:
        if block.kind not in ("paragraph", "list_item", "blockquote"):
            continue
        for sent_text, sent_start, _, b_starts, src_lines in _block_sentence_locations(block, use_wordcount=True):
            wc = count_words(sent_text, already_masked=True)
            if wc > 25:
                doc_line, doc_col = _pos_to_doc_coords(sent_start, b_starts, src_lines)
                findings.append(
                    Finding(
                        path=doc.path,
                        line=doc_line,
                        col=doc_col,
                        severity="error",
                        rule="ste/sentence-length",
                        message=f"Sentence has {wc} words (limit 25; STE 6.3).",
                        fix="Split into shorter sentences (25 words descriptive, 20 words procedural).",
                    )
                )
            elif wc > 20 and block.kind == "list_item" and block.ordered:
                doc_line, doc_col = _pos_to_doc_coords(sent_start, b_starts, src_lines)
                findings.append(
                    Finding(
                        path=doc.path,
                        line=doc_line,
                        col=doc_col,
                        severity="warning",
                        rule="ste/sentence-length",
                        message=f"Numbered list item sentence has {wc} words (procedural limit 20; STE 5.1).",
                        fix="Shorten or split the procedural sentence to 20 words or fewer.",
                    )
                )
    return findings


def _check_ste_paragraph_length(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for block in doc.blocks:
        if block.kind != "paragraph" or not block.wc_lines:
            continue
        text = "\n".join(t for _, _, t in block.wc_lines)
        sents = split_sentences(text)
        if len(sents) > 6:
            first_line, first_col, first_text = block.lines[0]
            lead_ws = len(first_text) - len(first_text.lstrip())
            findings.append(
                Finding(
                    path=doc.path,
                    line=first_line,
                    col=first_col + lead_ws,
                    severity="error",
                    rule="ste/paragraph-length",
                    message=f"Paragraph has {len(sents)} sentences (limit 6; STE 6.6).",
                    fix="Split into smaller paragraphs of at most 6 sentences.",
                )
            )
    return findings


def _check_ste_list_item_case(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for block in doc.blocks:
        if block.kind != "list_item" or not block.lines:
            continue
        line_num, base_col, text = block.lines[0]
        idx = 0
        n = len(text)
        while idx < n and (text[idx].isspace() or text[idx] in "*_"):
            idx += 1
        if idx < n and "a" <= text[idx] <= "z":
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_num,
                    col=base_col + idx,
                    severity="error",
                    rule="ste/list-item-case",
                    message="List item starts with a lowercase letter (STE 4.3).",
                    fix="Start the list item with an uppercase letter.",
                )
            )
    return findings


def _check_ste_list_item_punct(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for block in doc.blocks:
        if block.kind != "list_item" or not block.lines:
            continue
        for line_num, base_col, text in reversed(block.lines):
            stripped = text.rstrip()
            if not stripped:
                continue
            last_ch = stripped[-1]
            if last_ch == "," or (last_ch == ";" and not _HTML_ENTITY_END_RE.search(stripped)):
                findings.append(
                    Finding(
                        path=doc.path,
                        line=line_num,
                        col=base_col + len(stripped) - 1,
                        severity="error",
                        rule="ste/list-item-punct",
                        message=f"List item ends with '{last_ch}' (STE 4.3).",
                        fix="Remove trailing comma or semicolon (use a period only for a full sentence).",
                    )
                )
            break
    return findings


def _check_ste_list_lead_in(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for idx, block in enumerate(doc.blocks):
        if block.kind != "list_item" or idx == 0:
            continue
        prev = doc.blocks[idx - 1]
        if prev.kind != "paragraph" or not prev.lines:
            continue
        # Count blank lines between prev.end_line and block.start_line (ignoring masked comments)
        blank_count = 0
        if doc.line_kind:
            for ln in range(prev.end_line + 1, block.start_line):
                lk = doc.line_kind[ln - 1]
                if lk == "blank":
                    blank_count += 1
        else:
            blank_count = block.start_line - prev.end_line - 1
        if blank_count > 1:
            continue
        lead_text = " ".join(t.strip() for _, _, t in prev.lines if t.strip()).rstrip("*_ ")
        if lead_text and not lead_text.endswith(":"):
            findings.append(
                Finding(
                    path=doc.path,
                    line=block.start_line,
                    col=block.indent + 1,
                    severity="warning",
                    rule="ste/list-lead-in",
                    message="List lead-in paragraph does not end with ':' (STE 4.3).",
                    fix="End the lead-in paragraph with a colon ':'.",
                )
            )
    return findings


BUILTIN_SYNONYM_GROUPS: list[list[str]] = [
    ["check", "verify", "confirm", "ensure"],
    ["config", "configuration", "settings", "options"],
    ["run", "execute"],
    ["delete", "drop", "destroy"],
]


def _check_ste_synonym_rotation(doc: Document, config: Config) -> Iterable[Finding]:
    groups = [g for g in BUILTIN_SYNONYM_GROUPS + config.synonym_groups if len([w for w in g if w.strip()]) >= 2]
    findings: list[Finding] = []
    for group in groups:
        terms = [w.strip() for w in group if w.strip()]
        pattern = _hyphen_safe_pattern(terms)
        first_member: str | None = None
        first_line = 0
        reported = False
        for line_idx, line in enumerate(doc.masked_lines):
            for m in pattern.finditer(line):
                matched = m.group(0)
                norm = matched.lower()
                if first_member is None:
                    first_member = norm
                    first_line = line_idx + 1
                elif norm != first_member:
                    findings.append(
                        Finding(
                            path=doc.path,
                            line=line_idx + 1,
                            col=m.start() + 1,
                            severity="error",
                            rule="ste/synonym-rotation",
                            message=f"Synonym rotation: '{matched}' conflicts with '{first_member}' on line {first_line} (STE 1.11, 9.4).",
                            fix=f"Use '{first_member}' consistently throughout the document.",
                        )
                    )
                    reported = True
                    break
            if reported:
                break
    return findings


BRITISH_TO_AMERICAN: dict[str, str] = {
    "behaviour": "behavior",
    "behaviours": "behaviors",
    "colour": "color",
    "colours": "colors",
    "coloured": "colored",
    "colouring": "coloring",
    "favour": "favor",
    "favours": "favors",
    "favourable": "favorable",
    "favourite": "favorite",
    "flavour": "flavor",
    "flavours": "flavors",
    "harbour": "harbor",
    "honour": "honor",
    "honours": "honors",
    "humour": "humor",
    "labour": "labor",
    "labours": "labors",
    "neighbour": "neighbor",
    "neighbours": "neighbors",
    "odour": "odor",
    "rumour": "rumor",
    "tumour": "tumor",
    "vapour": "vapor",
    "vigour": "vigor",
    "analyse": "analyze",
    "analysed": "analyzed",
    "analysing": "analyzing",
    "apologise": "apologize",
    "apologised": "apologized",
    "authorise": "authorize",
    "authorised": "authorized",
    "categorise": "categorize",
    "categorised": "categorized",
    "customise": "customize",
    "customised": "customized",
    "emphasise": "emphasize",
    "emphasised": "emphasized",
    "finalise": "finalize",
    "finalised": "finalized",
    "initialise": "initialize",
    "initialised": "initialized",
    "initialising": "initializing",
    "minimise": "minimize",
    "minimised": "minimized",
    "maximise": "maximize",
    "maximised": "maximized",
    "normalise": "normalize",
    "normalised": "normalized",
    "optimise": "optimize",
    "optimised": "optimized",
    "optimising": "optimizing",
    "organise": "organize",
    "organised": "organized",
    "organising": "organizing",
    "prioritise": "prioritize",
    "prioritised": "prioritized",
    "realise": "realize",
    "realised": "realized",
    "recognise": "recognize",
    "recognised": "recognized",
    "serialise": "serialize",
    "serialised": "serialized",
    "specialise": "specialize",
    "specialised": "specialized",
    "standardise": "standardize",
    "standardised": "standardized",
    "summarise": "summarize",
    "summarised": "summarized",
    "synchronise": "synchronize",
    "synchronised": "synchronized",
    "visualise": "visualize",
    "visualised": "visualized",
    "calibre": "caliber",
    "centre": "center",
    "centres": "centers",
    "centred": "centered",
    "fibre": "fiber",
    "kilometre": "kilometer",
    "kilometres": "kilometers",
    "litre": "liter",
    "litres": "liters",
    "metre": "meter",
    "metres": "meters",
    "theatre": "theater",
    "defence": "defense",
    "licence": "license",
    "licences": "licenses",
    "offence": "offense",
    "pretence": "pretense",
    "aeroplane": "airplane",
    "aluminium": "aluminum",
    "artefact": "artifact",
    "artefacts": "artifacts",
    "cancelled": "canceled",
    "cancelling": "canceling",
    "cheque": "check",
    "cheques": "checks",
    "counselled": "counseled",
    "counselling": "counseling",
    "enquire": "inquire",
    "enquiry": "inquiry",
    "enrol": "enroll",
    "fulfil": "fulfill",
    "fulfilment": "fulfillment",
    "grey": "gray",
    "instalment": "installment",
    "judgement": "judgment",
    "labelled": "labeled",
    "labelling": "labeling",
    "leukaemia": "leukemia",
    "manoeuvre": "maneuver",
    "modelled": "modeled",
    "modelling": "modeling",
    "mould": "mold",
    "plough": "plow",
    "practise": "practice",
    "practised": "practiced",
    "programme": "program",
    "programmes": "programs",
    "skilful": "skillful",
    "storey": "story",
    "sulphur": "sulfur",
    "travelled": "traveled",
    "travelling": "traveling",
    "tyre": "tire",
    "tyres": "tires",
    "woollen": "woolen",
}
_BRITISH_SPELLING_RE = _hyphen_safe_pattern(BRITISH_TO_AMERICAN.keys())


def _check_ste_spelling(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _BRITISH_SPELLING_RE.finditer(line):
            matched = m.group(0)
            us = BRITISH_TO_AMERICAN[matched.lower()]
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/spelling",
                    message=f"'{matched}' is British spelling (STE 1.14).",
                    fix=f"Use '{us}'.",
                )
            )
    return findings


PHRASAL_VERBS: dict[str, str] = {
    "set up": "install, configure",
    "sets up": "installs, configures",
    "setting up": "installing, configuring",
    "go down": "decrease",
    "goes down": "decreases",
    "went down": "decreased",
    "going down": "decreasing",
    "go up": "increase",
    "goes up": "increases",
    "went up": "increased",
    "going up": "increasing",
    "find out": "discover, learn",
    "finds out": "discovers, learns",
    "found out": "discovered, learned",
    "carry out": "do, perform",
    "carries out": "does",
    "carried out": "did",
    "look into": "examine, investigate",
    "looks into": "examines",
    "looked into": "examined",
    "figure out": "find, determine",
    "figures out": "finds, determines",
    "figured out": "found, determined",
    "turn on": "enable, start",
    "turns on": "enables, starts",
    "turned on": "enabled, started",
    "turn off": "disable, stop",
    "turns off": "disables, stops",
    "turned off": "disabled, stopped",
    "shut down": "stop",
    "shuts down": "stops",
    "start up": "start",
    "starts up": "starts",
    "started up": "started",
    "bring up": "start, mention",
    "brings up": "starts, mentions",
    "brought up": "started, mentioned",
    "come up with": "create, propose",
    "comes up with": "creates, proposes",
    "came up with": "created, proposed",
    "put together": "build, assemble",
    "puts together": "builds, assembles",
    "break down": "split, fail",
    "breaks down": "splits, fails",
    "broke down": "failed",
    "clean up": "remove, delete",
    "cleans up": "removes, deletes",
    "cleaned up": "removed, deleted",
    "pick up": "collect, get",
    "picks up": "collects, gets",
    "picked up": "collected, got",
    "drop off": "deliver, decrease",
    "drops off": "delivers, decreases",
    "fill in": "enter, complete",
    "fills in": "enters",
    "filled in": "entered",
    "fill out": "complete",
    "fills out": "completes",
    "filled out": "completed",
    "point out": "note, show",
    "points out": "notes, shows",
    "pointed out": "noted, showed",
    "work out": "calculate, resolve",
    "works out": "calculates, resolves",
    "worked out": "calculated, resolved",
    "blow up": "fail, expand",
    "blew up": "failed, expanded",
    "spin up": "start, create",
    "spins up": "starts, creates",
    "spun up": "started, created",
    "tear down": "delete, remove",
    "tears down": "deletes, removes",
    "tore down": "deleted, removed",
    "wire up": "connect",
    "wires up": "connects",
    "wired up": "connected",
}
_PHRASAL_VERB_RE = _hyphen_safe_pattern(PHRASAL_VERBS.keys())


def _check_ste_phrasal_verb(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _PHRASAL_VERB_RE.finditer(line):
            matched = m.group(0)
            alt = PHRASAL_VERBS[matched.lower()]
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="warning",
                    rule="ste/phrasal-verb",
                    message=f"Phrasal verb '{matched}' (STE 9.3).",
                    fix=f"Use a single verb such as '{alt}'.",
                )
            )
    return findings


_PASSIVE_ED_EXCLUDE: set[str] = {
    "red", "bed", "shed", "sled", "hundred", "need", "speed", "seed", "feed",
    "proceed", "succeed", "exceed", "bleed", "breed", "weed", "creed", "deed",
    "greed", "heed", "reed", "steed", "naked", "wicked", "sacred",
}

IRREGULAR_PAST_PARTICIPLES: tuple[str, ...] = (
    "begun", "broken", "brought", "built", "caught", "chosen", "cut", "done",
    "drawn", "driven", "eaten", "fallen", "fed", "felt", "found", "forgotten",
    "forgiven", "frozen", "given", "gone", "grown", "held", "hidden", "hit",
    "hurt", "kept", "known", "laid", "led", "left", "lent", "let", "lost",
    "made", "meant", "met", "paid", "put", "read", "ridden", "risen", "run",
    "said", "seen", "sent", "set", "shaken", "shown", "shut", "sold", "sought",
    "spent", "split", "spoken", "spread", "stood", "stolen", "struck", "sung",
    "sunk", "sworn", "swept", "taken", "taught", "thrown", "told", "thought",
    "understood", "woken", "worn", "won", "written",
)

_PASSIVE_GUESS_RE = re.compile(
    r"\b(?:am|is|are|was|were|be|been|being)\s+"
    r"(?:(?:not|never|always|often|usually|also|already|only|still)\s+)?"
    r"(?:([a-z]+ed)|(?:" + "|".join(IRREGULAR_PAST_PARTICIPLES) + r"))\b",
    re.IGNORECASE,
)


def _check_ste_passive_guess(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _PASSIVE_GUESS_RE.finditer(line):
            ed_word = m.group(1)
            if ed_word and ed_word.lower() in _PASSIVE_ED_EXCLUDE:
                continue
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="warning",
                    rule="ste/passive-guess",
                    message=f"Possible passive voice '{m.group(0)}' (STE 3.6).",
                    fix="Use active voice (or 'you'/'we' as subject if the agent is unknown).",
                )
            )
    return findings


STRICT_VERBS: dict[str, str] = {
    "check": "make sure that, examine, or measure",
    "checks": "make sure that, examine, or measure",
    "checked": "made sure that, examined, or measured",
    "verify": "make sure that, examine, or measure",
    "verifies": "make sure that, examine, or measure",
    "verified": "made sure that, examined, or measured",
    "confirm": "make sure that, examine, or measure",
    "confirms": "make sure that, examine, or measure",
    "confirmed": "made sure that, examined, or measured",
    "ensure": "make sure that",
    "ensures": "make sure that",
    "ensured": "made sure that",
    "drop": "erase or remove",
    "drops": "erase or remove",
    "dropped": "erased or removed",
    "destroy": "erase or remove",
    "destroys": "erase or remove",
    "destroyed": "erased or removed",
    "run": "operate",
    "runs": "operates",
    "execute": "do",
    "executes": "does",
    "executed": "did",
    "display": "show",
    "displays": "shows",
    "displayed": "showed",
    "render": "make",
    "renders": "makes",
    "rendered": "made",
    "present": "give or show",
    "presents": "gives or shows",
    "presented": "gave or showed",
}

_STRICT_VERB_RE = _hyphen_safe_pattern(STRICT_VERBS.keys())
_STRICT_CHECK_NOUN_RE = re.compile(r"\b(?:a|an|the|this|that)\s+$", re.IGNORECASE)
_STRICT_RUN_NOUN_RE = re.compile(
    r"\b(?:a|an|the|this|that|each|one|per|first|next|dry)\s+$",
    re.IGNORECASE,
)
_STRICT_PRESENT_PRE_RE = re.compile(
    r"\b(?:simple|at|is|are|was|were|be|been|the|a|an|this|that)\s+$",
    re.IGNORECASE,
)
_STRICT_PRESENT_POST_RE = re.compile(r"^\s+(?:tense|perfect)\b", re.IGNORECASE)


def _check_ste_strict_verb(doc: Document, config: Config) -> Iterable[Finding]:
    if not config.strict:
        return []
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _STRICT_VERB_RE.finditer(line):
            matched = m.group(0)
            key = matched.lower()
            if key == "check" and _STRICT_CHECK_NOUN_RE.search(line[:m.start()]):
                continue
            if key == "run" and _STRICT_RUN_NOUN_RE.search(line[:m.start()]):
                continue
            if key == "present" and (
                _STRICT_PRESENT_PRE_RE.search(line[:m.start()])
                or _STRICT_PRESENT_POST_RE.match(line[m.end():])
            ):
                continue
            replacement = STRICT_VERBS[key]
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="error",
                    rule="ste/strict-verb",
                    message=f"Rejected strict-mode verb '{matched}' (STE Dictionary rulings).",
                    fix=f"Use '{replacement}'.",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Rules: agent pack (writing-for-agents)
# ---------------------------------------------------------------------------

_SKILL_NAME_RE = re.compile(r"^[a-z0-9-]+$")


def _is_skill_md(doc: Document) -> bool:
    return doc.path != "-" and Path(doc.path).name == "SKILL.md"


def _check_agent_frontmatter(doc: Document, config: Config) -> Iterable[Finding]:
    if not _is_skill_md(doc):
        return []
    if doc.frontmatter is None:
        return [
            Finding(
                path=doc.path,
                line=1,
                col=1,
                severity="error",
                rule="agent/frontmatter",
                message="SKILL.md is missing YAML frontmatter (writing-for-agents: Skill mechanics).",
                fix="Add '---' YAML frontmatter with 'name' and 'description'.",
            )
        ]

    findings: list[Finding] = []
    name = doc.frontmatter.get("name")
    name_line = doc.frontmatter_lines.get("name", 1)
    if not isinstance(name, str) or not name.strip():
        findings.append(
            Finding(
                path=doc.path,
                line=name_line,
                col=1,
                severity="error",
                rule="agent/frontmatter",
                message="SKILL.md frontmatter requires non-empty 'name' (writing-for-agents: Skill mechanics).",
                fix="Add 'name: <skill-folder-name>' to frontmatter.",
            )
        )
    else:
        if not _SKILL_NAME_RE.fullmatch(name):
            findings.append(
                Finding(
                    path=doc.path,
                    line=name_line,
                    col=1,
                    severity="error",
                    rule="agent/frontmatter",
                    message=f"Skill name '{name}' must match '^[a-z0-9-]+$' (writing-for-agents: Skill mechanics).",
                    fix="Use only lowercase letters, digits, and hyphens in 'name'.",
                )
            )
        parent_name = Path(doc.path).parent.name
        if parent_name and parent_name not in (".", "..") and name != parent_name:
            findings.append(
                Finding(
                    path=doc.path,
                    line=name_line,
                    col=1,
                    severity="error",
                    rule="agent/frontmatter",
                    message=f"Skill name '{name}' does not match folder name '{parent_name}' (writing-for-agents: Skill mechanics).",
                    fix=f"Set 'name: {parent_name}' or rename the parent folder.",
                )
            )

    desc = doc.frontmatter.get("description")
    desc_line = doc.frontmatter_lines.get("description", 1)
    if not isinstance(desc, str) or not desc.strip():
        findings.append(
            Finding(
                path=doc.path,
                line=desc_line,
                col=1,
                severity="error",
                rule="agent/frontmatter",
                message="SKILL.md frontmatter requires non-empty 'description' (writing-for-agents: Skill mechanics).",
                fix="Add a 'description' field to frontmatter.",
            )
        )
    return findings


def _check_agent_description_limit(doc: Document, config: Config) -> Iterable[Finding]:
    if not _is_skill_md(doc) or doc.frontmatter is None:
        return []
    desc = doc.frontmatter.get("description")
    if isinstance(desc, str) and len(desc) > 1024:
        return [
            Finding(
                path=doc.path,
                line=doc.frontmatter_lines.get("description", 1),
                col=1,
                severity="error",
                rule="agent/description-limit",
                message=f"Skill description is {len(desc)} characters (limit 1024; writing-for-agents: Skill spec).",
                fix="Shorten 'description' to 1024 characters or fewer.",
            )
        ]
    return []


_EXTERNAL_SCHEME_RE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|//)")


def _check_agent_broken_link(doc: Document, config: Config) -> Iterable[Finding]:
    if doc.path == "-":
        return []
    base_dir = Path(doc.path).parent
    findings: list[Finding] = []
    for link in doc.links:
        target = link.target.strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1].strip()
        if not target or target.startswith("#"):
            continue
        if _EXTERNAL_SCHEME_RE.match(target):
            continue
        target_path = target.split("#", 1)[0].split("?", 1)[0].strip()
        if not target_path:
            continue
        resolved = base_dir / target_path
        if not resolved.exists():
            findings.append(
                Finding(
                    path=doc.path,
                    line=link.line,
                    col=link.col,
                    severity="error",
                    rule="agent/broken-link",
                    message=f"Broken relative link '{link.target}' (writing-for-agents: Context pointers).",
                    fix="Fix the link target or create the missing file.",
                )
            )
    return findings


def _check_agent_user_invoked_triggers(doc: Document, config: Config) -> Iterable[Finding]:
    if not _is_skill_md(doc) or doc.frontmatter is None:
        return []
    if doc.frontmatter.get("disable-model-invocation") is not True:
        return []
    desc = doc.frontmatter.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return []
    has_use_when = "use when" in desc.lower()
    sents = split_sentences(desc)
    if has_use_when or len(sents) > 1:
        return [
            Finding(
                path=doc.path,
                line=doc.frontmatter_lines.get("description", 1),
                col=1,
                severity="warning",
                rule="agent/user-invoked-triggers",
                message="User-invoked skill ('disable-model-invocation: true') has 'Use when' or multiple sentences in description (writing-for-agents: Skill mechanics).",
                fix="Write a one-sentence human-facing summary without trigger branches.",
            )
        ]
    return []


def _check_agent_description_length(doc: Document, config: Config) -> Iterable[Finding]:
    if not _is_skill_md(doc) or doc.frontmatter is None:
        return []
    if doc.frontmatter.get("disable-model-invocation") is True:
        return []
    desc = doc.frontmatter.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return []
    wc = count_words(desc)
    if wc > 60:
        return [
            Finding(
                path=doc.path,
                line=doc.frontmatter_lines.get("description", 1),
                col=1,
                severity="warning",
                rule="agent/description-length",
                message=f"Model-invoked skill description has {wc} words (limit 60; writing-for-agents: The two loads).",
                fix="Prune the always-loaded description to 60 words or fewer.",
            )
        ]
    return []


_STEP_HEADING_RE = re.compile(r"^(?:Step\s+\d+\b|\d+\.\s+)", re.IGNORECASE)


def _check_agent_step_done(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    marker_lower = config.done_marker.lower()
    headings = [b for b in doc.blocks if b.kind == "heading" and b.lines]
    n_lines = len(doc.masked_lines)

    for idx, heading in enumerate(headings):
        heading_text = heading.lines[0][2].strip()
        if not _STEP_HEADING_RE.match(heading_text):
            continue
        section_end = n_lines
        for next_h in headings[idx + 1:]:
            if next_h.level <= heading.level:
                section_end = next_h.start_line - 1
                break
        section_text = "\n".join(doc.masked_lines[heading.end_line:section_end]).lower()
        if marker_lower not in section_text:
            findings.append(
                Finding(
                    path=doc.path,
                    line=heading.start_line,
                    col=1,
                    severity="warning",
                    rule="agent/step-done",
                    message=f"Section '{heading_text}' has no '{config.done_marker}' completion criterion (writing-for-agents: Completion criteria).",
                    fix=f"Add a '{config.done_marker} ...' line to this step.",
                )
            )
    return findings


_PROHIBITION_RE = re.compile(r"\b(?:do\s+not|don['\u2019]t|never|avoid)\b", re.IGNORECASE)


def _check_agent_negation_density(doc: Document, config: Config) -> Iterable[Finding]:
    total_sentences = 0
    prohibition_lines: list[int] = []
    for block in doc.blocks:
        if block.kind not in ("paragraph", "list_item", "blockquote"):
            continue
        for sent_text, sent_start, _, b_starts, src_lines in _block_sentence_locations(block, use_wordcount=False):
            total_sentences += 1
            if _PROHIBITION_RE.search(sent_text):
                doc_line, _ = _pos_to_doc_coords(sent_start, b_starts, src_lines)
                prohibition_lines.append(doc_line)

    if total_sentences > 0 and len(prohibition_lines) * 10 > total_sentences:
        lines_str = ", ".join(str(ln) for ln in prohibition_lines)
        return [
            Finding(
                path=doc.path,
                line=1,
                col=1,
                severity="warning",
                rule="agent/negation-density",
                message=(
                    f"High negation density: {len(prohibition_lines)} of {total_sentences} "
                    f"sentences are prohibitions on lines {lines_str} (writing-for-agents: Negation)."
                ),
                fix="State the positive target behavior instead of prohibitions.",
            )
        ]
    return []


AGENT_NO_OPS: tuple[str, ...] = (
    "be thorough",
    "be careful",
    "make sure to",
    "it is important to",
    "remember to",
    "carefully",
)
_AGENT_NO_OP_RE = _hyphen_safe_pattern(AGENT_NO_OPS)


def _check_agent_no_op(doc: Document, config: Config) -> Iterable[Finding]:
    findings: list[Finding] = []
    for line_idx, line in enumerate(doc.masked_lines):
        for m in _AGENT_NO_OP_RE.finditer(line):
            findings.append(
                Finding(
                    path=doc.path,
                    line=line_idx + 1,
                    col=m.start() + 1,
                    severity="warning",
                    rule="agent/no-op",
                    message=f"Agent no-op '{m.group(0)}' (writing-for-agents: No-ops).",
                    fix="Delete the no-op or replace it with a concrete, checkable action.",
                )
            )
    return findings


def _check_agent_sprawl(doc: Document, config: Config) -> Iterable[Finding]:
    if not _is_skill_md(doc):
        return []
    n_lines = len(doc.lines)
    n_words = len(doc.raw_text.split())
    if n_lines > 500 or n_words > 5000:
        return [
            Finding(
                path=doc.path,
                line=1,
                col=1,
                severity="warning",
                rule="agent/sprawl",
                message=f"SKILL.md is sprawling ({n_lines} lines, {n_words} words; limits 500 lines / 5000 words; writing-for-agents: Sprawl).",
                fix="Move detailed reference material to separate files behind context pointers.",
            )
        ]
    return []


def _check_agent_folder_noop(doc: Document, config: Config) -> Iterable[Finding]:
    # Folder-level rules run once per skill folder via _run_folder_agent_checks.
    return []


RULES: list[Rule] = [
    Rule(
        id="lint/suppress-reason",
        severity="warning",
        packs={"lint"},
        source="bow-communication: Suppression",
        doc="bow-lint-disable* comment without ': <reason>'.",
        check=_check_suppress_reason,
    ),
    Rule(
        id="com/em-dash",
        severity="error",
        packs={"com"},
        source="bow-communication: Every message",
        doc="Em dash ('\u2014') used outside code.",
        check=_check_com_em_dash,
    ),
    Rule(
        id="com/flattery",
        severity="error",
        packs={"com"},
        source="bow-communication: Every message",
        doc="Flattery or sycophancy phrase (e.g. 'Great question', 'You're absolutely right').",
        check=_check_com_flattery,
    ),
    Rule(
        id="com/fake-empathy",
        severity="error",
        packs={"com"},
        source="bow-communication: Every message",
        doc="Fake empathy phrase (e.g. 'I'm terribly sorry', 'sorry for any inconvenience').",
        check=_check_com_fake_empathy,
    ),
    Rule(
        id="com/not-x-its-y",
        severity="warning",
        packs={"com"},
        source="bow-communication: Every message",
        doc="Contrastive 'it's not X, it's Y' or 'not just X, but Y' framing.",
        check=_check_com_not_x_its_y,
    ),
    Rule(
        id="com/closing-recap",
        severity="warning",
        packs={"com"},
        source="bow-communication: Every message",
        doc="Closing recap paragraph starting with 'In summary', 'To summarize', 'In short', 'Overall', or 'To recap'.",
        check=_check_com_closing_recap,
    ),
    Rule(
        id="com/long-list-item",
        severity="warning",
        packs={"com"},
        source="bow-communication: Every message",
        doc="List item whose own text exceeds 25 words.",
        check=_check_com_long_list_item,
    ),
    Rule(
        id="com/round-size",
        severity="error",
        packs={"com"},
        source="bow-communication: Asking questions",
        doc="More than 4 '\u2753' questions in one input.",
        check=_check_com_round_size,
    ),
    Rule(
        id="com/round-recommendation",
        severity="error",
        packs={"com"},
        source="bow-communication: Asking questions",
        doc="Question '\u2753' with no '\u27A1\uFE0F' line before the next '\u2753' or EOF.",
        check=_check_com_round_recommendation,
    ),
    # ste pack (simple-english)
    Rule(
        id="ste/contraction",
        severity="error",
        packs={"ste"},
        source="STE 4.2",
        doc="Contractions ('ll, 're, 've, n't, it's, pronoun+'s) are banned.",
        check=_check_ste_contraction,
    ),
    Rule(
        id="ste/perfect-tense",
        severity="error",
        packs={"ste"},
        source="STE 3.4",
        doc="Complex perfect-tense auxiliaries ('has been', 'have been', 'had been').",
        check=_check_ste_perfect_tense,
    ),
    Rule(
        id="ste/perfect-tense-guess",
        severity="warning",
        packs={"ste"},
        source="STE 3.4",
        doc="Possible present perfect ('has'/'have' + past participle).",
        check=_check_ste_perfect_tense_guess,
    ),
    Rule(
        id="ste/modal",
        severity="error",
        packs={"ste"},
        source="STE 3.2",
        doc="Unapproved modal verb ('should', 'would', 'may', 'might', 'could', 'shall').",
        check=_check_ste_modal,
    ),
    Rule(
        id="ste/progressive-passive",
        severity="error",
        packs={"ste"},
        source="STE 3.4, 3.5",
        doc="Progressive passive ('is being', 'are being', 'was being', 'were being').",
        check=_check_ste_progressive_passive,
    ),
    Rule(
        id="ste/ing-clause",
        severity="error",
        packs={"ste"},
        source="STE 3.5",
        doc="Trailing '-ing' verb clause (', making', ', allowing', ', enabling', ', ensuring').",
        check=_check_ste_ing_clause,
    ),
    Rule(
        id="ste/ing-clause-guess",
        severity="warning",
        packs={"ste"},
        source="STE 3.5",
        doc="Possible '-ing' verb clause after a comma.",
        check=_check_ste_ing_clause_guess,
    ),
    Rule(
        id="ste/semicolon",
        severity="error",
        packs={"ste"},
        source="STE 8.1",
        doc="Semicolon ';' is banned outside HTML entities.",
        check=_check_ste_semicolon,
    ),
    Rule(
        id="ste/latin-abbr",
        severity="error",
        packs={"ste"},
        source="STE GR-6",
        doc="Latin abbreviations ('e.g.', 'i.e.', 'etc.').",
        check=_check_ste_latin_abbr,
    ),
    Rule(
        id="ste/filler",
        severity="error",
        packs={"ste"},
        source="STE Checklist, word swaps",
        doc="Filler words and phrases that carry no measurable fact.",
        check=_check_ste_filler,
    ),
    Rule(
        id="ste/word-swap",
        severity="error",
        packs={"ste"},
        source="STE Word swaps, recurring errors",
        doc="Banned slop or recurring-error words with simpler replacements.",
        check=_check_ste_word_swap,
    ),
    Rule(
        id="ste/above-below",
        severity="error",
        packs={"ste"},
        source="STE Recurring errors",
        doc="Directional 'above'/'below' references ('the section above', 'the example below').",
        check=_check_ste_above_below,
    ),
    Rule(
        id="ste/complete-adj",
        severity="error",
        packs={"ste"},
        source="STE Recurring errors",
        doc="'complete' used as an adjective ('is complete', 'are complete').",
        check=_check_ste_complete_adj,
    ),
    Rule(
        id="ste/trailing-condition",
        severity="warning",
        packs={"ste"},
        source="STE 5.4",
        doc="Mid-sentence 'if' or 'when' condition instead of condition-first.",
        check=_check_ste_trailing_condition,
    ),
    Rule(
        id="ste/sentence-length",
        severity="error",
        packs={"ste"},
        source="STE 5.1, 6.3, 8.4-8.7",
        doc="Sentence exceeds 25 words (error) or 20 words in a numbered list item (warning).",
        check=_check_ste_sentence_length,
    ),
    Rule(
        id="ste/paragraph-length",
        severity="error",
        packs={"ste"},
        source="STE 6.6",
        doc="Prose paragraph exceeds 6 sentences.",
        check=_check_ste_paragraph_length,
    ),
    Rule(
        id="ste/list-item-case",
        severity="error",
        packs={"ste"},
        source="STE 4.3",
        doc="List item starts with a lowercase letter.",
        check=_check_ste_list_item_case,
    ),
    Rule(
        id="ste/list-item-punct",
        severity="error",
        packs={"ste"},
        source="STE 4.3",
        doc="List item ends with a comma or semicolon.",
        check=_check_ste_list_item_punct,
    ),
    Rule(
        id="ste/list-lead-in",
        severity="warning",
        packs={"ste"},
        source="STE 4.3",
        doc="Lead-in paragraph before a list does not end with a colon ':'.",
        check=_check_ste_list_lead_in,
    ),
    Rule(
        id="ste/synonym-rotation",
        severity="error",
        packs={"ste"},
        source="STE 1.11, 9.4",
        doc="Multiple synonym terms from the same concept group used in one file.",
        check=_check_ste_synonym_rotation,
    ),
    Rule(
        id="ste/spelling",
        severity="error",
        packs={"ste"},
        source="STE 1.14",
        doc="British English spelling instead of American English.",
        check=_check_ste_spelling,
    ),
    Rule(
        id="ste/phrasal-verb",
        severity="warning",
        packs={"ste"},
        source="STE 9.3",
        doc="Phrasal verb ('set up', 'find out', etc.) instead of a single verb.",
        check=_check_ste_phrasal_verb,
    ),
    Rule(
        id="ste/passive-guess",
        severity="warning",
        packs={"ste"},
        source="STE 3.6",
        doc="Possible passive voice ('be' + past participle).",
        check=_check_ste_passive_guess,
    ),
    Rule(
        id="ste/strict-verb",
        severity="error",
        packs={"ste"},
        source="STE Dictionary rulings",
        doc="Strict-mode rejected verbs (check, verify, confirm, ensure, drop, destroy, run, execute, display, render, present).",
        check=_check_ste_strict_verb,
    ),
    # agent pack (writing-for-agents)
    Rule(
        id="agent/frontmatter",
        severity="error",
        packs={"agent"},
        source="writing-for-agents: Skill mechanics",
        doc="SKILL.md requires valid YAML frontmatter with name matching '^[a-z0-9-]+$' and folder name, plus description.",
        check=_check_agent_frontmatter,
    ),
    Rule(
        id="agent/description-limit",
        severity="error",
        packs={"agent"},
        source="writing-for-agents: Skill spec",
        doc="SKILL.md frontmatter description must be 1024 characters or fewer.",
        check=_check_agent_description_limit,
    ),
    Rule(
        id="agent/broken-link",
        severity="error",
        packs={"agent"},
        source="writing-for-agents: Context pointers",
        doc="Relative Markdown link or image target does not exist on disk.",
        check=_check_agent_broken_link,
    ),
    Rule(
        id="agent/user-invoked-triggers",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: Skill mechanics",
        doc="User-invoked skill ('disable-model-invocation: true') with 'Use when' or >1 sentence in description.",
        check=_check_agent_user_invoked_triggers,
    ),
    Rule(
        id="agent/description-length",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: The two loads",
        doc="Model-invoked SKILL.md description exceeds 60 words.",
        check=_check_agent_description_length,
    ),
    Rule(
        id="agent/step-done",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: Completion criteria",
        doc="Step heading ('Step N' or 'N.') without a completion criterion ('Done when').",
        check=_check_agent_step_done,
    ),
    Rule(
        id="agent/negation-density",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: Negation",
        doc="More than 1 in 10 sentences is a prohibition ('do not', 'don't', 'never', 'avoid').",
        check=_check_agent_negation_density,
    ),
    Rule(
        id="agent/no-op",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: No-ops",
        doc="No-op instructions ('be thorough', 'be careful', 'make sure to', 'it is important to', 'remember to', 'carefully').",
        check=_check_agent_no_op,
    ),
    Rule(
        id="agent/duplicate",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: Single source of truth",
        doc="Normalized sentence of 8 or more words repeated across a skill folder.",
        check=_check_agent_folder_noop,
    ),
    Rule(
        id="agent/orphan-file",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: Context pointers",
        doc="Non-hidden file in a skill folder never named in SKILL.md.",
        check=_check_agent_folder_noop,
    ),
    Rule(
        id="agent/sprawl",
        severity="warning",
        packs={"agent"},
        source="writing-for-agents: Sprawl",
        doc="SKILL.md exceeds 500 lines or 5000 words.",
        check=_check_agent_sprawl,
    ),
]


# ---------------------------------------------------------------------------
# Document construction, profile detection, config, and linting API
# ---------------------------------------------------------------------------

def _build_document(text: str, path: str = "-") -> Document:
    raw_text = text.replace("\r\n", "\n")
    lines = raw_text.split("\n")
    frontmatter, frontmatter_lines, fm_end_line = _parse_frontmatter(lines)
    masked_lines, wordcount_lines, line_kind, links, suppressions = _mask_document(
        path, lines, fm_end_line
    )
    blocks = _parse_blocks(masked_lines, wordcount_lines, line_kind)
    return Document(
        path=path,
        raw_text=raw_text,
        lines=lines,
        masked_lines=masked_lines,
        wordcount_lines=wordcount_lines,
        frontmatter=frontmatter,
        frontmatter_lines=frontmatter_lines,
        frontmatter_end_line=fm_end_line,
        blocks=blocks,
        links=links,
        suppressions=suppressions,
        line_kind=line_kind,
    )


def detect_profile(path: str | Path) -> str:
    """Detect lint profile ('chat', 'doc', or 'skill') from path."""
    if str(path) == "-":
        return "chat"
    p = Path(path)
    if p.name in ("SKILL.md", "AGENTS.md", "CLAUDE.md"):
        return "skill"
    resolved = Path(os.path.abspath(p))
    cur = resolved.parent
    while True:
        if (cur / "SKILL.md").is_file():
            return "skill"
        if (cur / ".git").exists():
            break
        if cur == cur.parent:
            break
        cur = cur.parent
    return "doc"


def lint_text(
    text: str,
    profile: str,
    path: str = "-",
    config: Config | None = None,
) -> list[Finding]:
    """Lint raw Markdown/message text under the given profile."""
    if profile not in PROFILE_PACKS:
        raise ValueError(f"Unknown profile {profile!r}; expected one of {sorted(PROFILE_PACKS)}")
    cfg = config if config is not None else Config()
    doc = _build_document(text, path=path)
    active_packs = PROFILE_PACKS[profile]

    raw_findings: list[Finding] = []
    for rule in RULES:
        if not (rule.packs & active_packs):
            continue
        if rule.id in cfg.disable:
            continue
        raw_findings.extend(rule.check(doc, cfg))

    filtered = [
        f for f in raw_findings
        if f.rule not in cfg.disable and not doc.suppressions.is_suppressed(f.rule, f.line)
    ]
    filtered.sort(key=lambda f: (f.path, f.line, f.col, f.rule))
    return filtered


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

def _load_config_file(config_path: Path, cli_strict: bool = False) -> Config:
    try:
        raw = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Cannot read config file '{config_path}': {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Malformed JSON in '{config_path}': {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Config '{config_path}' must be a JSON object.")

    disable: set[str] = set()
    if "disable" in data:
        val = data["disable"]
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise ConfigError(f"'{config_path}': 'disable' must be a list of strings.")
        disable = set(val)

    synonym_groups: list[list[str]] = []
    if "synonymGroups" in data:
        val = data["synonymGroups"]
        if (
            not isinstance(val, list)
            or not all(isinstance(g, list) and all(isinstance(w, str) for w in g) for g in val)
        ):
            raise ConfigError(f"'{config_path}': 'synonymGroups' must be a list of lists of strings.")
        synonym_groups = [list(g) for g in val]

    done_marker = "Done when"
    if "doneMarker" in data:
        val = data["doneMarker"]
        if not isinstance(val, str) or not val.strip():
            raise ConfigError(f"'{config_path}': 'doneMarker' must be a non-empty string.")
        done_marker = val

    file_strict = False
    if "strict" in data:
        val = data["strict"]
        if not isinstance(val, bool):
            raise ConfigError(f"'{config_path}': 'strict' must be a boolean.")
        file_strict = val

    return Config(
        disable=disable,
        synonym_groups=synonym_groups,
        done_marker=done_marker,
        strict=file_strict or cli_strict,
    )


def _discover_config(start_dir: Path, cli_strict: bool) -> Config:
    cur = start_dir.resolve()
    while True:
        candidate = cur / ".bow-lint.json"
        if candidate.is_file():
            return _load_config_file(candidate, cli_strict=cli_strict)
        if cur == cur.parent:
            break
        cur = cur.parent
    return Config(strict=cli_strict)


# ---------------------------------------------------------------------------
# CLI & output formatting
# ---------------------------------------------------------------------------

def _collect_markdown_files(root_dir: Path) -> list[Path]:
    collected: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d != "__pycache__"
        )
        for fname in sorted(filenames):
            if fname.startswith(".") or not fname.endswith(".md"):
                continue
            collected.append(Path(dirpath) / fname)
    collected.sort(key=lambda p: str(p))
    return collected


def _format_text(findings: list[Finding], n_files: int) -> str:
    lines: list[str] = []
    n_errors = 0
    n_warnings = 0
    for f in findings:
        if f.severity == "error":
            n_errors += 1
        else:
            n_warnings += 1
        base = f"{f.path}:{f.line}:{f.col}: {f.severity} {f.rule}: {f.message}"
        if f.fix:
            base += f" Fix: {f.fix}"
        lines.append(base)
    file_word = "file" if n_files == 1 else "files"
    err_word = "error" if n_errors == 1 else "errors"
    warn_word = "warning" if n_warnings == 1 else "warnings"
    lines.append(f"{n_files} {file_word}, {n_errors} {err_word}, {n_warnings} {warn_word}.")
    return "\n".join(lines)


def _format_json(findings: list[Finding]) -> str:
    return json.dumps([asdict(f) for f in findings], indent=2)


def _normalize_sentence(raw_sent: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", raw_sent.lower())
    return " ".join(cleaned.split())


def _extract_raw_sentences(doc: Document) -> list[tuple[str, int, int]]:
    """Extract (raw_sentence_text, doc_line, doc_col) from prose/list/blockquote blocks."""
    results: list[tuple[str, int, int]] = []
    for block in doc.blocks:
        if block.kind not in ("paragraph", "list_item", "blockquote") or not block.lines:
            continue
        raw_block_lines: list[tuple[int, int, str]] = []
        for ln, base_col, masked_slice in block.lines:
            raw_line = doc.lines[ln - 1]
            raw_slice = raw_line[base_col - 1 : base_col - 1 + len(masked_slice)]
            raw_block_lines.append((ln, base_col, raw_slice))

        masked_text = "\n".join(t for _, _, t in block.lines)
        raw_text = "\n".join(t for _, _, t in raw_block_lines)
        block_line_starts = [0]
        for idx, ch in enumerate(masked_text):
            if ch == "\n":
                block_line_starts.append(idx + 1)

        for sent_text, lo, co in split_sentences(masked_text):
            start_in_block = block_line_starts[lo] + co
            raw_seg = raw_text[start_in_block : start_in_block + len(sent_text)]
            doc_line, doc_col = _pos_to_doc_coords(start_in_block, block_line_starts, raw_block_lines)
            results.append((raw_seg, doc_line, doc_col))
    return results


def _run_folder_agent_checks(
    skill_dir: Path,
    config: Config,
    skill_md_path: Path | None = None,
) -> list[Finding]:
    """Run folder-level agent checks (agent/duplicate, agent/orphan-file) once per skill folder."""
    findings: list[Finding] = []
    md_files = _collect_markdown_files(skill_dir)
    if skill_md_path is None:
        skill_md_path = skill_dir / "SKILL.md"

    # Load SKILL.md document if present
    skill_doc: Document | None = None
    if skill_md_path.is_file():
        try:
            skill_text = skill_md_path.read_text(encoding="utf-8")
            skill_doc = _build_document(skill_text, path=str(skill_md_path))
        except (OSError, UnicodeDecodeError):
            skill_doc = None

    # 1. agent/duplicate
    if "agent/duplicate" not in config.disable:
        seen_sentences: dict[str, tuple[str, int]] = {}
        for md_file in md_files:
            try:
                text = md_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            doc = _build_document(text, path=str(md_file))
            for raw_sent, doc_line, doc_col in _extract_raw_sentences(doc):
                norm = _normalize_sentence(raw_sent)
                if len(norm.split()) < 8:
                    continue
                if norm in seen_sentences:
                    first_path, first_line = seen_sentences[norm]
                    if not doc.suppressions.is_suppressed("agent/duplicate", doc_line):
                        findings.append(
                            Finding(
                                path=str(md_file),
                                line=doc_line,
                                col=doc_col,
                                severity="warning",
                                rule="agent/duplicate",
                                message=(
                                    f"Duplicate sentence (>= 8 words) already appears at "
                                    f"{first_path}:{first_line} (writing-for-agents: Single source of truth)."
                                ),
                                fix="Keep each rule or explanation in a single source of truth.",
                            )
                        )
                else:
                    seen_sentences[norm] = (str(md_file), doc_line)

    # 2. agent/orphan-file
    if (
        "agent/orphan-file" not in config.disable
        and skill_doc is not None
        and not skill_doc.suppressions.is_suppressed("agent/orphan-file", 1)
    ):
        raw_skill_text = skill_doc.raw_text
        for dirpath, dirnames, filenames in os.walk(skill_dir):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and d != "__pycache__"
            )
            for fname in sorted(filenames):
                if fname.startswith(".") or fname.endswith(".pyc") or fname == ".bow-lint.json":
                    continue
                file_path = Path(dirpath) / fname
                rel_path = file_path.relative_to(skill_dir).as_posix()
                if rel_path == "SKILL.md":
                    continue
                if rel_path not in raw_skill_text and fname not in raw_skill_text:
                    findings.append(
                        Finding(
                            path=str(skill_md_path),
                            line=1,
                            col=1,
                            severity="warning",
                            rule="agent/orphan-file",
                            message=f"Orphan file '{rel_path}' is never named in SKILL.md (writing-for-agents: Context pointers).",
                            fix="Add a context pointer to it in SKILL.md, or remove the unused file.",
                        )
                    )

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lint.py",
        description="Lint Markdown documents and chat messages for communication, STE, and agent rules.",
    )
    parser.add_argument("paths", nargs="*", metavar="PATHS", help="Files, folders, or '-' for stdin.")
    parser.add_argument("--profile", choices=("chat", "doc", "skill"), default=None, help="Override auto-detected profile.")
    parser.add_argument("--strict", action="store_true", help="Enable strict STE checks (ste/strict-verb).")
    parser.add_argument("--format", dest="fmt", choices=("text", "json"), default="text", help="Output format.")
    parser.add_argument("--config", metavar="FILE", default=None, help="Explicit .bow-lint.json path.")
    parser.add_argument("--list-rules", action="store_true", help="List all registered rules and exit.")

    args = parser.parse_args(argv)

    if args.list_rules:
        for rule in RULES:
            packs_str = ",".join(sorted(rule.packs))
            print(f"{rule.id} [{rule.severity}] ({packs_str}) [{rule.source}]: {rule.doc}")
        return 0

    explicit_config: Config | None = None
    if args.config is not None:
        cfg_path = Path(args.config)
        if not cfg_path.is_file():
            print(f"Error: config file not found: {args.config}", file=sys.stderr)
            return 2
        try:
            explicit_config = _load_config_file(cfg_path, cli_strict=args.strict)
        except ConfigError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    raw_paths = list(args.paths)
    if not raw_paths:
        if not sys.stdin.isatty():
            raw_paths = ["-"]
        else:
            parser.print_usage(sys.stderr)
            return 2

    all_findings: list[Finding] = []
    n_files = 0
    seen_skill_dirs: set[Path] = set()

    for raw_arg in raw_paths:
        if raw_arg == "-":
            try:
                cfg = explicit_config if explicit_config is not None else _discover_config(Path.cwd(), args.strict)
            except ConfigError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 2
            text = sys.stdin.read()
            profile = args.profile or detect_profile("-")
            all_findings.extend(lint_text(text, profile=profile, path="-", config=cfg))
            n_files += 1
            continue

        target = Path(raw_arg)
        if not target.exists():
            print(f"Error: path not found: {raw_arg}", file=sys.stderr)
            return 2

        if target.is_file():
            try:
                cfg = explicit_config if explicit_config is not None else _discover_config(target.resolve().parent, args.strict)
                text = target.read_text(encoding="utf-8")
            except (ConfigError, OSError, UnicodeDecodeError) as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 2
            profile = args.profile or detect_profile(target)
            all_findings.extend(lint_text(text, profile=profile, path=str(target), config=cfg))
            n_files += 1
            if target.name == "SKILL.md" and profile == "skill":
                resolved_dir = target.resolve().parent
                if resolved_dir not in seen_skill_dirs:
                    seen_skill_dirs.add(resolved_dir)
                    all_findings.extend(_run_folder_agent_checks(target.parent, cfg, skill_md_path=target))
        elif target.is_dir():
            md_files = _collect_markdown_files(target)
            for md_file in md_files:
                try:
                    cfg = explicit_config if explicit_config is not None else _discover_config(md_file.resolve().parent, args.strict)
                    text = md_file.read_text(encoding="utf-8")
                except (ConfigError, OSError, UnicodeDecodeError) as exc:
                    print(f"Error: {exc}", file=sys.stderr)
                    return 2
                profile = args.profile or detect_profile(md_file)
                all_findings.extend(lint_text(text, profile=profile, path=str(md_file), config=cfg))
                n_files += 1
                if md_file.name == "SKILL.md" and profile == "skill":
                    resolved_dir = md_file.resolve().parent
                    if resolved_dir not in seen_skill_dirs:
                        seen_skill_dirs.add(resolved_dir)
                        try:
                            dir_cfg = explicit_config if explicit_config is not None else _discover_config(resolved_dir, args.strict)
                        except ConfigError as exc:
                            print(f"Error: {exc}", file=sys.stderr)
                            return 2
                        all_findings.extend(_run_folder_agent_checks(md_file.parent, dir_cfg, skill_md_path=md_file))
        else:
            print(f"Error: unsupported path type: {raw_arg}", file=sys.stderr)
            return 2

    all_findings.sort(key=lambda f: (f.path, f.line, f.col, f.rule))
    if args.fmt == "json":
        print(_format_json(all_findings))
    else:
        print(_format_text(all_findings, n_files))

    return 1 if any(f.severity == "error" for f in all_findings) else 0


if __name__ == "__main__":
    sys.exit(main())
