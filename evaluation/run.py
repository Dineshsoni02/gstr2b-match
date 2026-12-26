"""Measures the matching.

python -m evaluation.run tuning    seeds and mistakes that the rules were tuned on
python -m evaluation.run final     other seeds, and also mistakes that were never tuned for
python -m evaluation.run speed     time for 10,000 invoices
python -m evaluation.run weights   what each fact is worth, counted on the tuning seeds
"""

import sys
from collections.abc import Iterable, Mapping
from time import perf_counter

from gstr2b_match.matching.engine import match

from .baselines import as_typed, cleaned, look_up
from .generator import make_case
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


def show(scores: Mapping[str, Score]) -> None:
    print("method         true pairs   automatic     asked    missed  wrong automatic  questions")
    for method, score in scores.items():
        total = score.true_pairs
        print(
            f"{method:14}{total:11}{score.found / total:11.2%}{score.asked / total:10.2%}"
            f"{score.missed / total:10.2%}{score.wrong:8} of {score.automatic:6}{score.questions:9}"
        )
    print("\nmistake                       true pairs   automatic     asked    missed    wrong")
    kinds = scores["gstr2b-match"].by_kind
    for kind in sorted(kinds, key=lambda name: (name in {m.__name__ for m in HELD_OUT}, name)):
        counts = kinds[kind]
        total = counts["true"] or 1
        missed = counts["true"] - counts["found"] - counts["asked"]
        print(
            f"{kind:30}{counts['true']:10}{counts['found'] / total:12.1%}"
            f"{counts['asked'] / total:10.1%}{missed / total:10.1%}{counts['wrong']:9}"
        )


def measure_speed() -> None:
    case = make_case(1, 10_000, TUNED)
    print(f"{len(case.entries)} rows in the register, {len(case.documents)} documents in GSTR-2B")
    for _ in range(3):
        start = perf_counter()
        match(case.entries, case.documents)
        print(f"{perf_counter() - start:.2f} seconds")


def main() -> None:
    task = sys.argv[1] if len(sys.argv) == 2 else ""
    if task == "tuning":
        show(evaluate(TUNING_SEEDS, TUNED))
    elif task == "final":
        show(evaluate(FINAL_SEEDS, TUNED | HELD_OUT))
    elif task == "speed":
        measure_speed()
    elif task == "weights":
        show_weights(TUNING_SEEDS, INVOICES, TUNED)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
