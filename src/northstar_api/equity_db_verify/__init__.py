"""The read-only sealed Equity database verifier (EI7E-D05, slice D05-T1).

A separate package: it imports neither the E1 read application package nor the
EI-7G synthetic journey operator, and neither imports it. It composes the
accepted Application read use cases over the accepted Infrastructure read-only
readers and connection, and the accepted Infrastructure schema initializers on
``:memory:`` only.

Importing this package opens, creates and loads no database.
"""

from northstar_api.equity_db_verify.cli import main

__all__ = ["main"]
