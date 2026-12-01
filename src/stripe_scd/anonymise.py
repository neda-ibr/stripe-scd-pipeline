"""Deterministic anonymisation of Stripe records.

Personal fields are replaced with fakes derived from a hash of the owning
object's id, so the same customer always gets the same fake, across runs and
across the objects that embed its details (invoices, events). Ids, amounts,
timestamps and statuses are never touched. Emails always end ``@example.com``.
"""

import hashlib
import re
from collections.abc import Iterable
from typing import Any

_FIRST = (
    "Alder",
    "Briar",
    "Cedar",
    "Dune",
    "Ember",
    "Fable",
    "Garnet",
    "Hazel",
    "Indigo",
    "Juniper",
    "Kestrel",
    "Linden",
    "Marlow",
    "Nimbus",
    "Onyx",
    "Pebble",
)
_LAST = (
    "Aldridge",
    "Brookes",
    "Calloway",
    "Dunmore",
    "Everly",
    "Fairweather",
    "Greystone",
    "Holloway",
    "Ironside",
    "Jessop",
    "Kingsley",
    "Lockhart",
    "Marsden",
    "Northcott",
    "Oakhurst",
    "Pemberton",
)
_STREETS = (
    "Maple Row",
    "Harbour Lane",
    "Orchard Way",
    "Mill Street",
    "Ridge Road",
    "Willow Court",
    "Lantern Walk",
    "Quarry Hill",
)
_CITIES = (
    "Northfield",
    "Eastvale",
    "Westmere",
    "Southbury",
    "Lakehurst",
    "Rivertown",
    "Stonebridge",
    "Pinecrest",
)
_STATES = ("NA", "NB", "NC", "ND")

_EMAIL_KEYS = {"email", "customer_email", "receipt_email"}
_NAME_KEYS = {"customer_name"}  # plain "name" is handled by object type
_PHONE_KEYS = {"phone", "customer_phone"}
_ADDRESS_KEYS = {"address", "customer_address"}
_SHIPPING_KEYS = {"shipping", "customer_shipping"}
_NAMED_PERSON_TYPES = {"customer"}  # objects whose own `name` is a person's name


def _h(seed: str, salt: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}|{salt}".encode()).digest()[:8], "big")


def _name(seed: str) -> str:
    return f"{_FIRST[_h(seed, 'f') % len(_FIRST)]} {_LAST[_h(seed, 'l') % len(_LAST)]}"


def _email(seed: str) -> str:
    first = _FIRST[_h(seed, "f") % len(_FIRST)].lower()
    last = _LAST[_h(seed, "l") % len(_LAST)].lower()
    return f"{first}.{last}.{_h(seed, 'e') % 10000:04d}@example.com"


def _phone(seed: str) -> str:
    return f"+1555{_h(seed, 'p') % 10_000_000:07d}"


_ADDRESS_FIELDS = ("line1", "line2", "city", "state", "postal_code")


def _address_field(field: str, seed: str) -> str:
    if field == "line1":
        return f"{1 + _h(seed, 'n') % 998} {_STREETS[_h(seed, 's') % len(_STREETS)]}"
    if field == "line2":
        return f"Unit {1 + _h(seed, 'u') % 40}"
    if field == "city":
        return _CITIES[_h(seed, "c") % len(_CITIES)] + f" {_h(seed, 'cn') % 100}"
    if field == "state":
        return _STATES[_h(seed, "st") % len(_STATES)]
    return f"{10000 + _h(seed, 'z') % 89999}"


def _address(addr: dict, seed: str) -> dict:
    """Fake each address field from owner + field + original value."""
    return {
        k: (
            _address_field(k, f"{seed}|{k}|{v}")
            if k in _ADDRESS_FIELDS and v is not None
            else v
        )
        for k, v in addr.items()
    }


