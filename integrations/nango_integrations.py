"""
Nango integration stubs for the Tax Assistant multi-agent system.

Each integration is declared as a NangoIntegration dataclass and registered
in the INTEGRATIONS dict.  Helper functions handle connection creation,
data fetching, and connection listing via the Nango Unified API.

Requires:
    NANGO_SECRET_KEY  – secret key from the Nango dashboard
    NANGO_HOST        – (optional) defaults to https://api.nango.dev
"""

from __future__ import annotations

import os
import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import urllib.request
import urllib.error

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

NANGO_SECRET_KEY = os.environ.get("NANGO_SECRET_KEY", "")
NANGO_HOST = os.environ.get("NANGO_HOST", "https://api.nango.dev")


class AuthType(str, Enum):
    OAUTH2 = "OAUTH2"
    API_KEY = "API_KEY"


# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------

@dataclass
class NangoIntegration:
    """Represents a single Nango-managed integration."""
    provider: str
    auth_type: AuthType
    scopes: list[str] = field(default_factory=list)
    description: str = ""

    @property
    def integration_id(self) -> str:
        return self.provider.lower().replace(".", "-")


# ---------------------------------------------------------------------------
# Integration registry — 16 services
# ---------------------------------------------------------------------------

INTEGRATIONS: dict[str, NangoIntegration] = {}


def _reg(provider: str, auth: AuthType, scopes: list[str], desc: str) -> None:
    integ = NangoIntegration(provider=provider, auth_type=auth, scopes=scopes, description=desc)
    INTEGRATIONS[integ.integration_id] = integ


# Accounting & invoicing
_reg("QuickBooks", AuthType.OAUTH2,
     ["com.intuit.quickbooks.accounting"],
     "Income/expenses, invoices, chart of accounts")
_reg("Xero", AuthType.OAUTH2,
     ["openid", "profile", "email", "accounting.transactions", "accounting.reports.read"],
     "Bank transactions, tax returns, contacts")
_reg("FreshBooks", AuthType.OAUTH2,
     ["user:profile:read", "user:invoices:read", "user:expenses:read"],
     "Invoices, expenses, time tracking")
_reg("Sage", AuthType.OAUTH2,
     ["full_access"],
     "General ledger, tax codes")
_reg("Wave", AuthType.OAUTH2,
     ["accounting:read"],
     "Small biz accounting, receipts")
_reg("ZohoBooks", AuthType.OAUTH2,
     ["ZohoBooks.fullaccess.all"],
     "Invoices, bank reconciliation")

# Payments
_reg("Stripe", AuthType.OAUTH2,
     ["read_write"],
     "Payment history, 1099 data, payouts")
_reg("PayPal", AuthType.OAUTH2,
     ["openid", "email", "https://uri.paypal.com/services/reporting/search/read"],
     "Transaction history, fees")
_reg("Square", AuthType.OAUTH2,
     ["MERCHANT_PROFILE_READ", "PAYMENTS_READ", "SETTLEMENTS_READ"],
     "Sales data, deposits")

# Expense management & corporate cards
_reg("Brex", AuthType.OAUTH2,
     ["transactions.card.readonly", "receipts.readonly"],
     "Corporate card transactions, receipts")
_reg("Ramp", AuthType.OAUTH2,
     ["transactions:read", "receipts:read"],
     "Expense management, receipt matching")
_reg("Bill.com", AuthType.OAUTH2,
     ["AP_READ"],
     "Accounts payable, vendor payments")

# Payroll & HR
_reg("Gusto", AuthType.OAUTH2,
     ["payrolls:read", "employees:read", "contractor_payments:read"],
     "Payroll, W-2s, contractor payments")

# ERP
_reg("NetSuite", AuthType.OAUTH2,
     ["rest_webservices", "restlets"],
     "ERP financials, tax reporting")

# Productivity / data
_reg("Airtable", AuthType.OAUTH2,
     ["data.records:read", "schema.bases:read"],
     "Deduction tracking, asset registry")

# Banking
_reg("Plaid", AuthType.API_KEY,
     [],
     "Bank account linking, transaction import")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {NANGO_SECRET_KEY}",
        "Content-Type": "application/json",
    }


def _request(method: str, path: str, body: dict | None = None) -> dict[str, Any]:
    """Low-level HTTP helper using only stdlib (no requests dep)."""
    url = f"{NANGO_HOST}{path}"
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=_headers(), method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        logger.error("Nango API error %s %s: %s", method, path, exc)
        raise


def create_connection(integration_id: str, connection_id: str) -> dict[str, Any]:
    """Start an OAuth flow or store an API key for *connection_id*.

    Returns the Nango connection object (contains redirect URL for OAuth).

    Example
    -------
    >>> create_connection("quickbooks", "user-42")
    {'id': '...', 'provider': 'quickbooks', ...}
    """
    if integration_id not in INTEGRATIONS:
        raise ValueError(f"Unknown integration: {integration_id}")
    return _request("POST", "/connection", {
        "integration_id": integration_id,
        "connection_id": connection_id,
    })


def fetch_records(integration_id: str, connection_id: str, model: str) -> list[dict[str, Any]]:
    """Fetch synced records for a given model from a Nango connection.

    Example
    -------
    >>> fetch_records("quickbooks", "user-42", "invoices")
    [{'id': 'inv_1', 'amount': 500, ...}, ...]
    """
    path = f"/records?model={model}&connection_id={connection_id}&integration_id={integration_id}"
    result = _request("GET", path)
    return result.get("records", [])


def list_connections(integration_id: str | None = None) -> list[dict[str, Any]]:
    """Return active connections, optionally filtered by integration.

    Example
    -------
    >>> list_connections("stripe")
    [{'connection_id': 'user-42', 'provider': 'stripe', ...}]
    """
    path = "/connection"
    if integration_id:
        path += f"?integration_id={integration_id}"
    result = _request("GET", path)
    return result.get("connections", [])


def get_integration(integration_id: str) -> NangoIntegration:
    """Look up a registered integration by id.

    Example
    -------
    >>> get_integration("plaid")
    NangoIntegration(provider='Plaid', auth_type=<AuthType.API_KEY: 'API_KEY'>, ...)
    """
    if integration_id not in INTEGRATIONS:
        raise ValueError(f"Unknown integration: {integration_id}")
    return INTEGRATIONS[integration_id]


def list_integrations() -> list[NangoIntegration]:
    """Return all registered integrations.

    Example
    -------
    >>> [i.provider for i in list_integrations()]
    ['QuickBooks', 'Xero', ..., 'Plaid']
    """
    return list(INTEGRATIONS.values())


# ---------------------------------------------------------------------------
# Quick smoke-test when run directly
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print(f"Registered {len(INTEGRATIONS)} Nango integrations:\n")
    for iid, integ in INTEGRATIONS.items():
        print(f"  {iid:<16} {integ.auth_type.value:<8}  {integ.description}")
    print()
    print("Example: get_integration('quickbooks') ->", get_integration("quickbooks"))
