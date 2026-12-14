"""Signup screening (from BellexFire Tools guard.py, trimmed): one inbox written two ways is one person,
and well-known throwaway inbox domains cannot open accounts."""

THROWAWAY = {
    "mailinator.com", "guerrillamail.com", "guerrillamail.net", "sharklasers.com", "10minutemail.com",
    "temp-mail.org", "tempmail.com", "yopmail.com", "trashmail.com", "getnada.com", "dispostable.com",
    "maildrop.cc", "fakeinbox.com", "throwawaymail.com", "mintemail.com", "mohmal.com", "emailondeck.com",
}
DOTLESS = {"gmail.com", "googlemail.com"}


def domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


def throwaway(email: str) -> bool:
    return domain(email) in THROWAWAY


def email_key(email: str) -> str:
    """The inbox an address really reaches: +tags dropped everywhere, dots dropped for Gmail."""
    local, _, dom = email.lower().partition("@")
    local = local.split("+", 1)[0]
    if dom in DOTLESS:
        local = local.replace(".", "")
        dom = "gmail.com"
    return f"{local}@{dom}"
