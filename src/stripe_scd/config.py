"""Configuration and the test-mode key guard.

The pipeline must never touch live Stripe data, so every API key is checked
before use. Only test-mode secret keys (``sk_test_``) and test-mode restricted
keys (``rk_test_``) are accepted.
"""

import os
from collections.abc import Mapping
from pathlib import Path

# Pinned to the API version of the installed stripe SDK (stripe 17.1.0,
# stripe._api_version.CURRENT). Keep in sync when upgrading the SDK.
STRIPE_API_VERSION = "2026-11-18.endive"

_ALLOWED_PREFIXES = ("sk_test_", "rk_test_")


class LiveKeyError(RuntimeError):
    """Raised when STRIPE_API_KEY is missing or is not a test-mode key."""


def load_api_key(env: Mapping[str, str] = os.environ) -> str:
    """Return the Stripe API key from ``env``, allowing test-mode keys only.

    The error messages deliberately never include the key value.
    """
    key = env.get("STRIPE_API_KEY", "")
    if not key:
        raise LiveKeyError("STRIPE_API_KEY is not set; set a Stripe test-mode key.")
    if not key.startswith(_ALLOWED_PREFIXES):
        raise LiveKeyError(
            "STRIPE_API_KEY must be a test-mode key (sk_test_... or rk_test_...); "
            "refusing to use it."
        )
    return key


def lake_root() -> Path:
    """Root directory of the JSONL lake (env ``LAKE_ROOT``)."""
    return Path(os.environ.get("LAKE_ROOT", "data/lake"))


def state_dir() -> Path:
    """Directory for pipeline state such as cursors (env ``STATE_DIR``)."""
    return Path(os.environ.get("STATE_DIR", "data/state"))
