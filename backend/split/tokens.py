"""
ghost view-token primitives.

A view token is the raw secret handed to the ghost in the shareable link. 
Only its HMAC-SHA256 hash is stored, in GroupMember.view_token_hash; 
generate returns (raw, hash) so callers can store the hash while 
returning the raw value exactly once.
"""
import hashlib
import hmac
from secrets import token_urlsafe
from typing import Tuple

from django.conf import settings


def hash_view_token(token: str) -> str:
    """
    Deterministic HMAC-SHA256 of a view token, keyed with SECRET_KEY.

    Deterministic on purpose: the read endpoint looks the member up by
    this hash, which only works if the same token always hashes to the
    same value. A salted make_password hash can't be searched, only
    checked one row at a time, and view_token_hash is unique precisely
    so it can be queried. A slow KDF would buy nothing here: the token
    is 256 bits of random with no dictionary to grind. Keying with
    SECRET_KEY means a leaked database alone can't match tokens to
    members.
    """
    return hmac.new(settings.SECRET_KEY.encode(), token.encode(),
                    hashlib.sha256).hexdigest()


def generate_view_token() -> Tuple[str, str]:
    """
    Mint a fresh view token: returns (raw, hash).

    The raw value is returned to the caller exactly once, by the
    generate endpoint, and never stored. Overwriting the stored hash
    is what invalidates the previous token, so every call rotates.
    """
    raw = token_urlsafe(32)  # 256 bits of entropy, url-safe by construction
    return raw, hash_view_token(raw)
