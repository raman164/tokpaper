# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Prometheus text exposition format parser and a small label-aware sum helper."""
import math

__all__ = ["parse_prometheus", "metric_sum"]

_METRIC_RE = None


def _get_re():
    global _METRIC_RE
    if _METRIC_RE is None:
        import re
        # metric name, optional {labels}, value, optional timestamp; malformed lines simply don't match.
        _METRIC_RE = re.compile(
            r'^([a-zA-Z_:][a-zA-Z0-9_:]*)'          # metric name
            r'(?:\{([^{}]*)\})?'                     # optional label block (no nested braces)
            r'\s+'
            r'([^\s]+)'                              # value token
            r'(?:\s+([^\s]+))?\s*$'                  # optional timestamp
        )
    return _METRIC_RE


def _parse_labels(block):
    """Parse a Prometheus label block; returns dict or None on malformed input.

    Handles escaped quotes/backslashes and commas inside quoted values.
    """
    labels = {}
    i = 0
    n = len(block)
    while i < n:
        # skip whitespace and commas between pairs
        while i < n and block[i] in " ,\t":
            i += 1
        if i >= n:
            break
        # label name
        start = i
        while i < n and (block[i].isalnum() or block[i] in "_:"):
            i += 1
        if i == start:
            return None
        name = block[start:i]
        # skip whitespace then expect '='
        while i < n and block[i] in " \t":
            i += 1
        if i >= n or block[i] != "=":
            return None
        i += 1
        while i < n and block[i] in " \t":
            i += 1
        if i >= n or block[i] != '"':
            return None
        i += 1
        # quoted value with escapes
        value_chars = []
        closed = False
        while i < n:
            ch = block[i]
            if ch == "\\":
                if i + 1 >= n:
                    return None
                nxt = block[i + 1]
                value_chars.append(nxt)
                i += 2
                continue
            if ch == '"':
                closed = True
                i += 1
                break
            value_chars.append(ch)
            i += 1
        if not closed:
            return None
        labels[name] = "".join(value_chars)
    return labels


def _parse_value(tok):
    """Parse a Prometheus value token; returns float or None if unparsable."""
    if tok in ("NaN",):
        return float("nan")
    if tok == "+Inf":
        return math.inf
    if tok == "-Inf":
        return -math.inf
    try:
        return float(tok)
    except ValueError:
        return None


def parse_prometheus(text):
    """Parse Prometheus text exposition into {metric_name: [(labels_dict, value), ...]}.

    Comment ('#') lines and blanks are skipped; malformed lines are skipped.
    Trailing timestamps are ignored. Values keep NaN/Inf as floats.
    """
    result = {}
    rx = _get_re()
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = rx.match(s)
        if not m:
            continue
        name, label_block, value_tok, _ts = m.group(1), m.group(2), m.group(3), m.group(4)
        if label_block is not None:
            labels = _parse_labels(label_block)
            if labels is None:
                continue
        else:
            labels = {}
        value = _parse_value(value_tok)
        if value is None:
            continue
        result.setdefault(name, []).append((labels, value))
    return result


def metric_sum(parsed, name, **labels):
    """Sum sample values of `name` whose labels contain all given label=value pairs.

    Returns None when no sample matches. Extra labels on the sample are allowed.
    """
    samples = parsed.get(name)
    if not samples:
        return None
    total = None
    for lab, value in samples:
        if all(lab.get(k) == v for k, v in labels.items()):
            total = value if total is None else total + value
    return total
