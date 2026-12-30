"""Figures a Companies Act bank or insurer format leaves unprinted, worked out from its rows.

The bank format (SI 2008/410, Schedule 2) has no total income line, and in the bank and
insurer formats "Total liabilities" includes capital and reserves, often with no equity
total. Both sums are only returned when the whole statement adds up to them: an unknown
or misread row means no figure, never a partial one.
"""

from __future__ import annotations

import re

from .scan_table import Row, Table, clean_label, close, pick


def _label(row: Row) -> str:
    """The label without a sub-item letter or a leading "Less"."""
    return re.sub(r"^(\([a-z0-9]{1,3}\)\s*|less:?\s+)+", "", clean_label(row.label), flags=re.I).strip().lower()


def _decimals(rows: list[Row], col: int) -> int:
    return max((r.values[col][1] for r in rows if col in r.values), default=0)


def _is_subtotal(value: float, kept: list[float], decimals: int) -> bool:
    """Is this the sum of the last two or more rows? (Sign ignored: "Total operating
    expenses" may be printed either way.)"""
    total = 0.0
    for n, v in enumerate(reversed(kept), 1):
        total += v
        if n >= 2 and close(abs(total), abs(value), decimals):
            return True
    return False


# --- total income ------------------------------------------------------------------------------

_NET = re.compile(r"^net (interest|fees?|commissions?)\b")
_BAD_DEBT = re.compile(r"provision|impairment|written off|\bbad\b|doubtful|credit loss")
_PAID = re.compile(r"^(interest|fees?|commissions?)\b.*\b(payable|paid|expenses?)\b")
_EARNED = re.compile(
    r"\b(interest|fees?|commissions?|finance)\b.*\b(receivable|income)\b|debt securities|fixed.income securities"
    r"|^dividend|^income from |\bdealing\b|^other (operating )?income\b|^(rental|leasing|lease) income"
    r"|\b(gains?|loss(es)?)\b.*\b(financial|derivatives?|exchange|fair value|hedg)|exchange (income|gains?|profits?)")
_COST = re.compile(r"administrative|expenses?\b|\bstaff\b|depreciation|amortisation|operating (charges?|costs?)"
                   r"|\blevy\b|\blevies\b|donations?|charitable")
_SUBTOTAL = re.compile(r"profit|loss|^total|operating income|net income")
_STATUTORY_INCOME = re.compile(r"interest.*receivable")  # IFRS statements say "interest income"


def total_income(table: Table, col: int) -> tuple[float, int] | None:
    """(total income, decimals) of a statutory bank profit and loss account, in the table's
    units: interest, dividends, fees, dealing and other operating income, less interest and
    fees paid. Only when that, less every charge below, is the printed profit before tax."""
    found = pick(table, "profit_before_tax")
    if not found or col not in found[0].values:
        return None
    pbt_row = found[0]
    rows = [r for r in table.rows if r.y < pbt_row.y and col in r.values]
    if not any(_STATUTORY_INCOME.search(_label(r)) for r in rows):
        return None
    decimals = _decimals([*rows, pbt_row], col)
    income: list[float] = []
    charges: list[tuple[str, float]] = []
    every: list[float] = []  # signed rows so far, for recognising subtotals
    seen: set[str] = set()
    for row in rows:
        label, value = _label(row), row.values[col][0]
        if not value:  # adds nothing; the "£000" under the years reads as a row of noughts
            continue
        # "Total operating expenses" reads like one more expense: see if it is a total first.
        if label.startswith("total") and _is_subtotal(value, every, decimals):
            continue
        if _NET.match(label):
            kind = label.split()[1].rstrip("s")
            if kind in seen:  # its two sides are already counted
                continue
            signed = value
            income.append(signed)
        elif _BAD_DEBT.search(label):
            charges.append((label, value))
            signed = value
        elif _PAID.match(label):
            seen.add(label.split()[0].rstrip("s"))
            signed = -abs(value)
            income.append(signed)
        elif _EARNED.search(label):
            seen.add("interest" if "interest" in label else "fee" if "fee" in label else "other")
            signed = value
            income.append(signed)
        elif _COST.search(label):
            charges.append((label, value))
            signed = value
        elif (not label or _SUBTOTAL.search(label)) and _is_subtotal(value, every, decimals):
            continue
        else:
            return None  # a row we can't place: the sum might leave income out
        every.append(signed)
    if not income or not charges:
        return None
    # Charges are printed either all in brackets or all without; a write-back is the opposite.
    bracketed = next((v for _, v in charges if v), 0.0) < 0
    total = sum(income)
    after = total + sum(v if bracketed else -v for _, v in charges)
    if not close(after, pbt_row.values[col][0], decimals):
        return None
    return total, decimals


