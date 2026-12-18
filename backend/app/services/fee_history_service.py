"""Shared helpers for month-granular student_fee_history resolution and non_billing_months checks."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID


def month_first_day(fee_month: str) -> date:
    """Return the 1st day of YYYY-MM as a date."""
    return date(int(fee_month[:4]), int(fee_month[5:7]), 1)


def resolve_month_amount_due(
    history_rows: list[Any],
    *,
    fee_month: str,
    fallback_amount: Decimal,
) -> Decimal | None:
    """Resolve the effective monthly_fee_amount for fee_month using student_fee_history.

    Returns:
      - The matching history row's monthly_fee_amount if covered.
      - None if history rows exist for the student and fee_month precedes all history rows.
      - fallback_amount if no history rows exist (e.g., legacy or unit-test mock sessions).
    """
    if not history_rows:
        return fallback_amount

    target = month_first_day(fee_month)
    for row in history_rows:
        eff_from = row.effective_from
        eff_to = row.effective_to
        if eff_from <= target and (eff_to is None or eff_to >= target):
            return row.monthly_fee_amount
    return None


def is_non_billing_month(
    non_billing_set: set[tuple[UUID | None, str]],
    *,
    batch_id: UUID,
    fee_month: str,
) -> bool:
    """Return True if fee_month is marked non-billing for the institute or specific batch."""
    return (None, fee_month) in non_billing_set or (batch_id, fee_month) in non_billing_set
