"""The code that connects the browser extension to this EchoSub. The user reads it in the control window and types it into the extension once."""

import hmac
import secrets

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # without 0, O, 1, I and L, which look alike
LENGTH = 8


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))


def is_code(text: str) -> bool:
    return len(text) == LENGTH and set(text) <= set(ALPHABET)


def shown(code: str) -> str:
    """Easier to read and type; the extension ignores the dash."""
    return f"{code[:4]}-{code[4:]}"


def matches(code: str, given: str) -> bool:
    """An unusable code matches nothing, so a missing one can never leave the door open."""
    return is_code(code) and hmac.compare_digest(code.encode(), given.encode())
