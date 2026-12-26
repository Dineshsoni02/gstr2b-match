"""Writes the sample files of the program: python -m evaluation.samples"""

from dataclasses import replace

from gstr2b_match import samples
from gstr2b_match.matching.engine import Group, match
from gstr2b_match.reading.statement import REJECTED

from .files import register_csv, register_xlsx, statement_json, statement_xlsx
from .generator import make_case
from .kinds import TUNED

SEED = 13
INVOICES = 110


def main() -> None:
    case = make_case(SEED, INVOICES, TUNED)
    lines = match(case.entries, case.documents)
    clear = [line.document for line in lines if line.group is Group.MATCHED and line.document]
    # In the Invoice Management System the buyer can keep a document pending, accept it later or
    # reject it. The portal then makes a new GSTR-2B for the same month.
    accepted_later, now_pending, now_rejected = clear[0], clear[20], clear[40]
    first = [d for d in case.documents if d != accepted_later]
    newer = [
        replace(d, no_credit_reason=REJECTED) if d == now_rejected else d
        for d in case.documents
        if d != now_pending
    ]
    title = f"{samples.CLIENT}, synthetic data", f"Purchase Register, {samples.MONTH.label}", ""
    contents = (
        register_xlsx(case.entries, title),
        register_csv(case.entries),
        statement_json(first, samples.GSTIN, samples.MONTH),
        statement_xlsx(first, samples.GSTIN, samples.MONTH),
        statement_json(newer, samples.GSTIN, samples.MONTH, generated=18),
    )
    for name, content in zip(samples.FILES, contents, strict=True):
        samples.path_of(name).write_bytes(content)


if __name__ == "__main__":
    main()
