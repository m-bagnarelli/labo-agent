"""Medical order domain: lifecycle status.

The order's own lifecycle is independent of the conversation FSM
(docs/database.md). Extraction/validated-data models arrive in F2.
"""

from enum import StrEnum


class OrderStatus(StrEnum):
    EXTRACTED = "extracted"
    VALIDATED = "validated"
    CONFIRMED = "confirmed"
    LOADED = "loaded"
    FAILED = "failed"
