"""Drive Stripe test mode through a scripted story so the lake has real history.

Order matters: real time order is business order, because ``event.created`` is
used as the change time downstream. The story:

1. a small catalog (2 products, 3 monthly prices);
2. customers and subscriptions on test clocks, one two-item subscription and
   one one-off invoice;
3. advance the clocks one month (renewal invoices, one payment failure);
4. changes: addresses, email, upgrade, downgrade, a new price for pro with the
   old one archived, a product rename, a cancellation, a deleted customer and a
   metadata-only update;
5. advance the clocks one more month.

All personal data is invented and uses ``@example.com`` addresses. Only
test-mode keys are accepted (see ``stripe_scd.config``).
"""

import argparse
import random
import sys
import time
from dataclasses import dataclass, field

import stripe
from dotenv import load_dotenv

from stripe_scd.config import STRIPE_API_VERSION, load_api_key

CLOCK_SIZE = 3  # Stripe allows few customers per test clock; stay well under
ADVANCE_SECONDS = 32 * 24 * 3600  # just over a month, so the renewal always falls due
POLL_TIMEOUT_SECONDS = 300
POLL_INTERVAL_SECONDS = 2

GOOD_CARD = "pm_card_visa"
FAILING_CARD = (
    "pm_card_chargeCustomerFail"  # card 4000000000000341: attaches, charge fails
)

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
)
_LAST = (
    "Aldridge",
    "Brookes",
    "Calloway",
    "Dunmore",
    "Everly",
    "Fairweather",
    "Greystone",
)
_STREETS = ("Maple Row", "Harbour Lane", "Orchard Way", "Mill Street", "Ridge Road")
_CITIES = ("Northfield", "Eastvale", "Westmere", "Southbury", "Lakehurst", "Rivertown")

# Which customer (by index) plays which part in the story.
ADDRESS_CHANGES = (0, 1)
FAILING_CARD_CUSTOMER = 2
UPGRADE_CUSTOMER = 3  # basic -> pro with proration
DOWNGRADE_CUSTOMER = 4  # pro -> basic
TWO_ITEM_CUSTOMER = 5  # team + basic on one subscription
EMAIL_CHANGE_CUSTOMER = 5
CANCEL_CUSTOMER = 6
DELETE_CUSTOMER = 7
NOOP_CUSTOMER = 8
ONE_OFF_INVOICE_CUSTOMER = 1
PLAN_BY_INDEX = ("basic", "pro", "team")
PLAN_OVERRIDES = {UPGRADE_CUSTOMER: "basic", DOWNGRADE_CUSTOMER: "pro"}


def customer_data(rng: random.Random, index: int) -> dict:
    """Invented customer details; same seed and index give the same customer."""
    first, last = rng.choice(_FIRST), rng.choice(_LAST)
    return {
        "name": f"{first} {last}",
        "email": f"{first}.{last}.{index}@example.com".lower(),
        "phone": f"+1555{rng.randrange(10_000_000):07d}",
        "address": new_address(rng),
    }


def new_address(rng: random.Random) -> dict:
    return {
        "line1": f"{rng.randrange(1, 999)} {rng.choice(_STREETS)}",
        "city": rng.choice(_CITIES),
        "postal_code": f"{rng.randrange(10000, 99999)}",
        "country": "US",
    }


@dataclass
class World:
    """Ids of everything the story creates."""

    products: dict[str, str] = field(default_factory=dict)
    prices: dict[str, str] = field(default_factory=dict)
    clocks: list[str] = field(default_factory=list)
    customers: list[str] = field(default_factory=list)
    subscriptions: dict[int, str] = field(
        default_factory=dict
    )  # customer index -> sub id


def _plan_for(index: int) -> str:
    return PLAN_OVERRIDES.get(index, PLAN_BY_INDEX[index % len(PLAN_BY_INDEX)])


# --- step 1: catalog ---------------------------------------------------------


