"""Measures the matching.

python -m evaluation.run tuning    seeds and mistakes that the rules were tuned on
python -m evaluation.run final     other seeds, and also mistakes that were never tuned for
python -m evaluation.run speed     time for 10,000 invoices
python -m evaluation.run weights   what each fact is worth, counted on the tuning seeds
"""

import sys
from collections.abc import Callable, Iterable, Mapping
from time import perf_counter

from gstr2b_match import samples
from gstr2b_match.matching.bookings import group_rows
from gstr2b_match.matching.candidates import CandidateIndex
from gstr2b_match.matching.engine import match
from gstr2b_match.reading.portal_json import read_portal_json
from gstr2b_match.reading.register import find_header, read_register, suggest_columns
from gstr2b_match.reading.tables import read_sheets

from .baselines import as_typed, cleaned, look_up
from .files import register_xlsx, statement_json
from .generator import MONTH, make_case
from .kinds import HELD_OUT, TUNED, Mistake
from .score import Score, pairs_in
from .weights import show_weights

TUNING_SEEDS = range(1, 21)
FINAL_SEEDS = range(1001, 1041)
INVOICES = 500
METHODS = ("exact", "clean-up", "gstr2b-match")


def evaluate(seeds: Iterable[int], mistakes: Mapping[Mistake, int]) -> dict[str, Score]:
    scores = {method: Score() for method in METHODS}
    for seed in seeds:
        case = make_case(seed, INVOICES, mistakes)
        scores["exact"].add(case, look_up(case.entries, case.documents, as_typed), {})
        scores["clean-up"].add(case, look_up(case.entries, case.documents, cleaned), {})
        automatic, questions = pairs_in(match(case.entries, case.documents))
        scores["gstr2b-match"].add(case, automatic, questions)
    return scores


def show(seeds: range, scores: Mapping[str, Score]) -> None:
    print(
        f"{len(seeds)} synthetic registers with {INVOICES} invoices each, "
        f"seeds {seeds[0]} to {seeds[-1]}\n"
    )
    print(f"{'method':28}{'pairs':>8}{'automatic':>11}{'asked':>9}{'missed':>9}", end="")
    print(f"{'wrong automatic':>18}{'claimed twice':>15}{'questions':>11}")
    for method, score in scores.items():
        shares = _shares(score.true_pairs, score.found, score.asked)
        wrong = f"{score.wrong} of {score.automatic}"
        print(f"{method:28}{shares}{wrong:>18}{score.twice:15}{score.questions:11}")
    own = scores["gstr2b-match"]
    if own.wrong == 0:
        # The “rule of three” for something that did not happen in n trials.
        limit = own.automatic // 3
        print(f"\nNone was wrong. The true share can still be up to 1 in {limit} (95% confidence).")

    print(f"\n{'mistake in the row':28}{'pairs':>8}{'automatic':>11}{'asked':>9}", end="")
    print(f"{'missed':>9}{'wrong automatic':>18}")
    held_out = {mistake.__name__ for mistake in HELD_OUT}
    for kind in sorted(own.by_kind, key=lambda name: (name in held_out, name)):
        counts = own.by_kind[kind]
        shares = _shares(counts["true"], counts["found"], counts["asked"])
        print(f"{kind + (' *' if kind in held_out else ''):28}{shares}{counts['wrong']:18}")
    if held_out & own.by_kind.keys():
        print("* never used while the rules were tuned")


def _shares(total: int, found: int, asked: int) -> str:
    if not total:  # a row for two invoices belongs to neither of them
        return f"{0:8}{'-':>11}{'-':>9}{'-':>9}"
    missed = total - found - asked
    return f"{total:8}{found / total:11.2%}{asked / total:9.2%}{missed / total:9.2%}"


def measure_speed() -> None:
    case = make_case(1, 10_000, TUNED)
    books = register_xlsx(case.entries, ())
    portal = statement_json(case.documents, samples.GSTIN, MONTH)

    def read_books() -> None:
        sheets = read_sheets(books)
        header = find_header(sheets)
        read_register(sheets, header, suggest_columns(header.names))

    tasks: dict[str, Callable[[], object]] = {
        "read the register (Excel)": read_books,
        "read GSTR-2B (JSON)": lambda: read_portal_json([portal]),
        "match them": lambda: match(case.entries, case.documents),
    }
    print(f"{len(case.entries)} rows in the register, {len(case.documents)} documents in GSTR-2B")
    bookings = group_rows(case.entries, case.documents)
    index = CandidateIndex(bookings, case.documents)
    compared = sum(len(index.candidates(booking)) for booking in bookings)
    print(f"{compared} of {len(bookings) * len(case.documents)} possible pairs are compared")
    for name, task in tasks.items():
        times = []
        for _ in range(5):
            start = perf_counter()
            task()
            times.append(perf_counter() - start)
        print(f"{name:28}{min(times):6.1f} to {max(times):.1f} seconds in 5 runs")


def main() -> None:
    task = sys.argv[1] if len(sys.argv) == 2 else ""
    if task == "tuning":
        show(TUNING_SEEDS, evaluate(TUNING_SEEDS, TUNED))
    elif task == "final":
        show(FINAL_SEEDS, evaluate(FINAL_SEEDS, TUNED | HELD_OUT))
    elif task == "speed":
        measure_speed()
    elif task == "weights":
        show_weights(TUNING_SEEDS, INVOICES, TUNED)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
