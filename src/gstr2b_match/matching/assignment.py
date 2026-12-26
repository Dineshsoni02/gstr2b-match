"""Pairs rows with columns so that the sum of all points is as high as possible.

This is the assignment problem. Taking the best partner for each row is not enough: two rows can
want the same column, and the better total may need a second choice. The method is the one of
Jonker and Volgenant (shortest augmenting paths with prices), written for sparse input, because
most pairs are never plausible in the first place.
"""

import heapq
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

type Points = Mapping[int, Mapping[int, int]]  # row -> column -> points, all above zero


@dataclass(frozen=True, slots=True)
class Choice:
    column: int
    loss: int  # what the total would lose if this pair was forbidden, at most the asked limit


def best_assignment(points: Points, loss_limit: int) -> dict[int, Choice]:
    """Uses each row and each column at most once. Rows that are better alone are left out."""
    solver = _Solver(points)
    for row in points:
        solver.add(row)
    return {
        row: Choice(column, solver.loss_without(row, column, loss_limit))
        for row, column in solver.column_of.items()
    }


@dataclass(frozen=True, slots=True)
class _Chain:
    """A row gets a column, the row that had it moves to another one, and so on."""

    cost: int
    last_row: int
    last_column: int | None  # None: the last row stays alone
    row_before: dict[int, int]  # column -> row that takes it
    reached_at: dict[int, int]  # row -> cost of the chain up to this row


class _Solver:
    """Works with costs: a pair with 26 points costs -26, staying alone costs 0.

    Rows and columns have prices. For every possible pair, cost - row price - column price is
    never below zero, and it is zero for chosen pairs. This makes Dijkstra's algorithm usable
    although the costs are negative.
    """

    def __init__(self, points: Points) -> None:
        self.points = points
        self.row_price: dict[int, int] = {}
        self.column_price: dict[int, int] = {}
        self.column_of: dict[int, int] = {}
        self.row_of: dict[int, int] = {}

    def add(self, row: int) -> None:
        """Fits in one more row at the lowest cost, moving earlier rows if that helps."""
        self.row_price[row] = -max(self.points[row].values(), default=0)
        chain = self._cheapest_chain(row, limit=-self.row_price[row])
        for other, reached in chain.reached_at.items():
            saved = chain.cost - reached
            self.row_price[other] += saved
            if other in self.column_of:
                self.column_price[self.column_of[other]] -= saved
        last, column = chain.last_row, chain.last_column
        while True:
            freed = self.column_of.pop(last, None)
            if column is not None:
                self.column_of[last] = column
                self.row_of[column] = last
                self.column_price.setdefault(column, 0)
            if freed is None:
                return
            last, column = chain.row_before[freed], freed

    def loss_without(self, row: int, column: int, limit: int) -> int:
        """Forbids a pair and finds the cheapest chain that gives its row another partner.

        The chain may also end at the column that became free. Nothing else has to be repaired:
        a column's price is what the next best row would give for it, so that row is indifferent.
        """
        return self._cheapest_chain(row, min(limit, -self.row_price[row]), forbidden=column).cost

    def _cheapest_chain(self, start: int, limit: int, forbidden: int | None = None) -> _Chain:
        """Dijkstra's algorithm from one row to any row that stays alone or any free column."""
        distance: dict[int, int] = {}
        row_before: dict[int, int] = {}
        reached_at: dict[int, int] = {}
        queue: list[tuple[int, int]] = []
        best, last_row = limit, start
        row, reached = start, 0
        while True:
            reached_at[row] = reached
            if reached - self.row_price[row] < best:
                best, last_row = reached - self.row_price[row], row
            for column, cost in self._costs(row):
                if row == start and column == forbidden:
                    continue
                if reached + cost < distance.get(column, best):
                    distance[column] = reached + cost
                    row_before[column] = row
                    heapq.heappush(queue, (reached + cost, column))
            while queue and queue[0][0] > distance[queue[0][1]]:
                heapq.heappop(queue)  # a cheaper way to this column was found later
            if not queue or queue[0][0] >= best:
                return _Chain(best, last_row, None, row_before, reached_at)
            reached, column = heapq.heappop(queue)
            if column == forbidden or column not in self.row_of:
                return _Chain(reached, row_before[column], column, row_before, reached_at)
            row = self.row_of[column]

    def _costs(self, row: int) -> Iterator[tuple[int, int]]:
        for column, points in self.points[row].items():
            yield column, -points - self.row_price[row] - self.column_price.get(column, 0)