def setup_catalog(client: stripe.StripeClient, world: World) -> None:
    platform = client.v1.products.create({"name": "Starter Platform"})
    workspace = client.v1.products.create({"name": "Team Workspace"})
    world.products = {"platform": platform.id, "workspace": workspace.id}
    for plan, product, amount in (
        ("basic", platform, 1900),
        ("pro", platform, 4900),
        ("team", workspace, 9900),
    ):
        price = client.v1.prices.create(
            {
                "product": product.id,
                "currency": "usd",
                "unit_amount": amount,
                "recurring": {"interval": "month"},
                "nickname": plan,
            }
        )
        world.prices[plan] = price.id


# --- step 2: customers, subscriptions, one-off invoice -----------------------


def create_customers(
    client: stripe.StripeClient, world: World, rng: random.Random, count: int, seed: int
) -> None:
    now = int(time.time())
    for i in range(count):
        if i % CLOCK_SIZE == 0:
            clock = client.v1.test_helpers.test_clocks.create(
                {"frozen_time": now, "name": f"scd-sim-{seed}-{i // CLOCK_SIZE}"}
            )
            world.clocks.append(clock.id)
        customer = client.v1.customers.create(
            {
                **customer_data(rng, i),
                "test_clock": world.clocks[-1],
                "metadata": {"simulation_seed": str(seed)},
            }
        )
        pm = client.v1.payment_methods.attach(GOOD_CARD, {"customer": customer.id})
        client.v1.customers.update(
            customer.id, {"invoice_settings": {"default_payment_method": pm.id}}
        )
        world.customers.append(customer.id)


def create_subscriptions(client: stripe.StripeClient, world: World) -> None:
    for i, customer_id in enumerate(world.customers):
        items = [{"price": world.prices[_plan_for(i)]}]
        if i == TWO_ITEM_CUSTOMER:
            items.append({"price": world.prices["basic"]})
        sub = client.v1.subscriptions.create({"customer": customer_id, "items": items})
        world.subscriptions[i] = sub.id


def create_one_off_invoice(client: stripe.StripeClient, world: World) -> None:
    if ONE_OFF_INVOICE_CUSTOMER >= len(world.customers):
        return
    customer_id = world.customers[ONE_OFF_INVOICE_CUSTOMER]
    client.v1.invoice_items.create(
        {
            "customer": customer_id,
            "amount": 2500,
            "currency": "usd",
            "description": "One-off onboarding fee",
        }
    )
    invoice = client.v1.invoices.create(
        {"customer": customer_id, "pending_invoice_items_behavior": "include"}
    )
    client.v1.invoices.finalize_invoice(invoice.id)
    client.v1.invoices.pay(invoice.id)


def break_card(client: stripe.StripeClient, world: World) -> None:
    """Swap one customer to the card that attaches fine but fails to charge."""
    if FAILING_CARD_CUSTOMER >= len(world.customers):
        return
    customer_id = world.customers[FAILING_CARD_CUSTOMER]
    pm = client.v1.payment_methods.attach(FAILING_CARD, {"customer": customer_id})
    client.v1.customers.update(
        customer_id, {"invoice_settings": {"default_payment_method": pm.id}}
    )


# --- steps 3 and 5: advance time --------------------------------------------


def advance_clocks(
    client: stripe.StripeClient, world: World, timeout: int = POLL_TIMEOUT_SECONDS
) -> None:
    """Move every clock forward about a month and wait until all are ready."""
    for clock_id in world.clocks:
        clock = client.v1.test_helpers.test_clocks.retrieve(clock_id)
        client.v1.test_helpers.test_clocks.advance(
            clock_id, {"frozen_time": clock.frozen_time + ADVANCE_SECONDS}
        )
    for clock_id in world.clocks:
        wait_until_ready(client, clock_id, timeout)


def wait_until_ready(
    client: stripe.StripeClient, clock_id: str, timeout: int = POLL_TIMEOUT_SECONDS
) -> None:
    deadline = time.monotonic() + timeout
    while True:
        status = client.v1.test_helpers.test_clocks.retrieve(clock_id).status
        if status == "ready":
            return
        if status == "internal_failure":
            raise RuntimeError(f"test clock {clock_id} failed to advance")
        if time.monotonic() > deadline:
            raise TimeoutError(f"test clock {clock_id} not ready after {timeout}s")
        time.sleep(POLL_INTERVAL_SECONDS)


