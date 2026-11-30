"""Lockout rules for the login system (Milestone 1).

Every failed login shows the same message, whether the email is unknown, the password is
wrong or the account is locked. If a locked account answered differently, anyone could
use the login page to find out which email addresses have accounts. The message states
the lockout rule openly instead, so a locked-out person still knows what to do.
"""

MAX_FAILED_LOGINS = 5
INVALID_MESSAGE = (
    f"Invalid email or password. After {MAX_FAILED_LOGINS} wrong passwords in a row an account "
    "is locked; contact IT to unlock it."
)
