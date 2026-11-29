"""Validation helpers for the resource CSV and its external links."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import requests

REQUIRED_COLUMNS = (
    "ID",
    "Display Name",
    "Category",
    "Sub-Category",
    "Link",
    "Author Name",
    "Author Link",
    "Active",
    "Date Added",
    "Last Checked",
    "Description",
    "Stale",
)

REQUIRED_ACTIVE_FIELDS = (
    "ID",
    "Display Name",
    "Category",
    "Link",
    "Author Name",
    "Author Link",
    "Description",
)

ResourceRow = tuple[int, dict[str, str]]


@dataclass(frozen=True)
class Finding:
    severity: Literal["error", "warning"]
    row_number: int | None
    message: str


def normalize_resource_link(link: str) -> str | None:
    """Canonicalize an HTTP(S) URL for validation and duplicate detection."""
    try:
        parsed = urlsplit(link.strip())
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None

    scheme = parsed.scheme.lower()
    if (
        scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or any(character.isspace() for character in parsed.netloc)
    ):
        return None

    hostname = hostname.lower().rstrip(".")
    if not hostname:
        return None
    if ":" in hostname:
        hostname = f"[{hostname}]"
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        hostname = f"{hostname}:{port}"

    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((scheme, hostname, path, parsed.query, ""))


def read_resource_rows(csv_path: Path) -> tuple[list[ResourceRow], list[Finding]]:
    """Read resource rows and report malformed headers or records."""
    findings: list[Finding] = []
    rows: list[ResourceRow] = []

    with csv_path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        headers = reader.fieldnames
        if not headers:
            return [], [Finding("error", None, "CSV is missing its header row.")]

        duplicates = sorted({header for header in headers if headers.count(header) > 1})
        if duplicates:
            findings.append(
                Finding("error", 1, f"Duplicate CSV columns: {', '.join(duplicates)}.")
            )

        missing_columns = [column for column in REQUIRED_COLUMNS if column not in headers]
        if missing_columns:
            findings.append(
                Finding(
                    "error",
                    1,
                    f"Missing required CSV columns: {', '.join(missing_columns)}.",
                )
            )

        for raw_row in reader:
            row_number = reader.line_num
            if None in raw_row:
                findings.append(
                    Finding("error", row_number, "Row has more values than the CSV header.")
                )
                continue
            if any(value is None for value in raw_row.values()):
                findings.append(
                    Finding("error", row_number, "Row has fewer values than the CSV header.")
                )
                continue

            row = {key: value or "" for key, value in raw_row.items()}
            if not any(value.strip() for value in row.values()):
                continue
            rows.append((row_number, row))

    return rows, findings


def validate_resource_rows(rows: list[ResourceRow]) -> list[Finding]:
    """Validate active-row metadata and detect duplicate IDs or links."""
    findings: list[Finding] = []
    seen_ids: dict[str, int] = {}
    seen_links: dict[str, int] = {}

    for row_number, row in rows:
        active = row.get("Active", "").strip().upper()
        if active not in {"TRUE", "FALSE"}:
            findings.append(
                Finding("error", row_number, "Active must be either TRUE or FALSE.")
            )

        identifier = row.get("ID", "").strip().casefold()
        if identifier:
            previous_row = seen_ids.get(identifier)
            if previous_row is not None:
                findings.append(
                    Finding(
                        "error",
                        row_number,
                        f"Duplicate ID {row.get('ID', '').strip()} (first used on row {previous_row}).",
                    )
                )
            else:
                seen_ids[identifier] = row_number

        if active != "TRUE":
            continue

        for field in REQUIRED_ACTIVE_FIELDS:
            if not row.get(field, "").strip():
                findings.append(
                    Finding("error", row_number, f"Active resource is missing {field}.")
                )

        link = row.get("Link", "").strip()
        if not link:
            continue
        normalized_link = normalize_resource_link(link)
        if normalized_link is None:
            findings.append(
                Finding("error", row_number, f"Link is not a valid absolute HTTP(S) URL: {link}")
            )
            continue

        previous_row = seen_links.get(normalized_link)
        if previous_row is not None:
            findings.append(
                Finding(
                    "error",
                    row_number,
                    f"Duplicate link (first used on row {previous_row}): {link}",
                )
            )
        else:
            seen_links[normalized_link] = row_number

    return findings


def check_resource_links(
    rows: list[ResourceRow], *, timeout: float = 10.0
) -> list[Finding]:
    """Check active resource links, reporting failures and successful redirects."""
    findings: list[Finding] = []

    for row_number, row in rows:
        if row.get("Active", "").strip().upper() != "TRUE":
            continue

        link = row.get("Link", "").strip()
        if normalize_resource_link(link) is None:
            continue

        try:
            response = requests.get(
                link,
                allow_redirects=True,
                headers={"User-Agent": "awesome-claude-code-resource-checker"},
                stream=True,
                timeout=timeout,
            )
        except requests.RequestException as error:
            findings.append(
                Finding("error", row_number, f"Could not reach {link}: {error}")
            )
            continue

        try:
            if response.status_code >= 400:
                message = f"{link} returned HTTP {response.status_code}."
                if response.history:
                    chain = " -> ".join(
                        str(item.status_code) for item in [*response.history, response]
                    )
                    message = (
                        f"{link} redirects ({chain}) to {response.url}, "
                        f"which returned HTTP {response.status_code}."
                    )
                findings.append(
                    Finding("error", row_number, message)
                )
            elif 300 <= response.status_code < 400:
                findings.append(
                    Finding(
                        "error",
                        row_number,
                        f"{link} returned an unresolved HTTP {response.status_code} redirect.",
                    )
                )
            elif response.history:
                chain = " -> ".join(
                    str(item.status_code) for item in [*response.history, response]
                )
                findings.append(
                    Finding(
                        "warning",
                        row_number,
                        f"{link} redirects ({chain}) to {response.url}.",
                    )
                )
        finally:
            response.close()

    return findings