# --- step 4: changes ---------------------------------------------------------


def _first_item_id(client: stripe.StripeClient, sub_id: str) -> str:
    return client.v1.subscriptions.retrieve(sub_id).to_dict()["items"]["data"][0]["id"]


def apply_changes(
    client: stripe.StripeClient, world: World, rng: random.Random, seed: int
) -> None:
    n = len(world.customers)

    for i in ADDRESS_CHANGES:
        if i < n:
            client.v1.customers.update(
                world.customers[i], {"address": new_address(rng)}
            )

    if EMAIL_CHANGE_CUSTOMER < n:
        client.v1.customers.update(
            world.customers[EMAIL_CHANGE_CUSTOMER],
            {"email": f"changed.{seed}.{EMAIL_CHANGE_CUSTOMER}@example.com"},
        )

    if UPGRADE_CUSTOMER < n:
        sub_id = world.subscriptions[UPGRADE_CUSTOMER]
        client.v1.subscriptions.update(
            sub_id,
            {
                "items": [
                    {"id": _first_item_id(client, sub_id), "price": world.prices["pro"]}
                ],
                "proration_behavior": "create_prorations",
            },
        )

    if DOWNGRADE_CUSTOMER < n:
        sub_id = world.subscriptions[DOWNGRADE_CUSTOMER]
        client.v1.subscriptions.update(
            sub_id,
            {
                "items": [
                    {
                        "id": _first_item_id(client, sub_id),
                        "price": world.prices["basic"],
                    }
                ],
                "proration_behavior": "create_prorations",
            },
        )

    replace_pro_price(client, world)

    client.v1.products.update(
        world.products["workspace"], {"name": "Team Workspace Plus"}
    )

    if CANCEL_CUSTOMER < n:
        client.v1.subscriptions.cancel(world.subscriptions[CANCEL_CUSTOMER])

    if DELETE_CUSTOMER < n:
        client.v1.customers.delete(world.customers[DELETE_CUSTOMER])

    if NOOP_CUSTOMER < n:
        client.v1.customers.update(
            world.customers[NOOP_CUSTOMER], {"metadata": {"note": "reviewed"}}
        )


def replace_pro_price(client: stripe.StripeClient, world: World) -> None:
    """New price for pro, then archive the old one (active=false)."""
    new_price = client.v1.prices.create(
        {
            "product": world.products["platform"],
            "currency": "usd",
            "unit_amount": 5900,
            "recurring": {"interval": "month"},
            "nickname": "pro v2",
        }
    )
    client.v1.prices.update(world.prices["pro"], {"active": False})
    world.prices["pro_v2"] = new_price.id


# --- entry point -------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stripe_scd.simulate")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--customers", type=int, default=9)
    parser.add_argument("--clock-timeout", type=int, default=POLL_TIMEOUT_SECONDS)
    args = parser.parse_args(argv)
    if args.customers < 1:
        parser.error("--customers must be at least 1")

    if args.customers < 9:
        print(
            "warning: fewer than 9 customers; some scenario steps are skipped",
            file=sys.stderr,
        )

    load_dotenv()
    api_key = load_api_key()  # key guard runs before any client is built

    client = stripe.StripeClient(
        api_key, stripe_version=STRIPE_API_VERSION, max_network_retries=3
    )
    rng = random.Random(args.seed)
    world = World()

    setup_catalog(client, world)
    create_customers(client, world, rng, args.customers, args.seed)
    create_subscriptions(client, world)
    create_one_off_invoice(client, world)
    break_card(client, world)
    advance_clocks(client, world, args.clock_timeout)
    apply_changes(client, world, rng, args.seed)
    advance_clocks(client, world, args.clock_timeout)

    print(
        f"simulated {len(world.customers)} customers on {len(world.clocks)} test clocks, "
        f"{len(world.subscriptions)} subscriptions"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
