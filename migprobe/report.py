"""Render results as text or JSON."""

from __future__ import annotations

import json
import sys
from typing import List, TextIO

from . import __version__
from .runner import Finding, Result

_COLORS = {
    "error": "\033[31m",
    "warning": "\033[33m",
    "note": "\033[36m",
}
_RESET = "\033[0m"
_DIM = "\033[2m"
_BOLD = "\033[1m"


def _paint(text: str, severity: str, color: bool) -> str:
    if not color:
        return text
    return _COLORS.get(severity, "") + text + _RESET


def visible(findings: List[Finding], verbose: bool) -> List[Finding]:
    if verbose:
        return findings
    return [finding for finding in findings if finding.severity != "note"]


def summary_line(result: Result, verbose: bool) -> str:
    errors = result.count("error")
    warnings = result.count("warning")
    notes = result.count("note")
    parts = []
    if errors:
        parts.append(f"{errors} error{'s' if errors != 1 else ''}")
    if warnings:
        parts.append(f"{warnings} warning{'s' if warnings != 1 else ''}")
    if notes and not verbose:
        parts.append(f"{notes} note{'s' if notes != 1 else ''} (use --verbose)")
    if notes and verbose:
        parts.append(f"{notes} note{'s' if notes != 1 else ''}")
    if not parts:
        return "No problems found."
    return ", ".join(parts) + "."


def render_text(result: Result, verbose: bool = False, color: bool = False, stream: TextIO = None) -> None:
    stream = stream or sys.stdout
    bold = (lambda s: _BOLD + s + _RESET) if color else (lambda s: s)
    dim = (lambda s: _DIM + s + _RESET) if color else (lambda s: s)

    statements = len(result.statements)
    files = len(result.files)
    stream.write(
        bold(f"migprobe {__version__}")
        + dim(f"  base: {result.base} - {result.base_tables} table(s), {result.base_rows} row(s)")
        + "\n"
    )
    stream.write(
        dim(
            f"{files} file(s), {statements} statement(s) applied; "
            f"after: {result.final_tables} table(s), {result.final_rows} row(s)"
        )
        + "\n\n"
    )

    if result.seeded:
        names = ", ".join(item.table for item in result.seeded[:6])
        more = "" if len(result.seeded) <= 6 else f" (+{len(result.seeded) - 6} more)"
        stream.write(dim(f"seeded synthetic rows: {names}{more}") + "\n\n")

    shown = visible(result.findings, verbose)
    if shown:
        width = max(len(f"{finding.file}:{finding.line}") for finding in shown)
        for finding in shown:
            location = f"{finding.file}:{finding.line}"
            stream.write(
                f"{location:<{width}}  "
                + _paint(f"{finding.severity:<7}", finding.severity, color)
                + f" {finding.code}  {finding.message}\n"
            )
            if finding.hint:
                stream.write(f"{' ' * (width + 2)}  {dim('hint: ' + finding.hint)}\n")
        stream.write("\n")

    stream.write(summary_line(result, verbose) + "\n")


def render_json(result: Result, stream: TextIO = None) -> None:
    stream = stream or sys.stdout
    payload = {
        "version": __version__,
        "base": result.base,
        "files": result.files,
        "statements": len(result.statements),
        "findings": [
            {
                "code": finding.code,
                "severity": finding.severity,
                "file": finding.file,
                "line": finding.line,
                "message": finding.message,
                "hint": finding.hint,
            }
            for finding in result.findings
        ],
        "summary": {
            "error": result.count("error"),
            "warning": result.count("warning"),
            "note": result.count("note"),
        },
    }
    json.dump(payload, stream, indent=2)
    stream.write("\n")
