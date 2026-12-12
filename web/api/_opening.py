"""The opening, until the end of 2026 (UTC): the name's opening price, the Founding Guest patch, the opening case and
the curator's letter all end together. Its own module so the others can import it without a cycle."""

import datetime

OPENING_UNTIL = datetime.datetime(2027, 1, 1, tzinfo=datetime.timezone.utc)   # a 1 January
OPENING_ENDS = f"the end of {OPENING_UNTIL.year - 1}"
