"""Outcomes shared by repair records and CLI arguments."""

REPAIR_OUTCOMES = ("repaired", "partial", "stalled", "contract-contradiction")
RESOLVED_OUTCOME = "resolved"
REPAIR_PASS_OUTCOMES = (*REPAIR_OUTCOMES, RESOLVED_OUTCOME)
