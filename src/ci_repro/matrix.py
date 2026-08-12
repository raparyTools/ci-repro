"""Expand a job's `strategy.matrix`, match it to a specific run/job, and
substitute the resulting `${{ matrix.x }}` expressions through the job.

This implements the subset of GitHub Actions matrix semantics that shows up
in practice: cartesian product of explicit axes, `include:` entries that
either extend a matching combination or add a wholly new one, and `exclude:`
entries that drop matching combinations. The full expression language
(`${{ }}` with functions, contexts other than matrix, etc.) is out of scope
-- this only understands `matrix.<key>` references, since that's what
determines *which* environment to reproduce.
"""
from __future__ import annotations

import re
from typing import Any

_EXPR_RE = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")
_MATRIX_REF_RE = re.compile(r"^matrix\.([A-Za-z0-9_-]+)$")


def expand_matrix(strategy: dict[str, Any]) -> list[dict[str, Any]]:
    matrix = strategy.get("matrix")
    if not isinstance(matrix, dict):
        return [{}]

    include = matrix.get("include", []) or []
    exclude = matrix.get("exclude", []) or []
    axes = {k: v for k, v in matrix.items() if k not in ("include", "exclude") and isinstance(v, list)}

    combos: list[dict[str, Any]] = [{}]
    for key, values in axes.items():
        combos = [dict(c, **{key: v}) for c in combos for v in values]

    if not axes and include:
        # include-only matrix (like pytest's `name:` + fully-specified include)
        combos = []

    for inc in include:
        if not isinstance(inc, dict):
            continue
        merged = False
        for combo in combos:
            if all(combo.get(k) == v for k, v in inc.items() if k in combo):
                combo.update(inc)
                merged = True
        if not merged:
            combos.append(dict(inc))

    def excluded(combo: dict[str, Any]) -> bool:
        for exc in exclude:
            if isinstance(exc, dict) and all(combo.get(k) == v for k, v in exc.items()):
                return True
        return False

    return [c for c in combos if not excluded(c)]


def render_job_display_name(job_key: str, combo: dict[str, Any], axis_order: list[str]) -> str:
    """Mimic GitHub's auto-generated job name: `key (axis1, axis2, ...)`."""
    if not combo:
        return job_key
    values = [str(combo[k]) for k in axis_order if k in combo]
    if not values:
        return job_key
    return f"{job_key} ({', '.join(values)})"


def match_combination(
    job_key: str, strategy: dict[str, Any] | None, job_display_name: str
) -> dict[str, Any]:
    """Find which matrix combination produced `job_display_name`."""
    if not strategy:
        return {}
    matrix = strategy.get("matrix")
    if not isinstance(matrix, dict):
        return {}

    combos = expand_matrix(strategy)
    if len(combos) == 1:
        return combos[0]

    axis_order = [k for k in matrix.keys() if k not in ("include", "exclude") and isinstance(matrix[k], list)]
    if not axis_order and matrix.get("include"):
        # include-only matrix: axis order is whatever key first differs, but
        # in practice these declare a `name` field precisely so it can be
        # used as the display key -- fall back to that.
        axis_order = ["name"] if any("name" in c for c in combos) else list(combos[0].keys())[:1]

    for combo in combos:
        if render_job_display_name(job_key, combo, axis_order) == job_display_name:
            return combo

    # fall back: try matching just by whether every combo value appears
    # as a substring of the display name (handles hand-written `name:` templates)
    for combo in combos:
        if all(str(v) in job_display_name for v in combo.values()):
            return combo

    return {}


def substitute(value: Any, combo: dict[str, Any]) -> Any:
    """Recursively replace `${{ matrix.x }}` tokens in strings/dicts/lists."""
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            expr = m.group(1)
            ref = _MATRIX_REF_RE.match(expr)
            if ref and ref.group(1) in combo:
                return str(combo[ref.group(1)])
            return m.group(0)  # leave anything we don't understand untouched

        return _EXPR_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: substitute(v, combo) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, combo) for v in value]
    return value


class ExpressionError(ValueError):
    pass


def evaluate_if(expr: str | None, combo: dict[str, Any]) -> bool:
    """Evaluate a step/job `if:` condition restricted to matrix.* references.

    Supports: matrix.key truthiness, `!`, `&&`, `||`, `==`/`!=` against
    string or boolean literals, and parentheses. Anything referencing other
    contexts (env., github., needs., ...) is treated as unknown and the
    condition is conservatively evaluated to True (don't hide a step just
    because we can't fully evaluate its guard).
    """
    if expr is None:
        return True
    text = expr.strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    if not text:
        return True

    if re.search(r"\b(?:env|github|needs|secrets|steps|runner|job|inputs)\.", text):
        return True  # can't evaluate -- don't suppress the step

    try:
        return bool(_eval_bool_expr(text, combo))
    except ExpressionError:
        return True


def _eval_bool_expr(text: str, combo: dict[str, Any]) -> Any:
    tokens = re.findall(r"\(|\)|&&|\|\||!=|==|!|[A-Za-z0-9_.\-']+", text)
    pos = 0

    def peek() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def advance() -> str:
        nonlocal pos
        tok = tokens[pos]
        pos += 1
        return tok

    def parse_or():
        val = parse_and()
        while peek() == "||":
            advance()
            rhs = parse_and()
            val = val or rhs
        return val

    def parse_and():
        val = parse_not()
        while peek() == "&&":
            advance()
            rhs = parse_not()
            val = val and rhs
        return val

    def parse_not():
        if peek() == "!":
            advance()
            return not parse_not()
        return parse_cmp()

    def parse_cmp():
        val = parse_atom()
        if peek() in ("==", "!="):
            op = advance()
            rhs = parse_atom()
            return (val == rhs) if op == "==" else (val != rhs)
        return val

    def parse_atom():
        tok = peek()
        if tok is None:
            raise ExpressionError("unexpected end of expression")
        if tok == "(":
            advance()
            val = parse_or()
            if peek() != ")":
                raise ExpressionError("unbalanced parens")
            advance()
            return val
        advance()
        ref = _MATRIX_REF_RE.match(tok)
        if ref:
            return combo.get(ref.group(1))
        if tok in ("true", "True"):
            return True
        if tok in ("false", "False"):
            return False
        if tok.startswith("'") and tok.endswith("'"):
            return tok[1:-1]
        if re.fullmatch(r"-?\d+(\.\d+)?", tok):
            return float(tok) if "." in tok else int(tok)
        raise ExpressionError(f"unknown token {tok!r}")

    result = parse_or()
    if pos != len(tokens):
        raise ExpressionError("trailing tokens")
    return result
