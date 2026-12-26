"""Makes suppliers and the documents that they report. All of it is synthetic."""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from random import Random

from gstr2b_match.dates import Month, financial_year
from gstr2b_match.documents import Amounts, Kind, PortalDocument
from gstr2b_match.gstin import check_character

CLIENT_STATE = "27"
STATES = ("27", "27", "27", "24", "29", "07", "33", "06", "09", "19")
TRADES = ("Packaging", "Steel", "Stationery", "Transport", "Hardware", "Chemicals", "Printing")
PREFIXES = ("INV", "GST", "TI", "SI", "A", "S", "DEL", "MUM", "KA", "SB", "GT", "TAX")
# How suppliers write their numbers: p prefix, b branch, y financial year, n running number.
STYLES = (
    "{p}/{y}/{n:04d}",
    "{p}/{y}/{n}",
    "{p}-{n:05d}",
    "{p}{n:04d}",
    "{n}",
    "{n:04d}/{y}",
    "{yy}/{p}{n:04d}",
    "{p}{ym}{n:03d}",
    "{p}/{b}/{n}",
    "{p}-{y}-{n:03d}",
)
RATES = (Decimal(5), Decimal(18), Decimal(18), Decimal(18), Decimal(40))
PAISA = Decimal("0.01")


@dataclass(slots=True)
class Supplier:
    name: str
    gstin: str
    sister_gstin: str  # registration of the same company in another state
    style: str
    prefix: str
    rate: Decimal
    prices: tuple[Decimal, ...]  # some suppliers always bill the same amounts
    last_numbers: dict[str, int]  # per series; some suppliers have one series per branch
    other_customers: int  # how fast the running number grows between two of our invoices


def make_gstin(random: Random, state: str, pan: str = "") -> str:
    """The fourth letter of a PAN names the type of holder. X is no such type, so these
    numbers pass the check digit but should not belong to anybody."""
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    pan = pan or (
        "".join(random.choices(letters, k=3))
        + "X"
        + random.choice(letters)
        + f"{random.randrange(10000):04d}"
        + random.choice(letters)
    )
    first = f"{state}{pan}1Z"
    return first + check_character(first)


def make_suppliers(random: Random, count: int) -> list[Supplier]:
    suppliers = []
    for number in range(1, count + 1):
        state = random.choice(STATES)
        gstin = make_gstin(random, state)
        other = random.choice([code for code in STATES if code != state])
        fixed = random.randint(1, 3) if random.random() < 0.25 else 0
        start = int(math.exp(random.uniform(1, 8)))
        suppliers.append(
            Supplier(
                name=f"{random.choice(TRADES)} Supplier {number:02d}",
                gstin=gstin,
                sister_gstin=make_gstin(random, other, gstin[2:12]),
                style=random.choice(STYLES),
                prefix=random.choice(PREFIXES),
                rate=random.choice(RATES),
                prices=tuple(make_price(random) for _ in range(fixed)),
                last_numbers={"1": start, "2": start + random.randint(0, 9), "note": start // 20},
                other_customers=random.choice((0, 1, 3, 10, 40)),
            )
        )
    return suppliers


def make_price(random: Random) -> Decimal:
    price = Decimal(str(round(math.exp(random.gauss(8.6, 1.3)), 2)))
    price = max(price, Decimal(50))
    return price.quantize(Decimal(1) if random.random() < 0.4 else PAISA)


def taxes(taxable: Decimal, rate: Decimal, supplier_gstin: str) -> Amounts:
    """The same state pays CGST and SGST, another state pays IGST."""
    taxable = taxable.quantize(PAISA)
    if supplier_gstin[:2] == CLIENT_STATE:
        half = percent(taxable, rate / 2)
        return Amounts(taxable, cgst=half, sgst=half)
    return Amounts(taxable, igst=percent(taxable, rate))


def percent(amount: Decimal, rate: Decimal) -> Decimal:
    return (amount * rate / 100).quantize(PAISA, rounding=ROUND_HALF_UP)


def write_number(random: Random, supplier: Supplier, dated: date, kind: Kind) -> str:
    step = 1 + random.randint(0, 2 * supplier.other_customers)
    if kind is not Kind.INVOICE:
        supplier.last_numbers["note"] += 1
        return f"{'CN' if kind is Kind.CREDIT_NOTE else 'DN'}/{supplier.last_numbers['note']}"
    branch = random.choice("12") if "{b}" in supplier.style else "1"
    supplier.last_numbers[branch] += step
    year = financial_year(dated) % 100
    return supplier.style.format(
        p=supplier.prefix,
        b=branch,
        y=f"{year}-{year + 1}",
        yy=f"{year}{year + 1}",
        ym=f"{dated:%Y%m}",
        n=supplier.last_numbers[branch],
    )


def make_documents(
    random: Random, suppliers: list[Supplier], count: int, month: Month
) -> list[tuple[Supplier, PortalDocument]]:
    """A few suppliers send most of the invoices, as usual."""
    weights = [1 / (rank + 3) for rank in range(len(suppliers))]
    first = date(month.year, month.month, 1)
    chosen = sorted(
        (first + timedelta(days=random.randrange(28)), position)
        for position in random.choices(range(len(suppliers)), weights, k=count)
    )
    documents = []
    for dated, position in chosen:
        supplier = suppliers[position]
        kind = random.choices((Kind.INVOICE, Kind.CREDIT_NOTE, Kind.DEBIT_NOTE), (94, 5, 1))[0]
        price = random.choice(supplier.prices) if supplier.prices else make_price(random)
        if kind is not Kind.INVOICE:
            price = (price / random.choice((2, 4, 5, 10))).quantize(PAISA)
        documents.append(
            (
                supplier,
                PortalDocument(
                    kind=kind,
                    gstin=supplier.gstin,
                    supplier=supplier.name,
                    number=write_number(random, supplier, dated, kind),
                    dated=dated,
                    amounts=taxes(price, supplier.rate, supplier.gstin),
                    filed_on=first + timedelta(days=random.randint(33, 41)),
                ),
            )
        )
    return documents
