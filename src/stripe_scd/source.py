"""Stripe read access behind a small protocol, so extraction is testable offline."""

from collections.abc import Iterator
from typing import Protocol

import stripe

from stripe_scd.config import STRIPE_API_VERSION

ENTITIES = ("customers", "products", "prices", "subscriptions", "invoices", "events")
PAGE_SIZE = 100


class StripeSource(Protocol):
    def list_objects(self, entity: str, params: dict) -> Iterator[dict]: ...

    def list_invoice_lines(self, invoice_id: str) -> Iterator[dict]: ...


class StripeApiSource:
    """Thin wrapper over the Stripe SDK: pinned API version, retries, auto-paging."""

    def __init__(self, api_key: str) -> None:
        self._client = stripe.StripeClient(
            api_key,
            stripe_version=STRIPE_API_VERSION,
            max_network_retries=3,
        )

    def list_objects(self, entity: str, params: dict) -> Iterator[dict]:
        if entity not in ENTITIES:
            raise ValueError(f"unknown entity: {entity}")
        service = getattr(self._client.v1, entity)
        page = service.list({**params, "limit": PAGE_SIZE})
        for obj in page.auto_paging_iter():
            yield obj.to_dict()

    def list_invoice_lines(self, invoice_id: str) -> Iterator[dict]:
        page = self._client.v1.invoices.line_items.list(
            invoice_id, {"limit": PAGE_SIZE}
        )
        for obj in page.auto_paging_iter():
            yield obj.to_dict()