def _tax_ids(node: Any, seed: str) -> Any:
    """Replace the ``value`` of every tax id in a (nested) tax id structure."""
    if isinstance(node, list):
        return [_tax_ids(item, seed) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k == "value" and isinstance(v, str):
            out[k] = f"TAX{_h(f'{seed}|{v}', 't') % 10**9:09d}"
        else:
            out[k] = _tax_ids(v, seed)
    return out


def _person(node: dict, seed: str) -> dict:
    """Scrub a dict that holds a person's details (billing_details, shipping)."""
    out = dict(node)
    for key, value in node.items():
        if value is None:
            continue
        if key in _EMAIL_KEYS:
            out[key] = _email(f"{seed}|{value}")
        elif key == "name":
            out[key] = _name(f"{seed}|{value}")
        elif key in _PHONE_KEYS:
            out[key] = _phone(f"{seed}|{value}")
        elif key == "address" and isinstance(value, dict):
            out[key] = _address(value, seed)
    return out


def _scrub(node: Any, seed: str, otype: str | None) -> Any:
    if isinstance(node, list):
        return [_scrub(item, seed, otype) for item in node]
    if not isinstance(node, dict):
        return node

    if isinstance(node.get("id"), str):
        seed = node["id"]
        if isinstance(node.get("object"), str):
            otype = node["object"]
        elif seed.startswith("cus_"):
            otype = "customer"

    out: dict[str, Any] = {}
    for key, value in node.items():
        if value is None:
            out[key] = None
        elif key in _EMAIL_KEYS:
            out[key] = _email(f"{_owner(node, seed, key)}|{value}")
        elif key in _NAME_KEYS or (key == "name" and otype in _NAMED_PERSON_TYPES):
            out[key] = _name(f"{_owner(node, seed, key)}|{value}")
        elif key in _PHONE_KEYS:
            out[key] = _phone(f"{_owner(node, seed, key)}|{value}")
        elif key == "description" and otype in _NAMED_PERSON_TYPES:
            out[key] = f"Customer note {_h(f'{seed}|{value}', 'd') % 10000:04d}"
        elif key in ("customer_tax_ids", "tax_ids"):
            out[key] = _tax_ids(value, _owner(node, seed, key))
        elif key in _ADDRESS_KEYS and isinstance(value, dict):
            out[key] = _address(value, _owner(node, seed, key))
        elif key in _SHIPPING_KEYS and isinstance(value, dict):
            out[key] = _person(value, _owner(node, seed, key))
        elif key == "billing_details" and isinstance(value, dict):
            out[key] = _person(value, seed)
        else:
            out[key] = _scrub(value, seed, otype)
    return out


def _owner(node: dict, seed: str, key: str) -> str:
    """Seed for a field: invoice ``customer_*`` fields follow the customer's id."""
    if key.startswith("customer_") and isinstance(node.get("customer"), str):
        return node["customer"]
    return seed


ACCOUNT_PLACEHOLDER = "acct_EXAMPLE"
FRAGMENT_PLACEHOLDER = "XAMPLEacct"  # same length as a real fragment
FRAGMENT_LEN = 10
_ACCOUNT_RE = re.compile(r"acct_[A-Za-z0-9]+")
_URL_KEYS = {"hosted_invoice_url": "", "invoice_pdf": "/pdf"}


def account_fragments(node: Any) -> set[str]:
    """Account id fragments learned from ``acct_...`` values anywhere in ``node``.

    Stripe embeds the last ``FRAGMENT_LEN`` characters of the account id in the ids
    of the objects the account creates (``in_1Abc<fragment>...``).
    """
    found: set[str] = set()
    if isinstance(node, list):
        for item in node:
            found |= account_fragments(item)
    elif isinstance(node, dict):
        for value in node.values():
            found |= account_fragments(value)
    elif isinstance(node, str):
        for m in _ACCOUNT_RE.finditer(node):
            body = m.group(0)[len("acct_") :]
            if len(body) >= FRAGMENT_LEN and body != ACCOUNT_PLACEHOLDER[5:]:
                found.add(body[-FRAGMENT_LEN:])
    return found


def scrub_account_and_urls(
    node: Any, seed: str = "", fragments: Iterable[str] = ()
) -> Any:
    """Rewrite invoice URLs and replace every Stripe account id, wherever it appears.

    Also replaces each account id fragment in ``fragments`` (embedded in object ids)
    with ``FRAGMENT_PLACEHOLDER``. Touches nothing else, and is idempotent.
    """
    frags = tuple(fragments)
    if isinstance(node, list):
        return [scrub_account_and_urls(item, seed, frags) for item in node]
    if isinstance(node, str):
        node = _ACCOUNT_RE.sub(ACCOUNT_PLACEHOLDER, node)
        for frag in frags:
            node = node.replace(frag, FRAGMENT_PLACEHOLDER)
        return node
    if not isinstance(node, dict):
        return node
    if node.get("object") == "invoice" and isinstance(node.get("id"), str):
        seed = node["id"]
    out = {}
    for key, value in node.items():
        if key in _URL_KEYS and isinstance(value, str):
            out[key] = f"https://pay.example.com/invoice/{seed}{_URL_KEYS[key]}"
        else:
            out[key] = scrub_account_and_urls(value, seed, frags)
    return out


def anonymise_record(rec: dict, fragments: Iterable[str] = ()) -> dict:
    """Return a copy of ``rec`` with personal fields replaced by stable fakes."""
    return scrub_account_and_urls(_anonymise_personal(rec), fragments=fragments)


def _anonymise_personal(rec: dict) -> dict:
    data = rec.get("data")
    if isinstance(data, dict) and isinstance(data.get("object"), dict):
        obj = data["object"]
        seed = str(obj.get("id", rec.get("id", "")))
        otype = obj.get("object")
        new_data = dict(data)
        new_data["object"] = _scrub(obj, seed, otype)
        if isinstance(data.get("previous_attributes"), dict):
            new_data["previous_attributes"] = _scrub(
                data["previous_attributes"], seed, otype
            )
        return {**rec, "data": new_data}
    return _scrub(rec, str(rec.get("id", "")), None)
