from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import ClassVar

import pytest
import requests

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from resources import parse_issue_form
from resources.resource_validation import (
    Finding,
    check_resource_links,
    normalize_resource_link,
    read_resource_rows,
    validate_resource_rows,
)
from scripts import check_resources

CSV_HEADER = [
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
]


def _row(
    *,
    identifier: str = "resource-1",
    name: str = "Resource",
    link: str = "https://example.com/resource",
    active: str = "TRUE",
    description: str = "A useful resource.",
) -> dict[str, str]:
    return {
        "ID": identifier,
        "Display Name": name,
        "Category": "Skills",
        "Sub-Category": "",
        "Link": link,
        "Author Name": "Author",
        "Author Link": "https://example.com/author",
        "Active": active,
        "Date Added": "",
        "Last Checked": "",
        "Description": description,
        "Stale": "FALSE",
    }


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=CSV_HEADER)
        writer.writeheader()
        writer.writerows(rows)


def test_normalize_resource_link_ignores_host_case_trailing_slash_and_fragment() -> None:
    assert normalize_resource_link("HTTPS://Example.COM:443/tool/#setup") == (
        "https://example.com/tool"
    )


def test_normalize_resource_link_rejects_non_http_urls() -> None:
    assert normalize_resource_link("file:///tmp/resource") is None


def test_validate_reports_duplicate_ids_and_normalized_links() -> None:
    first = _row()
    second = _row(
        identifier="RESOURCE-1",
        name="Another Resource",
        link="https://EXAMPLE.com/resource/#details",
    )

    findings = validate_resource_rows([(2, first), (3, second)])
    messages = [finding.message for finding in findings]

    assert any("Duplicate ID" in message for message in messages)
    assert any("Duplicate link" in message for message in messages)


def test_validate_reports_duplicate_ids_even_on_inactive_rows() -> None:
    findings = validate_resource_rows(
        [(2, _row()), (3, _row(active="FALSE", name="", description=""))]
    )

    assert any("Duplicate ID" in finding.message for finding in findings)


def test_validate_reports_missing_metadata_and_invalid_links() -> None:
    incomplete = _row(link="file:///not-a-web-link", description="")

    findings = validate_resource_rows([(2, incomplete)])
    messages = [finding.message for finding in findings]

    assert "Active resource is missing Description." in messages
    assert any("not a valid absolute HTTP(S) URL" in message for message in messages)


def test_validate_ignores_missing_metadata_for_inactive_rows() -> None:
    inactive = _row(active="FALSE", name="", description="")

    assert validate_resource_rows([(2, inactive)]) == []


def test_read_resource_rows_reports_missing_columns(tmp_path: Path) -> None:
    csv_path = tmp_path / "resources.csv"
    csv_path.write_text("ID,Display Name\n1,Only two columns\n", encoding="utf-8")

    rows, findings = read_resource_rows(csv_path)

    assert rows == [(2, {"ID": "1", "Display Name": "Only two columns"})]
    assert any("Missing required CSV columns" in finding.message for finding in findings)


def test_check_links_reports_failed_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response:
        status_code = 404
        history: ClassVar[list[object]] = []
        url = "https://example.com/resource"

        def close(self) -> None:
            pass

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response())

    findings = check_resource_links([(2, _row())])

    assert findings == [
        Finding("error", 2, "https://example.com/resource returned HTTP 404.")
    ]


def test_check_links_reports_redirect_as_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Redirect:
        status_code = 301

    class Response:
        status_code = 200
        history: ClassVar[list[Redirect]] = [Redirect()]
        url = "https://example.com/new-resource"

        def close(self) -> None:
            pass

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response())

    findings = check_resource_links([(2, _row())])

    assert len(findings) == 1
    assert findings[0].severity == "warning"
    assert "redirects (301 -> 200)" in findings[0].message
    assert "https://example.com/new-resource" in findings[0].message


def test_check_links_reports_request_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_request(*args: object, **kwargs: object) -> None:
        raise requests.Timeout("timed out")

    monkeypatch.setattr(requests, "get", fail_request)

    findings = check_resource_links([(2, _row())])

    assert len(findings) == 1
    assert findings[0].severity == "error"
    assert "Could not reach https://example.com/resource" in findings[0].message


def test_issue_duplicate_check_uses_normalized_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_path = tmp_path / "resources.csv"
    _write_csv(csv_path, [_row(link="https://Example.com/resource/")])
    monkeypatch.setattr(parse_issue_form, "CSV_PATH", csv_path)

    warnings = parse_issue_form.check_for_duplicates(
        {"link": "https://example.com/resource#overview", "display_name": "A different name"}
    )

    assert warnings == ["A resource with this link already exists: Resource"]


def test_cli_reports_existing_csv_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path = tmp_path / "resources.csv"
    _write_csv(csv_path, [_row(description="")])

    assert check_resources.main(["--csv", str(csv_path)]) == 1
    assert "Active resource is missing Description." in capsys.readouterr().out
