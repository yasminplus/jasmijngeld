"""
secret-token primitives for the split app: mint a raw url-safe token,
store only its HMAC-SHA256 hash, look the row up by hash later.

Two users: ghost view links (stored in GroupMember.view_token_hash)
and group invites (GroupInvite.token_hash). generate returns (raw,
hash) so callers store the hash while handing out the raw value
exactly once.
"""
import hashlib
import hmac
from secrets import token_urlsafe
from typing import Tuple

from django.conf import settings


def hash_token(token: str) -> str:
    """
    Deterministic HMAC-SHA256 of a secret token, keyed with SECRET_KEY.

    Deterministic on purpose: read endpoints look the row up *by*
    this hash (GroupMember.view_token_hash, GroupInvite.token_hash),
    which only works if the same token always hashes to the same
    value. A salted make_password hash can't be searched, only
    checked one row at a time, and the hash columns are unique
    precisely so they can be queried. A slow KDF would buy nothing
    here: the token is 256 bits of random with no dictionary to
    grind. Keying with SECRET_KEY means a leaked database alone
    can't match tokens to rows.
    """
    return hmac.new(settings.SECRET_KEY.encode(), token.encode(),
                    hashlib.sha256).hexdigest()


def generate_token() -> Tuple[str, str]:
    """
    Mint a fresh secret token: returns (raw, hash).

    The raw value is returned to the caller exactly once by the
    generate endpoint (view links) or the invite mail (invites),
    and never stored. Overwriting the stored hash is what
    invalidates the previous token, so every regenerate call
    rotates.
    """
    raw = token_urlsafe(32)  # 256 bits of entropy, url-safe by construction
    return raw, hash_token(raw)
