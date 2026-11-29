#!/usr/bin/env python3
"""Validate resource metadata and optionally check active links over HTTP."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from resources.resource_utils import CSV_PATH
from resources.resource_validation import (
    Finding,
    check_resource_links,
    read_resource_rows,
    validate_resource_rows,
)


def _positive_timeout(value: str) -> float:
    try:
        timeout = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("timeout must be a positive number") from error
    if timeout <= 0:
        raise argparse.ArgumentTypeError("timeout must be a positive number")
    return timeout


def _print_findings(findings: list[Finding]) -> None:
    for finding in findings:
        location = f"row {finding.row_number}: " if finding.row_number else ""
        print(f"{location}{finding.severity.upper()}: {finding.message}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--csv",
        type=Path,
        default=CSV_PATH,
        help="Path to the resource CSV (defaults to THE_RESOURCES_TABLE_NEW.csv).",
    )
    parser.add_argument(
        "--check-links",
        action="store_true",
        help="Make HTTP requests for active links and report failures or redirects.",
    )
    parser.add_argument(
        "--timeout",
        type=_positive_timeout,
        default=10.0,
        help="Per-link request timeout in seconds (default: 10).",
    )
    args = parser.parse_args(argv)

    try:
        rows, findings = read_resource_rows(args.csv)
    except (OSError, UnicodeError, csv.Error) as error:
        print(f"ERROR: Could not read {args.csv}: {error}", file=sys.stderr)
        return 2

    findings.extend(validate_resource_rows(rows))
    if args.check_links:
        findings.extend(check_resource_links(rows, timeout=args.timeout))

    _print_findings(findings)
    error_count = sum(finding.severity == "error" for finding in findings)
    warning_count = sum(finding.severity == "warning" for finding in findings)
    if not findings:
        print("Resource validation passed.")
    else:
        print(f"Found {error_count} error(s) and {warning_count} warning(s).")
    return 1 if error_count else 0


if __name__ == "__main__":
    sys.exit(main())
