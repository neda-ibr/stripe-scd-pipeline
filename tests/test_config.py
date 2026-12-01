import pytest

from stripe_scd.config import LiveKeyError, load_api_key


@pytest.mark.parametrize("key", ["sk_test_abc", "rk_test_abc"])
def test_accepts_test_keys(key):
    assert load_api_key({"STRIPE_API_KEY": key}) == key


@pytest.mark.parametrize("key", ["sk_live_abc", "rk_live_abc", "pk_test_abc", ""])
def test_rejects_non_test_keys(key):
    with pytest.raises(LiveKeyError):
        load_api_key({"STRIPE_API_KEY": key})


def test_missing_key_raises():
    with pytest.raises(LiveKeyError):
        load_api_key({})
