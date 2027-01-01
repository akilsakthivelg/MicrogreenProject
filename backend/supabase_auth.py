"""Build authentication headers for Supabase API requests."""


def api_key_headers(api_key: str) -> dict[str, str]:
    """Use new Supabase secret keys as API keys, and legacy service keys as JWTs."""
    headers = {"apikey": api_key}
    # New sb_secret_* keys are not JWTs and must not be sent as Bearer tokens.
    if not api_key.startswith("sb_secret_"):
        headers["Authorization"] = "Bearer " + api_key
    return headers
