"""Compare raster gaps against Latin pairs with similar facing edges."""

from functools import lru_cache
from itertools import product
from statistics import median
from string import ascii_lowercase, ascii_uppercase


def edge_distance(first, second):
    shared = first.keys() & second.keys()
    height = max(len(first), len(second))
    if not shared or len(shared) < .75 * height:
        return float("inf")
    offsets = [first[row] - second[row] for row in shared]
    center = median(offsets)
    return sum(abs(offset - center) for offset in offsets) / len(shared) + .05 * (height - len(shared))


def latin_references(font, raster_rows, gap_in_pair, targets, size):
    @lru_cache(maxsize=None)
    def edge(char, side):
        glyph = font.get_nominal_glyph(ord(char))
        return {row: extent[side] for row, extent in raster_rows(glyph).items()} if glyph else {}

    @lru_cache(maxsize=None)
    def matches(char, side):
        source = edge(char, side)
        alphabet = ascii_uppercase if char.isupper() else ascii_lowercase
        scores = sorted((edge_distance(source, edge(candidate, side)), candidate) for candidate in alphabet)
        best = scores[0][0]
        return [(score, candidate) for score, candidate in scores[:3]
                if score <= min(.036 * size, best + .008 * size)]

    @lru_cache(maxsize=None)
    def gap(pair):
        return gap_in_pair(pair)

    for pair, samples in targets.items():
        donors = sorted((left_cost + right_cost, left + right)
                        for (left_cost, left), (right_cost, right) in product(matches(pair[0], 1), matches(pair[1], 0)))
        examples = []
        for cost, donor in donors:
            metric = gap(donor)
            if metric is not None:
                examples.append({"pair": donor, "gap_px": metric, "edge_difference_px": round(cost / 2, 2)})
            if len(examples) == 3:
                break
        if not examples:
            continue
        own = median(metric for metric, _ in samples)
        baseline = median(item["gap_px"] for item in examples)
        word = min(samples, key=lambda sample: abs(sample[0] - own))[1]
        yield pair, {"size_px": size, "word": word, "gap_px": own, "latin_gap_px": baseline,
                     "difference_px": own - baseline, "examples": examples}
