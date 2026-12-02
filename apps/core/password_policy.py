"""Which password hashers the site advertises, and why that is a list.

Argon2id is the target. It is memory-hard, so a stolen database is expensive to
crack even with GPUs. But ``PASSWORD_HASHERS`` may only name hashers that can
actually be imported: Django raises ``ValueError`` the moment it hashes or
checks a password, which takes sign-in, sign-up and admin login down at once.

So the list is built from what is installed. The slower legacy hashers stay in
it so existing hashes keep verifying, and ``deployment_check`` reports a missing
argon2-cffi as blocking, so production cannot ship on the fallback by accident.
"""

ARGON2 = "django.contrib.auth.hashers.Argon2PasswordHasher"
PBKDF2 = "django.contrib.auth.hashers.PBKDF2PasswordHasher"
PBKDF2_SHA1 = "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher"
SCRYPT = "django.contrib.auth.hashers.ScryptPasswordHasher"


def password_hashers(argon2_available):
    """Ordered hashers: newest first, every legacy verifier kept last."""
    preferred = [ARGON2] if argon2_available else []
    return preferred + [PBKDF2, PBKDF2_SHA1, SCRYPT]
