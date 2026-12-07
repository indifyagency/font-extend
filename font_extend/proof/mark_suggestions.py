"""Try bounded shifts of combining marks and retain measured improvements."""

import unicodedata
from dataclasses import dataclass
from itertools import product

import uharfbuzz as hb

from font_extend.proof.mark_contacts import contact_key, word_contacts, word_mark_targets
from font_extend.opentype.mark_positions import shape_mark, shift_mark_positions
from font_extend.proof.spacing_proof import raster_inputs
from font_extend.opentype.variable_glyphs import optical_location


@dataclass
class MarkEvidence:
    tested: set
    skipped: set
    overlaps: dict
    measured_marks: int

    def summary(self):
        return {"measured_marks": self.measured_marks, "unmeasured_marks": len(self.skipped),
                "overlaps": len(self.overlaps)}


def centred_over_base(font, target):
    base, mark = target
    if unicodedata.combining(chr(mark)) not in (220, 230):
        return True
    shaped = shape_mark(font, base, mark)
    if shaped is None:
        return True
    letter, sign = (font.get_glyph_extents(gid) for gid in (shaped.base_id, shaped.mark_id))
    if letter is None or sign is None or not letter.width:
        return True
    centre = shaped.position[0] + sign.x_bearing + sign.width / 2
    return letter.x_bearing <= centre <= letter.x_bearing + letter.width


def measure_marks(path, words, samples, palette, shifted_target=None):
    face = hb.Face(path.read_bytes())
    palettes, svg_sources = raster_inputs([(0, path)], {0: face}, palette, "auto")
    font = hb.Font(face)
    evidence = MarkEvidence(set(), set(), {}, 0)
    for size, coords in samples:
        sample = size, tuple(coords.items())
        font.set_variations(coords)
        if shifted_target and not centred_over_base(font, shifted_target):
            return None
        scan, tested, _ = word_contacts(path, font, words, size, coords, palettes.get(0), svg_sources.get(0),
                                         include_images=False)
        evidence.measured_marks += scan["measured_marks"]
        evidence.tested.update((sample, *key) for key in tested)
        evidence.skipped.update((sample, case["word"], case["letter_index"], case["target"], case["reason"])
                                for case in scan["unmeasured"])
        for case in scan["contacts"]:
            if case["max_overlap_px"]:
                evidence.overlaps[(sample, *contact_key(case))] = (case["overlap_fraction"], case["max_overlap_px"])
    return evidence


def preserves_contacts(before, after):
    if after is None or after.tested != before.tested or after.skipped != before.skipped:
        return False
    return all(key in before.overlaps and fraction <= before.overlaps[key][0] and peak <= before.overlaps[key][1]
               for key, (fraction, peak) in after.overlaps.items())


def evidence_score(evidence, dx, dy, preferred):
    reference_distance = (dx - preferred[0]) ** 2 + (dy - preferred[1]) ** 2 if preferred else 0
    return (len(evidence.overlaps), sum(value[0] for value in evidence.overlaps.values()),
            sum(value[1] for value in evidence.overlaps.values()), reference_distance,
            dx * dx + dy * dy, abs(dy), dx, dy)


def axis_offsets(radius):
    return sorted({-radius, -(radius // 2), 0, radius // 2, radius})


def trial_samples(baseline, targets, sizes, location, optics, defaults):
    unique = {}
    masters = [where for base, mark in targets for where, _ in baseline[base][mark][1:]]
    for size in sizes:
        for coords in (optical_location(location, optics, size), defaults, *masters):
            unique[size, tuple(sorted(coords.items()))] = (size, coords)
    return list(unique.values())


def suggest_mark_shifts(baseline, before, build_candidate, targets, lines, holdout_lines, sizes, location, optics,
                        palette, radius, references, defaults):
    words = word_mark_targets(lines, targets)
    holdout = {word: occurrences for word, occurrences in word_mark_targets(holdout_lines, targets).items()
               if word not in words}
    if holdout_lines and not holdout:
        raise ValueError("--holdout-text needs a distinct word containing a selected mark.")
    samples = trial_samples(baseline, targets, sizes, location, optics, defaults)
    original = measure_marks(before, words, samples, palette)
    original_holdout = measure_marks(before, holdout, samples, palette) if holdout else None
    if original_holdout is not None and not original_holdout.measured_marks:
        raise ValueError("--holdout-text needs at least one mark that shapes separately in a word.")
    current, evidence, validation = baseline, original, original_holdout
    rx, ry = radius
    evaluated = 0
    rejected_on_holdout = 0
    shifts = {}
    for target in targets:
        label = "".join(map(chr, target))
        if not any(key[3] == label for key in evidence.overlaps):
            continue
        if validation is not None and not any(key[3] == label for key in validation.tested):
            continue
        base, mark = target
        x, y = current[base][mark][0][1]
        reference = references.get(target)
        preferred = (reference[0] - x, reference[1] - y) if reference is not None else None
        best_score = evidence_score(evidence, 0, 0, preferred)
        original_score = best_score[:3]
        chosen = None
        attempted = {(0, 0)}

        def try_offset(dx, dy):
            nonlocal chosen, best_score, evaluated, rejected_on_holdout
            if (dx, dy) in attempted or abs(dx) > rx or abs(dy) > ry:
                return
            attempted.add((dx, dy))
            try:
                candidate = shift_mark_positions(current, [target], dx, dy)
            except ValueError:
                return
            path = build_candidate(candidate)
            evaluated += 1
            measured = measure_marks(path, words, samples, palette, shifted_target=target)
            if not preserves_contacts(evidence, measured):
                return
            score = evidence_score(measured, dx, dy, preferred)
            if score[:3] >= original_score or score >= best_score:
                return
            checked = None
            if validation is not None:
                checked = measure_marks(path, holdout, samples, palette)
                if not preserves_contacts(validation, checked):
                    rejected_on_holdout += 1
                    return
            best_score = score
            chosen = (dx, dy, candidate, measured, checked)

        if preferred is not None:
            try_offset(*preferred)
        if chosen is None or chosen[3].overlaps:
            for dx, dy in product(axis_offsets(rx), axis_offsets(ry)):
                try_offset(dx, dy)
            if chosen is not None:
                dx, dy = chosen[:2]
                sx, sy = max(1, rx // 4), max(1, ry // 4)
                for step_x, step_y in product((-sx, 0, sx), (-sy, 0, sy)):
                    try_offset(dx + step_x, dy + step_y)
        if chosen is not None:
            dx, dy, current, evidence, validation = chosen
            shifts[label] = [dx, dy]

    status = "improved" if shifts else "unmeasured" if not original.measured_marks else (
        "no_safe_shift" if original.overlaps else "unchanged"
    )
    info = {"status": status, "evaluated_variants": evaluated, "radius": list(radius), "shifts": shifts,
            "samples": [{"size_px": size, "location": coords} for size, coords in samples],
            "training": {"words": list(words), "before": original.summary(), "after": evidence.summary()}}
    if references:
        info["donor_positions"] = {"".join(map(chr, target)): list(point) for target, point in references.items()}
    if original_holdout is not None:
        info["holdout"] = {"words": list(holdout), "before": original_holdout.summary(), "after": validation.summary()}
        info["holdout"]["rejected_variants"] = rejected_on_holdout
    return (current if shifts else None), info
