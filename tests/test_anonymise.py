"""Tests for the deterministic anonymiser."""

import copy
import importlib.util
import json
from pathlib import Path

from stripe_scd.anonymise import anonymise_record


def test_anonymise_keeps_ids_and_replaces_personal_fields():
    rec = {
        "id": "cus_1",
        "email": "a@b.com",
        "name": "Real Name",
        "address": {"city": "Istanbul", "line1": "x"},
        "created": 1,
    }
    out = anonymise_record(rec)
    assert out["id"] == "cus_1" and out["created"] == 1
    assert out["email"] != "a@b.com" and out["email"].endswith("@example.com")
    assert out["name"] != "Real Name"
    assert out["address"]["city"] != "Istanbul"
    assert anonymise_record(rec) == out  # deterministic


def test_anonymise_does_not_mutate_input():
    rec = {"id": "cus_1", "email": "a@b.com", "address": {"city": "X"}}
    before = copy.deepcopy(rec)
    anonymise_record(rec)
    assert rec == before


def test_different_ids_get_different_fakes():
    a = anonymise_record({"id": "cus_1", "email": "a@b.com"})
    b = anonymise_record({"id": "cus_2", "email": "a@b.com"})
    assert a["email"] != b["email"]


def test_anonymise_recurses_into_event_payload():
    ev = {
        "id": "evt_1",
        "created": 5,
        "type": "customer.updated",
        "data": {
            "object": {
                "id": "cus_1",
                "object": "customer",
                "email": "new@b.com",
                "name": "N",
                "phone": "+90555",
                "shipping": {"name": "N"},
                "amount": 10,
            },
            "previous_attributes": {
                "email": "old@b.com",
                "address": {"city": "Ankara"},
            },
        },
    }
    out = anonymise_record(ev)
    obj = out["data"]["object"]
    assert obj["email"].endswith("@example.com") and obj["email"] != "new@b.com"
    assert obj["phone"] != "+90555" and obj["amount"] == 10
    assert obj["shipping"]["name"] != "N"
    prev = out["data"]["previous_attributes"]
    assert prev["email"].endswith("@example.com") and prev["email"] != "old@b.com"
    assert prev["address"]["city"] != "Ankara"


def test_previous_and_current_values_map_consistently():
    ev = {
        "id": "evt_1",
        "data": {
            "object": {"id": "cus_1", "email": "a@b.com"},
            "previous_attributes": {"email": "a@b.com"},
        },
    }
    out = anonymise_record(ev)
    assert out["data"]["object"]["email"] == out["data"]["previous_attributes"]["email"]


def test_invoice_customer_fields_and_billing_details_scrubbed():
    inv = {
        "id": "in_1",
        "object": "invoice",
        "customer": "cus_1",
        "customer_email": "a@b.com",
        "customer_name": "Real",
        "customer_address": {"city": "Izmir"},
        "customer_phone": "+1",
        "customer_shipping": {"name": "Real", "address": {"city": "Izmir"}},
        "total": 500,
        "payment_method_details": {"card": {"brand": "visa"}},
        "billing_details": {
            "email": "a@b.com",
            "name": "Real",
            "address": {"city": "Izmir"},
        },
    }
    out = anonymise_record(inv)
    assert out["customer"] == "cus_1" and out["total"] == 500
    assert out["customer_email"].endswith("@example.com")
    assert out["customer_name"] != "Real"
    assert out["customer_address"]["city"] != "Izmir"
    assert out["customer_shipping"]["address"]["city"] != "Izmir"
    assert out["billing_details"]["email"].endswith("@example.com")
    assert out["billing_details"]["address"]["city"] != "Izmir"
    assert out["payment_method_details"] == {"card": {"brand": "visa"}}


def test_none_values_stay_none():
    out = anonymise_record({"id": "cus_1", "email": None, "address": None})
    assert out["email"] is None and out["address"] is None


