"""Counts how many pairs are right, wrong, asked and missed."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from gstr2b_match.matching.engine import Group, Line

from .generator import Case


@dataclass(slots=True)
class Score:
    """A pair is one row of the register with the document that it books."""

    true_pairs: int = 0
    found: int = 0  # automatically
    asked: int = 0  # the right pair was offered as a question
    wrong: int = 0  # automatic, but not a true pair
    twice: int = 0  # wrong because another row already has the invoice
    questions: int = 0
    by_kind: dict[str, Counter[str]] = field(default_factory=dict)

    @property
    def missed(self) -> int:
        return self.true_pairs - self.found - self.asked

    @property
    def automatic(self) -> int:
        return self.found + self.wrong

    def add(self, case: Case, automatic: Mapping[str, str], questions: Mapping[str, str]) -> None:
        # If an invoice was booked twice, either row may be matched, but not both.
        open_pairs = Counter(case.truth.values())
        self.true_pairs += open_pairs.total()
        self.questions += len(questions)

        def count(answers: Mapping[str, str], right_name: str, wrong_name: str) -> None:
            for entry in case.entries:
                answer = answers.get(entry.key)
                if answer is None:
                    continue
                right = case.truth.get(entry.key) or case.repeats.get(entry.key)
                outcome = right_name if answer == right and open_pairs[answer] else wrong_name
                if outcome == right_name:
                    open_pairs[answer] -= 1
                self._count_kinds(case.kinds[entry.key], outcome)
                if outcome == "found":
                    self.found += 1
                elif outcome == "asked":
                    self.asked += 1
                elif outcome == "wrong":
                    self.wrong += 1
                    self.twice += answer == right

        count(automatic, "found", "wrong")
        count(questions, "asked", "asked in vain")
        for entry_key in case.truth:
            self._count_kinds(case.kinds[entry_key], "true")

    def _count_kinds(self, kinds: tuple[str, ...], outcome: str) -> None:
        for kind in kinds or ("no mistake",):
            self.by_kind.setdefault(kind, Counter())[outcome] += 1


def pairs_in(lines: Iterable[Line]) -> tuple[dict[str, str], dict[str, str]]:
    """Splits the result of the engine into automatic pairs and questions, one per row."""
    automatic: dict[str, str] = {}
    questions: dict[str, str] = {}
    for line in lines:
        if line.booking and line.document:
            target = questions if line.group is Group.QUESTION else automatic
            for row in line.booking.rows:
                target[row.key] = line.document.key
    return automatic, questions
