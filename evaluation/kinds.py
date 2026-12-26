"""The mistakes that the generator puts into the books.

TUNED kinds were used while points and rules were tuned. HELD_OUT kinds were chosen before the
first tuning run and are generated only for the final test. They show how the matching copes with
mistakes that nobody prepared it for.

Where the kinds come from:
- separators, typing mistakes, rounding, wrong GSTIN: https://ai.icai.org/usecases_details.php?id=183
- prefixes, leading zeros, dates, wrong amounts, duplicates, credit notes, amendments:
  https://gstzen.in/a/gst-invoice-mismatch-causes-and-solutions.html
- only the running number, IGST instead of CGST and SGST, rounding:
  https://docs.frappe.io/erpnext/purchase-reconciliation-gstr-2b-mismatch
- late filing, date of the goods receipt, wrong rate, GSTIN of somebody else:
  https://tallysolutions.com/gst/gstr-2b-reconciliation-mismatches-how-to-fix/
- one booking for several invoices:
  https://docs.cleartax.in/product-help-and-support/clear-finance-cloud/gst-compliance/gstr-2b-vs-pr-recon
Day and month swapped, look-alike characters, own voucher numbers, swapped digits in amounts and
the invoice total in the wrong column are my own additions.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from random import Random

from gstr2b_match.documents import Amounts, BookEntry, PortalDocument
from gstr2b_match.gstin import ALPHABET

from .world import PAISA, Supplier, taxes


@dataclass(slots=True)
class Draft:
    """One document of a supplier and how it ends up in the books."""

    supplier: Supplier
    document: PortalDocument
    rows: list[BookEntry]
    repeats: list[BookEntry] = field(default_factory=list)  # rows that book it again
    kinds: list[str] = field(default_factory=list)
    others: list["Draft"] = field(default_factory=list)  # further documents booked in this row

    @property
    def row(self) -> BookEntry:
        return self.rows[0]

    def change(self, **values: object) -> None:
        self.rows = [replace(row, **values) for row in self.rows]  # type: ignore[arg-type]


# Changes the draft and says whether that was possible. If not, the caller drops the draft.
type Mistake = Callable[[Draft, Random, list[Supplier]], bool]


def separators(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    number = draft.row.number
    draft.change(number=re.sub(r"[-/]", random.choice(("-", "/", " ", "")), number))
    return draft.row.number != number


def leading_zeros(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    number = draft.row.number
    draft.change(number=re.sub(r"(?<!\d)0+(?=\d)", "", number))
    return draft.row.number != number


def year_left_out(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    number = draft.row.number
    shorter = re.sub(r"(?<!\d)(26-?27|202611)[-/]?", "", number).strip("-/")
    draft.change(number=shorter)
    return shorter != number and re.search(r"\d", shorter) is not None


def running_number_only(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    number = draft.row.number
    digits = re.findall(
        r"\d+", re.sub(r"(?<!\d)(26-?27|202611)(?=[-/A-Z\d])|[-/]26-27$", "", number)
    )
    draft.change(number=digits[-1].lstrip("0"))
    return draft.row.number != number


def typing_mistake(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    number = draft.row.number
    places = [i for i, character in enumerate(number) if character.isalnum()]
    i = random.choice(places)
    pool = "0123456789" if number[i].isdigit() else "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    typed = random.choice((random.choice(pool.replace(number[i], "")), "", number[i] * 2))
    draft.change(number=number[:i] + typed + number[i + 1 :])
    return True


def swapped_digits(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    swapped = _swap_neighbours(draft.row.number, random)
    if swapped is not None:
        draft.change(number=swapped)
    return swapped is not None


def _swap_neighbours(text: str, random: Random) -> str | None:
    places = [
        i
        for i in range(len(text) - 1)
        if text[i].isdigit() and text[i + 1].isdigit() and text[i] != text[i + 1]
    ]
    if not places:
        return None
    i = random.choice(places)
    return text[:i] + text[i + 1] + text[i] + text[i + 2 :]


def rounding(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    amounts = draft.row.amounts
    whole = Decimal(1)
    draft.change(
        amounts=Amounts(
            amounts.taxable.quantize(whole if random.random() < 0.5 else PAISA).quantize(PAISA),
            amounts.igst.quantize(whole).quantize(PAISA),
            amounts.cgst.quantize(whole).quantize(PAISA),
            amounts.sgst.quantize(whole).quantize(PAISA),
        )
    )
    return draft.row.amounts != amounts


def booked_later(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    draft.change(dated=draft.row.dated + timedelta(days=random.randint(1, 20)))
    return True


def other_tax_head(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    amounts = draft.row.amounts
    if amounts.igst:
        half = (amounts.igst / 2).quantize(PAISA)
        changed = Amounts(amounts.taxable, cgst=half, sgst=amounts.igst - half)
    else:
        changed = Amounts(amounts.taxable, igst=amounts.cgst + amounts.sgst)
    draft.change(amounts=changed)
    return True


def wrong_rate(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    rate = random.choice([Decimal(r) for r in (5, 12, 18, 28) if r != draft.supplier.rate])
    draft.change(amounts=taxes(draft.row.amounts.taxable, rate, draft.supplier.gstin))
    return True


def wrong_amount(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    """18,000 becomes 16,200 or 1,800. The program computes the tax from the wrong amount."""
    digits = str(draft.row.amounts.taxable)
    i = random.randrange(len(digits) - 3)
    typed = random.choice((random.choice("123456789".replace(digits[i], "")), ""))
    wrong = Decimal(digits[:i] + typed + digits[i + 1 :] or "0")
    draft.change(amounts=taxes(wrong, draft.supplier.rate, draft.supplier.gstin))
    return wrong > 0


def gstin_of_other_state(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    draft.change(gstin=draft.supplier.sister_gstin)
    return True


def gstin_typing_mistake(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    gstin = draft.row.gstin
    i = random.randrange(15)
    pool = [c for c in ALPHABET if c.isdigit() == gstin[i].isdigit() and c != gstin[i]]
    draft.change(gstin=gstin[:i] + random.choice(pool) + gstin[i + 1 :])
    return True


def booked_twice(draft: Draft, random: Random, suppliers: list[Supplier]) -> bool:
    again = Draft(draft.supplier, draft.document, [draft.row])
    if random.random() < 0.5:
        random.choice((separators, leading_zeros, booked_later))(again, random, suppliers)
    draft.repeats.append(again.row)
    return True


def two_rows(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    amounts = draft.row.amounts
    share = Decimal(random.randint(10, 90)) / 100

    def part(amount: Decimal) -> Decimal:
        return (amount * share).quantize(PAISA)

    first = Amounts(
        part(amounts.taxable), part(amounts.igst), part(amounts.cgst), part(amounts.sgst)
    )
    second = Amounts(
        amounts.taxable - first.taxable,
        amounts.igst - first.igst,
        amounts.cgst - first.cgst,
        amounts.sgst - first.sgst,
    )
    draft.rows = [replace(draft.row, amounts=first), replace(draft.row, amounts=second)]
    return first.taxable > 0 and second.taxable > 0


def amended_by_supplier(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    """The books keep what was on the paper, GSTR-2B has the corrected version."""
    old = draft.document
    number, amounts = old.number, old.amounts
    if random.random() < 0.5:
        number = f"{number[:15]}R"
    else:
        amounts = taxes(amounts.taxable + random.randint(1, 900), draft.supplier.rate, old.gstin)
    draft.document = replace(
        old, number=number, amounts=amounts, original_number=old.number, original_date=old.dated
    )
    return True


def look_alikes(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    number = draft.row.number
    draft.change(number=number.translate(str.maketrans("015", "OIS")))
    return draft.row.number != number


def day_and_month_swapped(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    dated = draft.row.dated
    if dated.day > 12 or dated.day == dated.month:
        return False
    draft.change(dated=date(dated.year, dated.day, dated.month))
    return True


def own_voucher_number(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    draft.change(number=f"PUR-{random.randint(100, 1999)}")
    return True


def total_as_taxable(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    amounts = draft.row.amounts
    draft.change(amounts=replace(amounts, taxable=amounts.taxable + amounts.tax))
    return True


def swapped_digits_in_amount(draft: Draft, random: Random, _: list[Supplier]) -> bool:
    swapped = _swap_neighbours(str(draft.row.amounts.taxable), random)
    if swapped is None:
        return False
    draft.change(amounts=taxes(Decimal(swapped), draft.supplier.rate, draft.supplier.gstin))
    return True


def gstin_of_another_supplier(draft: Draft, random: Random, suppliers: list[Supplier]) -> bool:
    other = random.choice([supplier for supplier in suppliers if supplier is not draft.supplier])
    draft.change(gstin=other.gstin, supplier=other.name)
    return True


def two_invoices_in_one_row(draft: Draft, _: Random, __: list[Supplier]) -> bool:
    """The generator puts another document of the same supplier into “others” first."""
    if not draft.others:
        return False
    other = draft.others[0]
    numbers = f"{draft.row.number}, {other.row.number}"
    draft.change(number=numbers, amounts=draft.row.amounts + other.row.amounts)
    other.rows = []
    return True


# kind -> how often it is chosen, compared with the others
TUNED: dict[Mistake, int] = {
    separators: 4,
    leading_zeros: 4,
    year_left_out: 4,
    running_number_only: 4,
    typing_mistake: 2,
    swapped_digits: 2,
    rounding: 4,
    booked_later: 4,
    other_tax_head: 1,
    wrong_rate: 1,
    wrong_amount: 1,
    gstin_of_other_state: 1,
    gstin_typing_mistake: 1,
    booked_twice: 1,
    two_rows: 2,
    amended_by_supplier: 1,
}
HELD_OUT: dict[Mistake, int] = {
    look_alikes: 1,
    day_and_month_swapped: 1,
    own_voucher_number: 1,
    total_as_taxable: 1,
    swapped_digits_in_amount: 1,
    gstin_of_another_supplier: 1,
    two_invoices_in_one_row: 1,
}
# Kinds that would make no sense or no difference together with another one.
ONLY_ALONE = {two_invoices_in_one_row, own_voucher_number, amended_by_supplier}