def test_script_rewrites_lake(tmp_path: Path):
    spec = importlib.util.spec_from_file_location(
        "anonymise_lake", Path(__file__).parent.parent / "scripts" / "anonymise_lake.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    src, dst = tmp_path / "src", tmp_path / "dst"
    part = src / "entity=customers" / "kind=baseline" / "dt=2026-12-01" / "run_id=r1"
    part.mkdir(parents=True)
    (part / "part-0000.jsonl").write_text(
        json.dumps({"id": "cus_1", "email": "a@gmail.com", "_run_id": "r1"}) + "\n"
    )
    (src / ".tmp").mkdir()
    (src / "_baseline_complete.json").write_text("{}")
    (src / "watermark.json").write_text("{}")

    assert mod.main([str(src), str(dst)]) == 0
    out = dst / part.relative_to(src) / "part-0000.jsonl"
    row = json.loads(out.read_text())
    assert row["id"] == "cus_1" and row["_run_id"] == "r1"
    assert row["email"].endswith("@example.com")
    assert "gmail" not in out.read_text()
    assert not (dst / ".tmp").exists()


def test_changed_values_get_different_fakes_for_same_owner():
    a = anonymise_record({"id": "cus_1", "email": "old@x.com"})
    b = anonymise_record({"id": "cus_1", "email": "new@x.com"})
    assert a["email"] != b["email"]
    c = anonymise_record({"id": "cus_1", "address": {"city": "A", "line1": "z"}})
    d = anonymise_record({"id": "cus_1", "address": {"city": "B", "line1": "z"}})
    assert c["address"]["city"] != d["address"]["city"]
    assert c["address"]["line1"] == d["address"]["line1"]


def test_event_change_stays_visible():
    ev = {
        "id": "evt_1",
        "data": {
            "object": {"id": "cus_1", "object": "customer", "email": "new@x.com"},
            "previous_attributes": {"email": "old@x.com"},
        },
    }
    out = anonymise_record(ev)["data"]
    assert out["object"]["email"] != out["previous_attributes"]["email"]


def test_invoice_email_matches_customer_email():
    cus = anonymise_record({"id": "cus_1", "object": "customer", "email": "a@b.com"})
    inv = anonymise_record(
        {
            "id": "in_1",
            "object": "invoice",
            "customer": "cus_1",
            "customer_email": "a@b.com",
        }
    )
    assert cus["email"] == inv["customer_email"]


def test_tax_ids_and_customer_description_scrubbed():
    cus = anonymise_record(
        {
            "id": "cus_1",
            "object": "customer",
            "description": "Jane Doe from Acme",
            "tax_ids": {
                "data": [{"id": "txi_1", "type": "eu_vat", "value": "DE123456789"}]
            },
        }
    )
    assert "Jane" not in cus["description"]
    tax = cus["tax_ids"]["data"][0]
    assert (
        tax["value"] != "DE123456789"
        and tax["id"] == "txi_1"
        and tax["type"] == "eu_vat"
    )
    inv = anonymise_record(
        {
            "id": "in_1",
            "object": "invoice",
            "customer_tax_ids": [{"type": "eu_vat", "value": "DE1"}],
        }
    )
    assert inv["customer_tax_ids"][0]["value"] != "DE1"


def test_script_fails_when_email_leaks(tmp_path: Path):
    spec = importlib.util.spec_from_file_location(
        "anonymise_lake2",
        Path(__file__).parent.parent / "scripts" / "anonymise_lake.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src, dst = tmp_path / "src", tmp_path / "dst"
    part = src / "entity=customers" / "kind=baseline" / "dt=d" / "run_id=r"
    part.mkdir(parents=True)
    # an email hidden in a field the anonymiser does not know about
    (part / "part-0000.jsonl").write_text(
        json.dumps({"id": "cus_1", "memo": "write to leak@gmail.com"}) + "\n"
    )
    assert mod.main([str(src), str(dst)]) == 1


def test_invoice_urls_and_account_id_scrubbed():
    from stripe_scd.anonymise import scrub_account_and_urls

    inv = {
        "id": "in_1",
        "object": "invoice",
        "hosted_invoice_url": "https://invoice.stripe.com/i/acct_1AbC/test_x?s=ap",
        "invoice_pdf": "https://pay.stripe.com/invoice/acct_1AbC/test_x/pdf?s=ap",
        "total": 5,
    }
    ev = {
        "id": "evt_1",
        "request": {"id": "req_1", "note": "acct_1AbC"},
        "data": {"object": inv},
    }
    out = anonymise_record(ev)
    o = out["data"]["object"]
    assert o["hosted_invoice_url"] == "https://pay.example.com/invoice/in_1"
    assert o["invoice_pdf"] == "https://pay.example.com/invoice/in_1/pdf"
    assert out["request"]["note"] == "acct_EXAMPLE" and o["total"] == 5
    assert scrub_account_and_urls(out) == out  # idempotent


def test_script_fails_on_account_id_or_stripe_url(tmp_path: Path):
    spec = importlib.util.spec_from_file_location(
        "anonymise_lake3",
        Path(__file__).parent.parent / "scripts" / "anonymise_lake.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for i, text in enumerate(["acct_1AbC", "https://pay.stripe.com/x"]):
        dst = tmp_path / f"dst{i}"
        dst.mkdir()
        (dst / "f.jsonl").write_text(text)
        assert mod.leaked_files(dst) == [dst / "f.jsonl"]
    ok = tmp_path / "ok"
    ok.mkdir()
    (ok / "f.jsonl").write_text("acct_EXAMPLE https://pay.example.com/invoice/in_1")
    assert mod.leaked_files(ok) == []


def test_account_fragment_replaced_in_ids_only():
    from stripe_scd.anonymise import (
        FRAGMENT_PLACEHOLDER,
        account_fragments,
        scrub_account_and_urls,
    )

    rec = {
        "id": "evt_1UhsABFr4gmentABepGkmeuM",
        "account": "acct_1UhsABFr4gmentAB",
        "data": {"object": {"id": "in_1UhsABFr4gmentABZZZZ", "total": 5}},
        "ids": ["cus_Fr4gmentAB1", "plain"],
    }
    assert account_fragments(rec) == {"Fr4gmentAB"}
    assert len(FRAGMENT_PLACEHOLDER) == 10
    out = scrub_account_and_urls(rec, fragments={"Fr4gmentAB"})
    assert out["id"] == "evt_1UhsABXAMPLEacctepGkmeuM"
    assert out["account"] == "acct_EXAMPLE"
    assert out["data"]["object"] == {"id": "in_1UhsABXAMPLEacctZZZZ", "total": 5}
    assert out["ids"] == ["cus_XAMPLEacct1", "plain"]
    assert scrub_account_and_urls(out, fragments={"Fr4gmentAB"}) == out


def test_script_learns_fragment_and_guard_flags_leftover(tmp_path: Path):
    spec = importlib.util.spec_from_file_location(
        "anonymise_lake4",
        Path(__file__).parent.parent / "scripts" / "anonymise_lake.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src, dst = tmp_path / "src", tmp_path / "dst"
    part = src / "entity=events" / "kind=incremental" / "dt=d" / "run_id=r"
    part.mkdir(parents=True)
    (part / "part-0000.jsonl").write_text(
        json.dumps({"id": "in_1UhsABFr4gmentABX", "acct": "acct_1UhsABFr4gmentAB"})
        + "\n"
    )
    assert mod.main([str(src), str(dst)]) == 0
    assert (
        "Fr4gmentAB"
        not in (dst / part.relative_to(src) / "part-0000.jsonl").read_text()
    )
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "f.jsonl").write_text("in_1UhsABFr4gmentABX")
    assert mod.leaked_files(bad) == []
    assert mod.leaked_files(bad, ["Fr4gmentAB"]) == [bad / "f.jsonl"]
    # explicit fragment given on the command line
    src2 = tmp_path / "src2"
    p2 = src2 / "entity=events" / "kind=incremental" / "dt=d" / "run_id=r"
    p2.mkdir(parents=True)
    (p2 / "part-0000.jsonl").write_text(json.dumps({"id": "in_1Fr4gmentABX"}) + "\n")
    dst2 = tmp_path / "dst2"
    assert mod.main([str(src2), str(dst2), "--account-fragment", "Fr4gmentAB"]) == 0
    assert "XAMPLEacct" in (dst2 / p2.relative_to(src2) / "part-0000.jsonl").read_text()
