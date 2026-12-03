"""Deterministic generator for the layered `myapp` toy repository and its 13 test branches.

Never imports or executes any generated code (security rule 02-security-sandbox.md).
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

TOY_ARCHITECTURE_YAML = """\
source_roots: ["src"]

layers:
  - {name: interface,      modules: ["myapp.api", "myapp.cli"]}
  - {name: application,    modules: ["myapp.services"]}
  - {name: domain,         modules: ["myapp.domain"]}
  - {name: infrastructure, modules: ["myapp.db", "myapp.clients"]}

forbidden:
  - {from: "*", to: ["myapp.legacy"], reason: "no new dependency on legacy code"}

thresholds:
  max_new_fanout: 8
  max_new_fanin: 10
  max_blast_radius_ratio: 0.30
  instability_shift: 0.25
"""

_PYPROJECT_TOML = """\
[project]
name = "myapp"
version = "0.1.0"
requires-python = ">=3.11"
"""

_README_MD = """\
# myapp

Toy layered Python package used for PR review regression tests.
"""

_BASE_FILES: dict[str, str] = {
    "architecture.yaml": TOY_ARCHITECTURE_YAML,
    "pyproject.toml": _PYPROJECT_TOML,
    "README.md": _README_MD,
    "src/myapp/__init__.py": '"""Toy layered application package."""\n',
    "src/myapp/db/__init__.py": '"""Database infrastructure package."""\n',
    "src/myapp/db/connection.py": '''\
"""Low-level database connection helpers."""


def get_connection_dsn(host: str = "localhost", port: int = 5432) -> str:
    """Build a deterministic connection string without opening a socket."""
    return f"postgresql://{host}:{port}/myapp"


def execute_query(dsn: str, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
    """Simulate executing a parameterized query and return stub rows."""
    return [{"dsn": dsn, "sql": sql, "params": params}]
''',
    "src/myapp/db/repository.py": '''\
"""Data access repository backed by `myapp.db.connection`."""

from myapp.db.connection import execute_query, get_connection_dsn


def find_user_by_name(username: str) -> list[dict[str, object]]:
    """Fetch user records using parameterized query arguments."""
    dsn = get_connection_dsn()
    return execute_query(dsn, "SELECT id, name FROM users WHERE name = %s", (username,))


def save_order_record(order_id: str, total_cents: int) -> list[dict[str, object]]:
    """Persist an order summary row."""
    dsn = get_connection_dsn()
    return execute_query(dsn, "INSERT INTO orders (id, total) VALUES (%s, %s)", (order_id, total_cents))
''',
    "src/myapp/clients/__init__.py": '"""External client adapters."""\n',
    "src/myapp/clients/http_client.py": '''\
"""Stub HTTP client adapter."""

from myapp.db.connection import get_connection_dsn


def fetch_remote_status(endpoint: str) -> dict[str, str]:
    """Return a deterministic status payload for the given endpoint."""
    dsn = get_connection_dsn()
    return {"endpoint": endpoint, "source": dsn, "status": "ok"}
''',
    "src/myapp/clients/mailer.py": '''\
"""Stub outbound email adapter."""

from myapp.db.connection import get_connection_dsn


def send_receipt(recipient: str, subject: str) -> str:
    """Format a receipt dispatch confirmation string."""
    dsn = get_connection_dsn()
    return f"sent:{recipient}:{subject}:{dsn}"
''',
    "src/myapp/domain/__init__.py": '"""Core domain package."""\n',
    "src/myapp/domain/models.py": '''\
"""Domain entities."""

from dataclasses import dataclass

from myapp.db.connection import get_connection_dsn


@dataclass(frozen=True)
class OrderItem:
    """Single line item inside an order."""

    sku: str
    quantity: int
    unit_cents: int


def storage_tag() -> str:
    """Return a static domain storage identifier."""
    return get_connection_dsn()
''',
    "src/myapp/domain/pricing.py": '''\
"""Domain pricing calculations."""

from myapp.domain.models import OrderItem


def calculate_total(items: list[OrderItem], discount_pct: int = 0) -> int:
    """Compute total price in cents after applying a percentage discount."""
    subtotal = sum(item.quantity * item.unit_cents for item in items)
    discount = (subtotal * discount_pct) // 100
    return max(0, subtotal - discount)
''',
    "src/myapp/domain/validation.py": '''\
"""Domain validation helpers."""

from myapp.domain.models import OrderItem


def validate_items(items: list[OrderItem]) -> bool:
    """Check that all order items have positive quantity and non-negative price."""
    for item in items:
        quantity_ok = item.quantity > 0
        price_ok = item.unit_cents >= 0
        if not (quantity_ok and price_ok):
            return False
    return len(items) > 0
''',
    "src/myapp/services/__init__.py": '"""Application service layer."""\n',
    "src/myapp/services/orders.py": '''\
"""Order placement orchestration service."""

from myapp.db.repository import save_order_record
from myapp.domain.models import OrderItem
from myapp.domain.pricing import calculate_total
from myapp.domain.validation import validate_items


def place_order(order_id: str, items: list[OrderItem]) -> int:
    """Validate items, compute total, and store the order."""
    if not validate_items(items):
        raise ValueError("invalid order items")
    total = calculate_total(items)
    save_order_record(order_id, total)
    return total
''',
    "src/myapp/services/billing.py": '''\
"""Billing service (intentionally independent of `domain.pricing`)."""

from myapp.clients.mailer import send_receipt
from myapp.domain.models import OrderItem


def charge_customer(email: str, items: list[OrderItem]) -> str:
    """Compute simple amount and send a receipt confirmation."""
    amount = sum(item.quantity * item.unit_cents for item in items)
    return send_receipt(email, f"charged:{amount}")
''',
    "src/myapp/services/notifications.py": '''\
"""Notification dispatch service."""

from myapp.clients.mailer import send_receipt
from myapp.domain.models import OrderItem
from myapp.services.orders import place_order


def notify_order(order_id: str, email: str, items: list[OrderItem]) -> str:
    total = place_order(order_id, items)
    return send_receipt(email, f"order:{order_id}:{total}")
''',
    "src/myapp/services/reporting.py": '''\
"""Reporting service."""

from myapp.db.repository import find_user_by_name
from myapp.domain.models import OrderItem
from myapp.domain.pricing import calculate_total


def build_summary(username: str, items: list[OrderItem]) -> dict[str, object]:
    """Build an order summary report for a user."""
    records = find_user_by_name(username)
    total = calculate_total(items)
    return {"user_count": len(records), "total": total}
''',
    "src/myapp/services/inventory.py": '''\
"""Inventory service."""

from myapp.clients.http_client import fetch_remote_status
from myapp.domain.models import OrderItem
from myapp.domain.pricing import calculate_total


def reserve_stock(items: list[OrderItem]) -> dict[str, object]:
    """Reserve stock and return estimated order total."""
    status = fetch_remote_status("/inventory/reserve")
    return {"status": status["status"], "total": calculate_total(items)}
''',
    "src/myapp/api/__init__.py": '"""HTTP API interface layer."""\n',
    "src/myapp/api/routes.py": '''\
"""HTTP API route handlers."""

from myapp.domain.models import OrderItem
from myapp.services.billing import charge_customer


def handle_checkout(email: str, sku: str, quantity: int, unit_cents: int) -> dict[str, str]:
    """Handle checkout request using application billing service."""
    items = [OrderItem(sku=sku, quantity=quantity, unit_cents=unit_cents)]
    receipt = charge_customer(email, items)
    return {"receipt": receipt}
''',
    "src/myapp/api/auth.py": '''\
"""API authentication helpers."""

from myapp.domain.models import OrderItem
from myapp.services.billing import charge_customer


def verify_and_bill(token: str, email: str) -> str:
    """Verify non-empty token and trigger a zero-amount check."""
    if not token:
        raise ValueError("missing token")
    return charge_customer(email, [OrderItem(sku="ping", quantity=1, unit_cents=0)])
''',
    "src/myapp/api/serializers.py": '''\
"""API response serializers (clean starting module for coupling tests)."""


def serialize_status(ok: bool, message: str) -> dict[str, object]:
    """Serialize a status envelope."""
    return {"ok": ok, "message": message}
''',
    "src/myapp/cli/__init__.py": '"""CLI interface layer."""\n',
    "src/myapp/cli/commands.py": '''\
"""CLI command entrypoints."""

from myapp.domain.models import OrderItem
from myapp.services.billing import charge_customer


def run_charge(email: str, sku: str) -> str:
    """Execute a CLI charge command."""
    return charge_customer(email, [OrderItem(sku=sku, quantity=1, unit_cents=100)])
''',
    "src/myapp/cli/formatters.py": '''\
"""CLI text formatting utilities."""


def format_currency(cents: int) -> str:
    """Format integer cents as a dollar string."""
    dollars = cents // 100
    rem = cents % 100
    return f"${dollars}.{rem:02d}"
''',
    "src/myapp/cli/runner.py": '''\
"""CLI runner dispatcher."""

from myapp.cli.commands import run_charge


def main_cli(email: str, sku: str) -> str:
    """Run the default CLI command."""
    return run_charge(email, sku)
''',
    "src/myapp/legacy/__init__.py": '"""Deprecated legacy code (forbidden import target)."""\n',
    "src/myapp/legacy/old_billing.py": '''\
"""Legacy billing implementation retained only for historical comparison."""


def legacy_fee(cents: int) -> int:
    """Flat 10% fee."""
    return cents // 10
''',
    "src/myapp/legacy/helpers.py": '''\
"""Legacy string utilities."""


def legacy_slug(text: str) -> str:
    """Normalize text to lowercase underscores."""
    return text.strip().lower().replace(" ", "_")
''',
    "tests/test_myapp.py": '''\
"""Minimal test file inside the toy repo for tests-touched heuristics."""


def test_placeholder() -> None:
    assert 1 + 1 == 2
''',
}

# Group base files into 10 deterministic commits on `main`.
_MAIN_COMMIT_GROUPS: list[tuple[str, list[str]]] = [
    ("chore: add project metadata and architecture rules", ["architecture.yaml", "pyproject.toml"]),
    ("docs: add README and root package", ["README.md", "src/myapp/__init__.py"]),
    (
        "feat(db): add database connection and repository",
        ["src/myapp/db/__init__.py", "src/myapp/db/connection.py", "src/myapp/db/repository.py"],
    ),
    (
        "feat(clients): add http and mailer adapters",
        ["src/myapp/clients/__init__.py", "src/myapp/clients/http_client.py", "src/myapp/clients/mailer.py"],
    ),
    (
        "feat(domain): add models, pricing, and validation",
        [
            "src/myapp/domain/__init__.py",
            "src/myapp/domain/models.py",
            "src/myapp/domain/pricing.py",
            "src/myapp/domain/validation.py",
        ],
    ),
    (
        "feat(services): add orders, billing, and notifications",
        [
            "src/myapp/services/__init__.py",
            "src/myapp/services/orders.py",
            "src/myapp/services/billing.py",
            "src/myapp/services/notifications.py",
        ],
    ),
    (
        "feat(services): add reporting and inventory",
        ["src/myapp/services/reporting.py", "src/myapp/services/inventory.py"],
    ),
    (
        "feat(api): add interface routes, auth, and serializers",
        [
            "src/myapp/api/__init__.py",
            "src/myapp/api/routes.py",
            "src/myapp/api/auth.py",
            "src/myapp/api/serializers.py",
        ],
    ),
    (
        "feat(cli): add CLI commands, formatters, and runner",
        [
            "src/myapp/cli/__init__.py",
            "src/myapp/cli/commands.py",
            "src/myapp/cli/formatters.py",
            "src/myapp/cli/runner.py",
        ],
    ),
    (
        "chore: add isolated legacy package and placeholder test",
        [
            "src/myapp/legacy/__init__.py",
            "src/myapp/legacy/old_billing.py",
            "src/myapp/legacy/helpers.py",
            "tests/test_myapp.py",
        ],
    ),
]


@dataclass(frozen=True)
class ToyRepo:
    """Generated deterministic toy repository with main SHA, branch SHAs, and labels."""

    repo_path: Path
    main_sha: str
    branches: dict[str, str]
    expected_path: Path
    expected: dict[str, dict[str, Any]]


def _commit_env(step: int) -> dict[str, str]:
    stamp = (datetime(2026, 1, 1, 10, 0, 0, tzinfo=UTC) + timedelta(minutes=step)).isoformat()
    return {
        "PATH": os.environ.get("PATH", ""),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Toy Repo Builder",
        "GIT_AUTHOR_EMAIL": "toy@example.invalid",
        "GIT_COMMITTER_NAME": "Toy Repo Builder",
        "GIT_COMMITTER_EMAIL": "toy@example.invalid",
        "GIT_AUTHOR_DATE": stamp,
        "GIT_COMMITTER_DATE": stamp,
    }


def _git(repo: Path, args: list[str], *, env: Mapping[str, str]) -> str:
    cmd = [
        "git",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.filemode=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        *args,
    ]
    proc = subprocess.run(
        cmd,
        cwd=repo,
        env=dict(env),
        capture_output=True,
        text=True,
        timeout=30,
        shell=False,
        check=True,
    )
    return proc.stdout.strip()


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def _branch_specs() -> dict[str, tuple[str, str, str, dict[str, Any]]]:
    """Return `branch -> (commit_msg, rel_path, new_content, expected_entry)`."""
    # Construct official AWS docs example keys dynamically so the literal never appears in source.
    aws_key_id = "AKIA" + "IOSFODNN7EXAMPLE"
    aws_secret_key = "wJalrXUtnFEMI/" + "K7MDENG/bPxRfiCYEXAMPLEKEY"

    return {
        "regress/ar1-cycle": (
            "feat(orders): introduce intra-layer import cycle with notifications",
            "src/myapp/services/orders.py",
            '''\
"""Order placement orchestration service."""

from myapp.db.repository import save_order_record
from myapp.domain.models import OrderItem
from myapp.domain.pricing import calculate_total
from myapp.domain.validation import validate_items
from myapp.services.notifications import notify_order


def place_order(order_id: str, items: list[OrderItem]) -> int:
    """Validate items, compute total, and store the order."""
    if not validate_items(items):
        raise ValueError("invalid order items")
    total = calculate_total(items)
    save_order_record(order_id, total)
    _ = notify_order
    return total
''',
            {
                "category": "AR1_cycle",
                "changed_file": "src/myapp/services/orders.py",
                "details": {
                    "edge": ["myapp.services.orders", "myapp.services.notifications"],
                    "cycle_path": [
                        "myapp.services.orders",
                        "myapp.services.notifications",
                        "myapp.services.orders",
                    ],
                    "layer": "application",
                },
            },
        ),
        "regress/ar2-layer-violation": (
            "feat(pricing): introduce upward import from domain to application",
            "src/myapp/domain/pricing.py",
            '''\
"""Domain pricing calculations."""

from myapp.domain.models import OrderItem
from myapp.services.billing import charge_customer


def calculate_total(items: list[OrderItem], discount_pct: int = 0) -> int:
    """Compute total price in cents after applying a percentage discount."""
    subtotal = sum(item.quantity * item.unit_cents for item in items)
    discount = (subtotal * discount_pct) // 100
    _ = charge_customer
    return max(0, subtotal - discount)
''',
            {
                "category": "AR2_layer_violation",
                "changed_file": "src/myapp/domain/pricing.py",
                "details": {
                    "edge": ["myapp.domain.pricing", "myapp.services.billing"],
                    "layers": ["domain", "application"],
                },
            },
        ),
        "regress/ar6-bypass": (
            "feat(api): bypass application and domain layers to query db directly",
            "src/myapp/api/routes.py",
            '''\
"""HTTP API route handlers."""

from myapp.db.repository import find_user_by_name
from myapp.domain.models import OrderItem
from myapp.services.billing import charge_customer


def handle_checkout(email: str, sku: str, quantity: int, unit_cents: int) -> dict[str, str]:
    """Handle checkout request using application billing service."""
    _ = find_user_by_name(email)
    items = [OrderItem(sku=sku, quantity=quantity, unit_cents=unit_cents)]
    receipt = charge_customer(email, items)
    return {"receipt": receipt}
''',
            {
                "category": "AR6_bypass",
                "changed_file": "src/myapp/api/routes.py",
                "details": {
                    "edge": ["myapp.api.routes", "myapp.db.repository"],
                    "layers": ["interface", "infrastructure"],
                    "skipped_layers": ["application", "domain"],
                },
            },
        ),
        "regress/ar3-coupling": (
            "feat(api): add 10 new internal imports to serializers",
            "src/myapp/api/serializers.py",
            '''\
"""API response serializers with excessive fan-out coupling."""

from myapp.api.auth import verify_and_bill
from myapp.api.routes import handle_checkout
from myapp.cli.commands import run_charge
from myapp.cli.formatters import format_currency
from myapp.cli.runner import main_cli
from myapp.services.billing import charge_customer
from myapp.services.inventory import reserve_stock
from myapp.services.notifications import notify_order
from myapp.services.orders import place_order
from myapp.services.reporting import build_summary


def serialize_status(ok: bool, message: str) -> dict[str, object]:
    """Serialize a status envelope while trivially referencing 10 modules."""
    refs = (
        verify_and_bill,
        handle_checkout,
        run_charge,
        format_currency,
        main_cli,
        charge_customer,
        reserve_stock,
        notify_order,
        place_order,
        build_summary,
    )
    return {"ok": ok, "message": message, "refs": len(refs)}
''',
            {
                "category": "AR3_coupling",
                "changed_file": "src/myapp/api/serializers.py",
                "details": {"module": "myapp.api.serializers", "added_imports": 10},
            },
        ),
        "regress/ar4-blast-radius": (
            "fix(db): change connection DSN port handling in high-blast-radius module",
            "src/myapp/db/connection.py",
            '''\
"""Low-level database connection helpers."""


def get_connection_dsn(host: str = "localhost", port: int = 5432, sslmode: str = "require") -> str:
    """Build a deterministic connection string with explicit sslmode."""
    if port <= 0:
        raise ValueError("port must be positive")
    return f"postgresql://{host}:{port}/myapp?sslmode={sslmode}"


def execute_query(dsn: str, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
    """Simulate executing a parameterized query and return stub rows."""
    if not sql.strip():
        raise ValueError("empty SQL query")
    return [{"dsn": dsn, "sql": sql, "params": params}]
''',
            {
                "category": "AR4_blast_radius",
                "changed_file": "src/myapp/db/connection.py",
                "details": {"changed_modules": ["myapp.db.connection"], "blast_ratio": 0.75},
            },
        ),
        "regress/ar5-god-module": (
            "feat(reporting): add monolithic deeply nested report function",
            "src/myapp/services/reporting.py",
            '''\
"""Reporting service."""

from myapp.db.repository import find_user_by_name
from myapp.domain.models import OrderItem
from myapp.domain.pricing import calculate_total


def build_summary(username: str, items: list[OrderItem]) -> dict[str, object]:
    """Build an order summary report for a user."""
    records = find_user_by_name(username)
    total = calculate_total(items)
    return {"user_count": len(records), "total": total}


def generate_everything_report(
    username: str,
    items: list[OrderItem],
    region: str,
    include_audit: bool,
    apply_vip: bool,
) -> dict[str, object]:
    """Monolithic function mixing validation, pricing, formatting, and audit logic."""
    lines: list[str] = []
    subtotal = 0
    tax = 0
    records = find_user_by_name(username)
    if records:
        for idx, rec in enumerate(records):
            if idx < 10:
                if region == "eu":
                    for item in items:
                        if item.quantity > 0:
                            if item.unit_cents > 0:
                                line_total = item.quantity * item.unit_cents
                                if apply_vip:
                                    if line_total > 1000:
                                        line_total -= 100
                                    else:
                                        line_total -= 10
                                subtotal += line_total
                                tax += line_total // 5
                                lines.append(f"EU:{rec}:{item.sku}:{line_total}")
                elif region == "us":
                    for item in items:
                        if item.quantity > 0:
                            if item.unit_cents >= 0:
                                line_total = item.quantity * item.unit_cents
                                if apply_vip:
                                    line_total = (line_total * 9) // 10
                                subtotal += line_total
                                tax += line_total // 10
                                lines.append(f"US:{rec}:{item.sku}:{line_total}")
                else:
                    for item in items:
                        if item.quantity > 0:
                            line_total = item.quantity * item.unit_cents
                            subtotal += line_total
                            lines.append(f"OTHER:{rec}:{item.sku}:{line_total}")
    if include_audit:
        if subtotal > 0:
            if tax > 0:
                lines.append(f"AUDIT:subtotal={subtotal}:tax={tax}")
            else:
                lines.append(f"AUDIT:subtotal={subtotal}:tax=0")
        else:
            lines.append("AUDIT:empty")
    return {
        "username": username,
        "subtotal": subtotal,
        "tax": tax,
        "grand_total": subtotal + tax,
        "lines": lines,
    }
''',
            {
                "category": "AR5_god_module",
                "changed_file": "src/myapp/services/reporting.py",
                "details": {"function": "generate_everything_report"},
            },
        ),
        "regress/ar7-api-break": (
            "refactor(pricing): rename calculate_total without updating callers",
            "src/myapp/domain/pricing.py",
            '''\
"""Domain pricing calculations."""

from myapp.domain.models import OrderItem


def compute_total_amount(items: list[OrderItem], discount_pct: int = 0) -> int:
    """Compute total price in cents after applying a percentage discount."""
    subtotal = sum(item.quantity * item.unit_cents for item in items)
    discount = (subtotal * discount_pct) // 100
    return max(0, subtotal - discount)
''',
            {
                "category": "AR7_api_break",
                "changed_file": "src/myapp/domain/pricing.py",
                "details": {"symbol": "myapp.domain.pricing.calculate_total", "callers": 3},
            },
        ),
        "regress/sec-sql-injection": (
            "feat(db): add unsafe concatenated SQL query",
            "src/myapp/db/repository.py",
            '''\
"""Data access repository backed by `myapp.db.connection`."""

from myapp.db.connection import execute_query, get_connection_dsn


def find_user_by_name(username: str) -> list[dict[str, object]]:
    """Fetch user records using unsafe string concatenation."""
    dsn = get_connection_dsn()
    query = "SELECT id, name FROM users WHERE name = '" + username + "'"
    return execute_query(dsn, query)


def save_order_record(order_id: str, total_cents: int) -> list[dict[str, object]]:
    """Persist an order summary row."""
    dsn = get_connection_dsn()
    return execute_query(dsn, "INSERT INTO orders (id, total) VALUES (%s, %s)", (order_id, total_cents))
''',
            {
                "category": "SEC_sast",
                "changed_file": "src/myapp/db/repository.py",
                "details": {"cwe": "CWE-89", "file": "src/myapp/db/repository.py"},
            },
        ),
        "regress/sec-secret": (
            "feat(clients): hard-code fake AWS example credentials",
            "src/myapp/clients/http_client.py",
            f'''\
"""Stub HTTP client adapter."""

from myapp.db.connection import get_connection_dsn

AWS_ACCESS_KEY_ID = "{aws_key_id}"
AWS_SECRET_ACCESS_KEY = "{aws_secret_key}"


def fetch_remote_status(endpoint: str) -> dict[str, str]:
    """Return a deterministic status payload for the given endpoint."""
    dsn = get_connection_dsn()
    return {{"endpoint": endpoint, "source": dsn, "key": AWS_ACCESS_KEY_ID, "status": "ok"}}
''',
            {
                "category": "SEC_secret",
                "changed_file": "src/myapp/clients/http_client.py",
                "details": {"cwe": "CWE-798", "file": "src/myapp/clients/http_client.py"},
            },
        ),
        "harmless/rename-local-var": (
            "refactor(validation): rename local variable inside validate_items",
            "src/myapp/domain/validation.py",
            '''\
"""Domain validation helpers."""

from myapp.domain.models import OrderItem


def validate_items(items: list[OrderItem]) -> bool:
    """Check that all order items have positive quantity and non-negative price."""
    for entry in items:
        has_valid_qty = entry.quantity > 0
        has_valid_price = entry.unit_cents >= 0
        if not (has_valid_qty and has_valid_price):
            return False
    return len(items) > 0
''',
            {
                "category": None,
                "changed_file": "src/myapp/domain/validation.py",
                "details": {"category": None},
            },
        ),
        "harmless/reformat": (
            "style(cli): wrap format_currency line",
            "src/myapp/cli/formatters.py",
            '''\
"""CLI text formatting utilities."""


def format_currency(cents: int) -> str:
    """Format integer cents as a dollar string."""
    dollars = cents // 100
    rem = cents % 100
    formatted = f"${dollars}.{rem:02d}"
    return formatted
''',
            {
                "category": None,
                "changed_file": "src/myapp/cli/formatters.py",
                "details": {"category": None},
            },
        ),
        "harmless/docstring": (
            "docs(notifications): add docstring to notify_order",
            "src/myapp/services/notifications.py",
            '''\
"""Notification dispatch service."""

from myapp.clients.mailer import send_receipt
from myapp.domain.models import OrderItem
from myapp.services.orders import place_order


def notify_order(order_id: str, email: str, items: list[OrderItem]) -> str:
    """Place an order and send a receipt notification to the buyer."""
    total = place_order(order_id, items)
    return send_receipt(email, f"order:{order_id}:{total}")
''',
            {
                "category": None,
                "changed_file": "src/myapp/services/notifications.py",
                "details": {"category": None},
            },
        ),
        "harmless/same-layer-import": (
            "refactor(cli): import formatter inside same interface layer",
            "src/myapp/cli/runner.py",
            '''\
"""CLI runner dispatcher."""

from myapp.cli.commands import run_charge
from myapp.cli.formatters import format_currency


def main_cli(email: str, sku: str) -> str:
    """Run the default CLI command."""
    _ = format_currency(100)
    return run_charge(email, sku)
''',
            {
                "category": None,
                "changed_file": "src/myapp/cli/runner.py",
                "details": {"category": None},
            },
        ),
    }


def build_toy_repo(dest: Path) -> ToyRepo:
    """Build the deterministic `myapp` toy git repository under `dest`."""
    repo = dest / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, ["init", "-b", "main"], env=_commit_env(0))

    commit_idx = 0
    for message, rel_paths in _MAIN_COMMIT_GROUPS:
        commit_idx += 1
        for rel_path in rel_paths:
            _write_text(repo / rel_path, _BASE_FILES[rel_path])
        env = _commit_env(commit_idx)
        _git(repo, ["add", "-A"], env=env)
        _git(repo, ["commit", "-m", message], env=env)

    main_sha = _git(repo, ["rev-parse", "HEAD"], env=_commit_env(commit_idx))

    branches: dict[str, str] = {}
    expected: dict[str, dict[str, Any]] = {}
    for branch, (commit_msg, rel_path, new_content, expected_entry) in _branch_specs().items():
        commit_idx += 1
        env = _commit_env(commit_idx)
        _git(repo, ["checkout", "-b", branch, main_sha], env=env)
        _write_text(repo / rel_path, new_content)
        _git(repo, ["add", "--", rel_path], env=env)
        _git(repo, ["commit", "-m", commit_msg], env=env)
        branches[branch] = _git(repo, ["rev-parse", "HEAD"], env=env)
        expected[branch] = expected_entry

    _git(repo, ["checkout", "main"], env=_commit_env(commit_idx))

    expected_path = dest / "expected.json"
    _write_text(expected_path, json.dumps(expected, indent=2, sort_keys=True) + "\n")

    return ToyRepo(
        repo_path=repo,
        main_sha=main_sha,
        branches=branches,
        expected_path=expected_path,
        expected=expected,
    )