# --- total equity ------------------------------------------------------------------------------

_TOTAL_LIABILITIES = re.compile(
    r"^total\s*liabilities(\s*and\s*(shareholders['’ ]*funds|capital\s*and\s*reserves|equity))?$")
_TOTAL_ASSETS = re.compile(r"^total\s*assets$")
# Insurers' liabilities whose names look like capital ("claims reserve").
_NOT_CAPITAL = re.compile(r"technical|unearned|unexpired|claims|outstanding|long.?term business|future appropriation"
                          r"|subordinated|(?<!share )premiums")
_CAPITAL = re.compile(r"share capital|share premium|reserve|profit and loss|income and expenditure"
                      r"|retained (earnings|profits?|surplus)|other equity|equity instruments|additional tier|perpetual"
                      r"|minority interest|non.?controlling|capital contribution|own shares")
_LIABILITY = re.compile(r"provision|deposit|creditor|accrual|deferred|liabilit|debt securit|customer|derivative"
                        r"|\btax|pension|lease|borrowing|reinsur|amounts (owed|due)|\bloan")


def _unlabelled_equity(table: Table, col: int, liabilities: Row, end: Row) -> tuple[float, int] | None:
    """Equity printed under "Total liabilities" as a total with no label (Weatherbys). Only when
    the rows above it, in this column or the year's other one, add up to it, and it and total
    liabilities make total assets."""
    below = [r for r in table.rows if liabilities.y < r.y < end.y]
    found = next((r for r in below if col in r.values and not _label(r) and r.values[col][0]), None)
    if found is None:
        return None
    same_year = [c for c, (_, name) in enumerate(table.columns) if name == table.columns[col][1]]
    parts = [(r, c) for r in below if r.y < found.y for c in same_year if c in r.values]
    value, decimals, _ = found.values[col]
    if not any("share capital" in _label(r) for r, _ in parts) \
            or not close(sum(r.values[c][0] for r, c in parts), value, decimals) \
            or not close(liabilities.values[col][0] + value, end.values[col][0], decimals):
        return None
    return value, decimals


def total_equity(table: Table, col: int) -> tuple[float, int] | None:
    """(capital and reserves, decimals) of a statutory balance sheet, in the table's units.
    Only when the total of liabilities and capital equals total assets and the rows between
    them add up to it."""
    start = next((r for r in table.rows if col in r.values and _TOTAL_ASSETS.match(_label(r))), None)
    if start is None:
        return None
    totals = [r for r in table.rows
              if r.y > start.y and col in r.values and _TOTAL_LIABILITIES.match(_label(r))]
    # "Total liabilities" may stop short of equity, with "... and equity" further down.
    end = next((r for r in totals if close(start.values[col][0], r.values[col][0], _decimals([r], col))), None)
    if end is None:
        return None  # liabilities without equity, as under IFRS
    if totals[0] is not end:
        found = _unlabelled_equity(table, col, totals[0], end)
        if found:
            return found
    rows = [r for r in table.rows if start.y < r.y < end.y and col in r.values]
    decimals = _decimals([*rows, start, end], col)
    total = end.values[col][0]
    kept: list[float] = []
    capital: list[float] = []
    share_capital = closed = False
    for row in rows:
        label, value = _label(row), row.values[col][0]
        if not value:
            continue
        if (not label or label.startswith("total")) and _is_subtotal(value, kept, decimals):
            continue
        kept.append(value)
        if _CAPITAL.search(label) and not _NOT_CAPITAL.search(label):
            if closed:
                return None  # capital lines split in two: a row between them wasn't recognised
            capital.append(value)
            share_capital = share_capital or "share capital" in label
            continue
        if capital:
            closed = True
            if not (_NOT_CAPITAL.search(label) or _LIABILITY.search(label)):
                return None  # could be one more reserve under its own name
    if not share_capital or not close(sum(kept), total, decimals):
        return None
    return sum(capital), decimals
