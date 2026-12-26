"""Counts how many pairs are right, wrong, asked and missed."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from gstr2b_match.matching.engine import Group, Line

from .generator import Case


@dataclass(slots=True)
class Score:
    true_pairs: int = 0
    found: int = 0  # automatically
    asked: int = 0  # the right pair was offered as a question
    wrong: int = 0  # automatic, but not a true pair
    questions: int = 0
    by_kind: dict[str, Counter[str]] = field(default_factory=dict)

    @property
    def missed(self) -> int:
        return self.true_pairs - self.found - self.asked

    @property
    def automatic(self) -> int:
        return self.found + self.wrong

    def add(self, case: Case, automatic: Mapping[str, str], questions: Mapping[str, str]) -> None:
        self.questions += len(questions)
        for entry in case.entries:
            right = case.truth.get(entry.key)
            outcome = ""
            if entry.key in automatic:
                outcome = "found" if automatic[entry.key] == right else "wrong"
            elif right:
                outcome = "asked" if questions.get(entry.key) == right else "missed"
            self.true_pairs += right is not None
            self.found += outcome == "found"
            self.asked += outcome == "asked"
            self.wrong += outcome == "wrong"
            for kind in case.kinds[entry.key] or ("no mistake",):
                counts = self.by_kind.setdefault(kind, Counter())
                counts["true"] += right is not None
                if outcome:
                    counts[outcome] += 1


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
