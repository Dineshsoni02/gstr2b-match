from random import Random

from gstr2b_match.matching.assignment import best_assignment


def try_everything(points: dict[int, dict[int, int]], forbidden: tuple[int, int] | None) -> int:
    rows = list(points)

    def best(position: int, used: frozenset[int]) -> int:
        if position == len(rows):
            return 0
        row = rows[position]
        totals = [best(position + 1, used)]
        for column, value in points[row].items():
            if column not in used and (row, column) != forbidden:
                totals.append(value + best(position + 1, used | {column}))
        return max(totals)

    return best(0, frozenset())


def test_total_and_losses_agree_with_trying_everything() -> None:
    for seed in range(2000):
        random = Random(seed)
        columns, highest = random.randint(1, 6), random.choice((3, 10, 30))
        points = {
            row: {
                column: random.randint(1, highest)
                for column in range(columns)
                if random.random() < 0.6
            }
            for row in range(random.randint(1, 6))
        }
        chosen = best_assignment(points, loss_limit=1000)
        total = sum(points[row][choice.column] for row, choice in chosen.items())
        assert len({choice.column for choice in chosen.values()}) == len(chosen)
        assert total == try_everything(points, None), seed
        for row, choice in chosen.items():
            without = try_everything(points, (row, choice.column))
            assert choice.loss == total - without, seed


def test_second_choice_can_be_better_for_the_whole() -> None:
    # Row 1 fits best to column 1, but then row 2 would stay alone.
    chosen = best_assignment({1: {1: 10, 2: 9}, 2: {1: 9}}, loss_limit=100)
    assert {row: choice.column for row, choice in chosen.items()} == {1: 2, 2: 1}


def test_loss_is_cut_at_the_limit() -> None:
    assert best_assignment({1: {1: 10}}, loss_limit=5)[1].loss == 5
    assert best_assignment({1: {}}, loss_limit=5) == {}
