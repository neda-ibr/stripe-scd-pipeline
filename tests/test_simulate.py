import random

from stripe_scd.simulate import customer_data


def test_customer_data_is_seeded_and_fake():
    a = customer_data(random.Random(7), 0)
    assert a == customer_data(random.Random(7), 0)
    assert a["email"].endswith("@example.com")
    assert a != customer_data(random.Random(8), 0)
