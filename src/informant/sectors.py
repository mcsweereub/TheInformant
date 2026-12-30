"""Banks and insurers have no turnover, so they get their own headline figures.

They are told apart by the SIC codes on the Companies House record. Insurance brokers
(66220) and holding companies (64205) are not in the lists: brokers have ordinary
turnover, and a holding company could be anything.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

Sector = Literal["bank", "insurer"]

BANK_SIC = frozenset({"64191"})
INSURER_SIC = frozenset({"65110", "65120", "65201", "65202"})

# Figures that mean nothing (or something else) for each kind of company. A bank's
# "revenue" can be all the interest it receives, and its balance sheet cash is narrower
# than other companies' cash. The last four belong to banks or insurers only.
NOT_APPLICABLE: dict[Sector | None, frozenset[str]] = {
    "bank": frozenset({"turnover", "cash", "insurance_revenue", "gross_written_premiums",
                       "charity_income", "charity_net_income"}),
    "insurer": frozenset({"turnover", "cash", "total_income", "customer_deposits",
                          "charity_income", "charity_net_income"}),
    None: frozenset({"total_income", "customer_deposits", "insurance_revenue", "gross_written_premiums"}),
}

# (field, label) in the order a view shows them. Premiums and insurance revenue are
# different measures (the basis changed with IFRS 17 in 2023): never one series.
HEADLINE: dict[Sector | None, tuple[tuple[str, str], ...]] = {
    "bank": (("total_income", "Total income"), ("profit_before_tax", "Profit before tax"),
             ("net_assets", "Total equity"), ("customer_deposits", "Customer deposits")),
    "insurer": (("insurance_revenue", "Insurance revenue"),
                ("gross_written_premiums", "Gross premiums written"),
                ("profit_before_tax", "Profit before tax"), ("net_assets", "Total equity")),
    None: (("turnover", "Turnover"), ("profit_loss", "Profit"), ("net_assets", "Net assets"),
           ("cash", "Cash")),
}


# A charity has no turnover or profit of its own to show: these take their places.
CHARITY_HEADLINE = (("charity_income", "Charity income"),
                    ("charity_net_income", "Net income/(spending)"))


def headline(sector: Sector | None, periods: Iterable[object] = ()) -> tuple[tuple[str, str], ...]:
    """HEADLINE for these FinancialPeriods: a charity's income in place of turnover and profit,
    which stay only if some year (a tagged filing) still has them."""
    periods = list(periods)
    charity = any(getattr(p, name) is not None for p in periods for name, _ in CHARITY_HEADLINE)
    if sector or not charity:
        return HEADLINE[sector]
    rest = tuple((name, label) for name, label in HEADLINE[None]
                 if name not in ("turnover", "profit_loss")
                 or any(getattr(p, name) is not None for p in periods))
    return CHARITY_HEADLINE + rest


def sector_of(sic_codes: Iterable[str]) -> Sector | None:
    codes = set(sic_codes)
    if codes & BANK_SIC:
        return "bank"
    if codes & INSURER_SIC:
        return "insurer"
    return None
