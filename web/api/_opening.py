"""The opening, until the end of 2026 (UTC): the name's opening price, the Founding Guest patch, the opening case and
the curator's letter all end together, through is_opening(). Its own module so the others can import it without a
cycle."""

import datetime
import time

OPENING_UNTIL = datetime.datetime(2027, 1, 1, tzinfo=datetime.timezone.utc).timestamp()   # a 1 January
OPENING_ENDS = f"the end of {datetime.datetime.fromtimestamp(OPENING_UNTIL, datetime.timezone.utc).year - 1}"


def is_opening(at=None):
    """True before the opening ends; `at` is a Unix time, now by default."""
    return (time.time() if at is None else at) < OPENING_UNTIL
