"""QuickBooks Online API client -- scaffold only.

No sponsor credentials or sandbox access exist yet (confirmed with the
sponsor: QuickBooks is the higher-risk integration of the two they use).
This class exists so the shape of a future real import matches the rest
of this codebase's "best-effort external call, graceful fallback" pattern
(see distance.py's is_osrm_available()) -- but it cannot actually fetch
anything until real OAuth2 credentials are configured. It is read-only by
design and will stay that way even once wired up for real: the sponsor
does not want this app writing back to their QuickBooks.

Docs: https://developer.intuit.com/app/developer/qbo/docs/get-started
"""

from app.core.config import settings


class QuickBooksNotConfiguredError(RuntimeError):
    """Raised by any fetch_* call until real OAuth2 credentials exist."""


class QuickBooksClient:
    def is_configured(self) -> bool:
        return bool(
            settings.quickbooks_client_id
            and settings.quickbooks_client_secret
            and settings.quickbooks_realm_id
        )

    def fetch_customers(self) -> list[dict]:
        """Read-only pull of the QuickBooks customer list, for account
        matching against Mobisoft (Specification 1.2.1). Not implemented:
        no sponsor credentials or sandbox exist yet to build the real
        OAuth2 flow and API calls against.
        """
        if not self.is_configured():
            raise QuickBooksNotConfiguredError(
                "QuickBooks OAuth2 credentials not yet provided by the sponsor."
            )
        raise NotImplementedError("QuickBooks OAuth2 flow and customer pull are not yet implemented.")

    def fetch_sales_receipts(self) -> list[dict]:
        """Read-only pull of QuickBooks sales history. Not implemented --
        see fetch_customers.
        """
        if not self.is_configured():
            raise QuickBooksNotConfiguredError(
                "QuickBooks OAuth2 credentials not yet provided by the sponsor."
            )
        raise NotImplementedError("QuickBooks OAuth2 flow and sales receipt pull are not yet implemented.")
