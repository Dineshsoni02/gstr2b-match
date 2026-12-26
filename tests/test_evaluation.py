"""The measurement itself: the generator, the baselines and the counting."""

from collections import Counter
from collections.abc import Mapping

import pytest

from evaluation.baselines import as_typed, cleaned, look_up
from evaluation.generator import Case, make_case
from evaluation.kinds import HELD_OUT, TUNED, Mistake
from evaluation.run import FINAL_SEEDS, TUNING_SEEDS, evaluate, show
from evaluation.score import Score
from gstr2b_match.documents import with_keys

from .build import STRANGER, amounts, document, row


def test_a_seed_always_makes_the_same_case() -> None:
    assert make_case(5, 100, TUNED) == make_case(5, 100, TUNED)
    assert make_case(5, 100, TUNED) != make_case(6, 100, TUNED)


def test_the_final_test_uses_other_seeds_and_more_mistakes() -> None:
    assert not set(FINAL_SEEDS) & set(TUNING_SEEDS)
    assert not HELD_OUT.keys() & TUNED.keys()


@pytest.mark.parametrize("mistake", [*TUNED, *HELD_OUT], ids=lambda mistake: mistake.__name__)
def test_every_mistake_leaves_a_difference(mistake: Mistake) -> None:
    only: Mapping[Mistake, int] = {mistake: 1}
    case = make_case(3, 300, only)
    document_with = {item.key: item for item in case.documents}
    belongs_to = case.truth | case.repeats
    rows_of = Counter(belongs_to.values())
    changed = [entry for entry in case.entries if mistake.__name__ in case.kinds[entry.key]]
    assert len(changed) >= 5
    for entry in changed:
        if entry.key not in belongs_to:
            continue  # the supplier did not report it, or one row stands for two invoices
        reported = document_with[belongs_to[entry.key]]
        looks_right = (entry.gstin, entry.number, entry.dated, entry.amounts) == (
            reported.gstin,
            reported.number,
            reported.dated,
            reported.amounts,
        )
        assert not looks_right or rows_of[reported.key] > 1 or reported.is_amendment


def test_rows_without_a_mistake_equal_their_document() -> None:
    case = make_case(4, 200, TUNED)
    document_with = {item.key: item for item in case.documents}
    clean = [entry for entry in case.entries if not case.kinds[entry.key]]
    pairs = [
        (entry, document_with[case.truth[entry.key]]) for entry in clean if entry.key in case.truth
    ]
    assert len(pairs) > 50
    for entry, reported in pairs:
        assert (entry.gstin, entry.number, entry.dated) == (
            reported.gstin,
            reported.number,
            reported.dated,
        )
        assert entry.amounts == reported.amounts


def test_lookup_finds_what_a_vlookup_finds() -> None:
    entries = with_keys([row("INV/45"), row("INV-0046", at=3), row("INV/45", gstin=STRANGER)])
    documents = with_keys(
        [document("INV/45"), document("INV/0046"), document("INV/45", "2026-11-20")]
    )
    assert look_up(entries, documents, as_typed) == {entries[0].key: documents[0].key}
    assert look_up(entries, documents, cleaned) == {
        entries[0].key: documents[0].key,
        entries[1].key: documents[1].key,
    }


def test_counts_right_wrong_asked_and_missed_pairs() -> None:
    entries = with_keys([row(f"INV/{n}", value=amounts(str(n))) for n in range(1, 7)])
    documents = with_keys([document(f"INV/{n}", value=amounts(str(n))) for n in range(1, 7)])
    e, d = [entry.key for entry in entries], [item.key for item in documents]
    # Row 6 books invoice 5 again, and nothing in the books belongs to invoice 6.
    case = Case(
        entries,
        documents,
        truth=dict(zip(e[:5], d[:5], strict=True)),
        repeats={e[5]: d[4]},
        kinds={key: ("rounding",) if key == e[1] else () for key in e},
    )
    score = Score()
    automatic = {e[0]: d[0], e[1]: d[2], e[4]: d[4], e[5]: d[4]}
    score.add(case, automatic, questions={e[2]: d[2], e[3]: d[5]})
    assert (score.true_pairs, score.found, score.asked, score.missed) == (5, 2, 1, 2)
    # The wrong ones: invoice 3 for row 2, and invoice 5 a second time for row 6.
    assert (score.wrong, score.twice, score.automatic, score.questions) == (2, 1, 4, 2)
    assert score.by_kind["rounding"] == {"wrong": 1, "true": 1}


def test_shows_the_result_as_a_table(capsys: pytest.CaptureFixture[str]) -> None:
    kinds = {
        "rounding": Counter(true=40, found=30, asked=9),
        "two_invoices_in_one_row": Counter(wrong=0),
    }
    lookup = Score(40, found=30, wrong=3, twice=2)
    own = Score(40, found=30, asked=9, questions=12, by_kind=kinds)
    show(FINAL_SEEDS, {"exact": lookup, "gstr2b-match": own})
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert "exact 40 75.00% 0.00% 25.00% 3 of 33 2 0" in lines
    assert "gstr2b-match 40 75.00% 22.50% 2.50% 0 of 30 0 12" in lines
    assert "rounding 40 75.00% 22.50% 2.50% 0" in lines
    assert "two_invoices_in_one_row * 0 - - - 0" in lines
    assert "None was wrong. The true share can still be up to 1 in 10 (95% confidence)." in lines


def test_no_wrong_automatic_match_on_the_tuning_seeds() -> None:
    """Guards the rules against later changes. The final test is only for reporting."""
    scores = evaluate(TUNING_SEEDS[:8], TUNED)
    own, lookup = scores["gstr2b-match"], scores["exact"]
    assert own.wrong == 0 < lookup.wrong
    assert own.found / own.true_pairs > 0.9 > lookup.found / lookup.true_pairs
