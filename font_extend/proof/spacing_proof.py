"""Measure word spacing without suggesting or applying kerning values."""

import base64
import html
import json
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from io import BytesIO
from itertools import groupby, product
from statistics import median

import uharfbuzz as hb
from fontTools.unicodedata import script, script_extension
from PIL import Image

try:
    import freetype
except RuntimeError as error:
    if str(error) != "Freetype library not found":
        raise
    raise ValueError("Install FreeType through your system package manager to run proof.") from error

from font_extend.glyphs.glyph_raster import glyph_rows, horizontal_phase_intervals, open_face, painted_rows, place_cluster
from font_extend.proof.latin_spacing import latin_references
from font_extend.proof.svg_raster import svg_engine, svg_masks
from font_extend.opentype.variable_glyphs import css_axes, optical_location


@dataclass
class Measurements:
    pairs: dict
    missing: list
    contact_views: dict
    contact_states: dict
    measured_adjacencies: int
    within_clusters: int
    mixed_direction: int
    units: int
    boundaries: dict
    glyph_masks: dict
    used_svg: bool
    pair_contexts: dict
    phase_sides: dict


@dataclass(slots=True)
class RasterState:
    state: str
    contact: dict | None
    view: tuple | None
    minimum_gap: int | None
    phase_overlap_fraction: float
    phase_overlap_px: int


@dataclass
class Boundary:
    pair: str
    index: int
    end: int
    left: tuple
    right: tuple
    shape: dict | None


@dataclass(slots=True)
class PairSpecimen:
    alphabet: str
    contexts: tuple[str, ...]
    targets: dict[str, dict[int, str]]

    @property
    def reference_context(self):
        return "{pair}" if "{pair}" in self.contexts else self.contexts[0]


@dataclass(slots=True)
class ContextSample:
    word: str
    boundary: Boundary
    overlap_px: int


@dataclass(slots=True)
class PhaseSide:
    tested: set[str] = field(default_factory=set)
    affected: set[str] = field(default_factory=set)
    pairs: set[str] = field(default_factory=set)
    worst: tuple[float, int] = (0.0, 0)
    max_overlap_px: int = 0
    example: dict | None = None


def input_lines(args):
    lines = [*args.text]
    if args.text_file:
        lines.extend(args.text_file.read_text(encoding="utf-8").splitlines())
    lines = [unicodedata.normalize("NFC", line) for text in lines for line in text.splitlines()]
    if not any(line.strip() for line in lines):
        raise ValueError("Provide --text or --text-file with a nonempty specimen.")
    return lines


def proof_words(args):
    if args.all_pairs is None:
        if args.pair_context:
            raise ValueError("--pair-context requires --all-pairs.")
        return Counter(specimen_words(input_lines(args))), None
    if args.text or args.text_file:
        raise ValueError("Use --all-pairs separately from --text and --text-file.")
    alphabet = "".join(dict.fromkeys(unicodedata.normalize("NFC", args.all_pairs)))
    if not alphabet.isalpha() or len(alphabet) > 128:
        raise ValueError("--all-pairs needs 1 to 128 distinct letters without spaces.")
    pairs = [a + b for a, b in product(alphabet, repeat=2)]
    contexts = tuple(dict.fromkeys(unicodedata.normalize("NFC", item) for item in args.pair_context))
    targets = {}
    for template in contexts:
        left, placeholder, right = template.partition("{pair}")
        if not placeholder or any(part and not part.isalpha() for part in (left, right)):
            raise ValueError("Each --pair-context needs one {pair} placeholder with only letters around it.")
        for pair in pairs:
            targets.setdefault(left + pair + right, {})[len(left)] = template
    return Counter(targets.keys() if targets else pairs), PairSpecimen(alphabet, contexts, targets)


JOIN_CONTROLS = {"\u200c", "\u200d"}
SHARED_SCRIPTS = {"Zinh", "Zyyy"}


def specimen_words(lines):
    for line in lines:
        word = []
        for char in line:
            if char.isalpha() or (word and (unicodedata.category(char).startswith("M") or char in JOIN_CONTROLS)):
                word.append(char)
            elif word:
                yield "".join(word)
                word.clear()
        if word:
            yield "".join(word)


def script_runs(word, tags):
    next_script = [None] * len(tags)
    following = None
    for index in reversed(range(len(tags))):
        next_script[index] = following
        if tags[index] not in SHARED_SCRIPTS and not unicodedata.category(word[index]).startswith("M"):
            following = tags[index]
    previous = None
    resolved = []
    for index, tag in enumerate(tags):
        char = word[index]
        if unicodedata.category(char).startswith("M"):
            tag = previous or next_script[index] or tag
        elif tag in SHARED_SCRIPTS:
            extensions = script_extension(char)
            for candidate in (previous, next_script[index]):
                if candidate and (tag in extensions or candidate in extensions):
                    tag = candidate
                    break
        previous = tag
        resolved.append(tag)
    start = 0
    for tag, items in groupby(resolved):
        end = start + sum(1 for _ in items)
        yield start, end, tag
        start = end


def shape_word_clusters(font, word):
    directions = {unicodedata.bidirectional(char) for char in word}
    if "L" in directions and directions.intersection({"R", "AL"}):
        return {}, None, True
    codepoints = list(map(ord, word))
    tags = [script(number) for number in codepoints]
    scripts = set(tags) - SHARED_SCRIPTS
    mixed_script = len(scripts) > 1
    runs = list(script_runs(word, tags)) if mixed_script else [(0, len(word), None)]
    direction = "rtl" if directions.intersection({"R", "AL"}) else "ltr"
    if direction == "rtl":
        runs.reverse()
    clusters = defaultdict(list)
    x = y = 0
    for start, end, tag in runs:
        buffer = hb.Buffer()
        buffer.add_codepoints(codepoints, item_offset=start, item_length=end-start)
        if mixed_script:
            buffer.script = tag
            buffer.direction = direction
        buffer.guess_segment_properties()
        if not mixed_script:
            direction = buffer.direction
        if direction not in ("ltr", "rtl"):
            return {}, None, False
        hb.shape(font, buffer)
        for glyph, position in zip(buffer.glyph_infos, buffer.glyph_positions):
            clusters[glyph.cluster].append((glyph.codepoint, x + position.x_offset, y + position.y_offset))
            x += position.x_advance
            y += position.y_advance
    return clusters, direction, mixed_script


def word_boundaries(font, word, indices=None):
    clusters, direction, mixed_script = shape_word_clusters(font, word)
    if direction is None:
        return [], 0, mixed_script
    starts = sorted(clusters)
    spans = dict(zip(starts, starts[1:] + [len(word)]))
    mapping = {index: start for start, end in spans.items() for index in range(start, end)}
    forms = {start: tuple(placements) for start, placements in clusters.items()}
    simple = {
        start for start, placements in forms.items()
        if spans[start] == start+1 and len(placements) == 1
        and placements[0][0] == font.get_nominal_glyph(ord(word[start]))
    }
    boundaries = []
    within = 0
    letters = [index for index, char in enumerate(word) if char.isalpha()]
    ends = dict(zip(letters, letters[1:] + [len(word)]))
    for first, last in zip(letters, letters[1:]):
        if indices is not None and first not in indices:
            continue
        left, right = mapping.get(first), mapping.get(last)
        if left is None or right is None:
            continue
        if left == right:
            within += 1
            continue
        if direction == "rtl":
            left, right = right, left
        if not all(gid for placements in (forms[left], forms[right]) for gid, _, _ in placements):
            continue
        shape = None
        if left not in simple or right not in simple or direction == "rtl" or mixed_script:
            shape = {
                "direction": direction,
                "left_cluster": word[left:spans[left]], "right_cluster": word[right:spans[right]],
                "left_glyph_ids": [gid for gid, _, _ in forms[left]],
                "right_glyph_ids": [gid for gid, _, _ in forms[right]],
            }
        boundaries.append(Boundary(word[first] + word[last], first, ends[last], forms[left], forms[right], shape))
    return boundaries, within, False


def gap_metrics(left, right):
    gaps = sorted(right[row][0] - left[row][1] - 1 for row in left.keys() & right.keys())
    if not gaps:
        return None
    return {"minimum_px": gaps[0], "lower_quartile_px": gaps[len(gaps)//4], "shared_rows": len(gaps)}


def measure_latin_gap(font, place, pair):
    boundaries, _, _ = word_boundaries(font, pair)
    if len(boundaries) != 1 or boundaries[0].shape:
        return None
    boundary = boundaries[0]
    if boundary.left[0][2] or boundary.right[0][2]:
        return None
    metrics = gap_metrics(place(boundary.left), place(boundary.right))
    return metrics["lower_quartile_px"] if metrics else None


def contact_pixels(left, right):
    touches = {}
    overlap_count = edge_count = 0
    for row, (first, last, bits) in left.items():
        origin = first - 1
        neighbors = []
        for offset in (-1, 0, 1):
            neighbor = right.get(row+offset)
            if neighbor is None or neighbor[1] < origin or neighbor[0] > last+1:
                neighbors.append(0)
                continue
            start, _, mask = neighbor
            shift = start - origin
            neighbors.append(mask << shift if shift >= 0 else mask >> -shift)
        above, same, below = neighbors
        current = bits << 1
        overlap = current & same
        edge = current & (above | below | (same << 1) | (same >> 1)) & ~overlap
        contact = overlap | edge
        if contact:
            touches[row] = (origin, contact)
            overlap_count += overlap.bit_count()
            edge_count += edge.bit_count()
    if not touches:
        return None, {}
    return {
        "overlap_px": overlap_count, "edge_px": edge_count, "contact_rows": len(touches),
        "bounds_px": [
            min(origin + (bits & -bits).bit_length() - 1 for origin, bits in touches.values()),
            min(touches),
            max(origin + bits.bit_length() - 1 for origin, bits in touches.values()),
            max(touches),
        ],
    }, touches


def contact_strength(contact):
    return contact["overlap_px"], contact["edge_px"]


def relative_placements(left, right):
    origin = left[0][1]
    return tuple(tuple((gid, x-origin, y) for gid, x, y in cluster) for cluster in (left, right))


def phase_masks(left, right, rows, size, units):
    for phase, width in horizontal_phase_intervals(left + right, size, units):
        dx = phase * units / size
        masks = tuple(
            place_cluster(tuple((gid, x + dx, y) for gid, x, y in cluster), rows, size, units)
            for cluster in (left, right)
        )
        yield width, masks


def measure_pixel_phase(left, right, rows, size, units):
    covered = peak = 0
    for width, masks in phase_masks(left, right, rows, size, units):
        contact, _ = contact_pixels(*masks)
        overlap = contact["overlap_px"] if contact else 0
        if overlap:
            covered += width
            peak = max(peak, overlap)
    return float(covered), peak


def mean_phase_gap(left, right, rows, size, units):
    total = 0
    for width, masks in phase_masks(left, right, rows, size, units):
        gap = gap_metrics(*masks)
        if gap is None:
            return None
        total += gap["lower_quartile_px"] * width
    return float(total)


def record_pixel_phase(entry, size, word, index, fraction, peak):
    cases = entry.setdefault("pixel_phase", {})
    previous = cases.get(size)
    if previous is None or fraction > previous["worst_overlap_fraction"]:
        cases[size] = {
            "worst_overlap_fraction": fraction, "max_overlap_px": peak,
            "word": word, "pair_index": index,
        }
    if previous:
        cases[size]["max_overlap_px"] = max(peak, previous["max_overlap_px"])


def record_phase_sides(sides, boundary, word, fraction, peak):
    letters = boundary.pair
    if boundary.shape and boundary.shape["direction"] == "rtl":
        letters = letters[::-1]
    for index, (side, placements) in enumerate((("right", boundary.left), ("left", boundary.right))):
        letter, neighbor = letters[index], letters[1-index]
        glyph_ids = tuple(gid for gid, _, _ in placements)
        group = sides[letter, side, glyph_ids]
        group.tested.add(neighbor)
        if peak:
            group.affected.add(neighbor)
            group.pairs.add(boundary.pair)
            group.max_overlap_px = max(group.max_overlap_px, peak)
            if (fraction, peak) > group.worst:
                group.worst = fraction, peak
                group.example = {"word": word, "pair": boundary.pair, "pair_index": boundary.index}


def summarize_phase_sides(sides):
    rows = []
    for (letter, side, glyph_ids), group in sides.items():
        if len(group.affected) < 2:
            continue
        rows.append({
            "letter": letter, "side": side, "glyph_ids": glyph_ids,
            "tested_neighbors": len(group.tested), "affected_neighbors": len(group.affected),
            "neighbors": sorted(group.affected), "pairs": sorted(group.pairs),
            "worst_overlap_fraction": group.worst[0], "max_overlap_px": group.max_overlap_px,
            "example": group.example,
        })
    return sorted(rows, key=lambda row: (
        -row["affected_neighbors"], -row["affected_neighbors"] / row["tested_neighbors"],
        -row["worst_overlap_fraction"], row["letter"], row["side"], row["glyph_ids"],
    ))


def measure(path, font_face, words, sizes, location, palette, svg_rows, prefer_svg, compare_contacts,
            specimen=None, pixel_phase=False, latin_reference_size=None):
    font = hb.Font(font_face)
    if not font.face.glyph_count:
        raise ValueError(f"{path}: no glyphs found. Use repack first for WOFF or WOFF2 input.")
    font.scale = (font.face.upem, font.face.upem)
    if location:
        font.set_variations(location)
    units = font.face.upem
    missing = {char for word in words for char in word
               if char not in JOIN_CONTROLS and not font.get_nominal_glyph(ord(char))}
    by_pair = defaultdict(lambda: {"count": 0, "examples": [], "sizes": {}, "raster_contacts": {}})
    occurrences = []
    contact_views = {}
    contact_states = {}
    glyph_masks = {}
    measured = set()
    within_clusters = 0
    mixed_direction = 0
    targets = specimen.targets if specimen else {}
    pair_contexts = {template: empty_pair_scan(sizes) for template in specimen.contexts} if specimen else {}
    if pixel_phase:
        for context in pair_contexts.values():
            context["pixel_phase"] = empty_phase_counts(sizes)
    phase_sides = {}
    compare_contexts = len(pair_contexts) > 1
    for word, count in words.items():
        if missing.intersection(word):
            continue
        indices = targets.get(word)
        boundaries, within, has_mixed_direction = word_boundaries(font, word, indices)
        within_clusters += within * count
        if has_mixed_direction:
            expected = len(indices) if indices is not None else sum(char.isalpha() for char in word) - 1
            mixed_direction += expected * count
        for boundary in boundaries:
            entry = by_pair[boundary.pair]
            entry["count"] += count
            if word not in entry["examples"] and len(entry["examples"]) < 3:
                entry["examples"].append(word)
            occurrences.append((word, boundary))

    face = open_face(path)
    if location:
        face.set_var_design_coords(tuple(location.values()))

    @lru_cache(maxsize=8192)
    def has_paint(glyph_id):
        return font_face.glyph_has_color_paint(glyph_id) or font_face.get_glyph_color_layers(glyph_id)

    colr = font_face.has_color_layers or font_face.has_color_paint
    painter = hb.RasterPaint() if colr and palette is not None else None
    used_svg = False
    if painter is not None:
        painter.palette = palette
    for size in sizes:
        reference_samples = defaultdict(list) if size == latin_reference_size else None
        context_samples = defaultdict(dict) if compare_contexts else None
        side_groups = defaultdict(PhaseSide) if pixel_phase else None
        face.set_pixel_sizes(0, size)
        if painter is not None:
            scale = size / units
            painter.transform = (scale, 0, 0, scale, 0, 0)

        @lru_cache(maxsize=8192)
        def rows(glyph_id):
            nonlocal used_svg
            painted = painter is not None and has_paint(glyph_id)
            mask = svg_rows(glyph_id, size) if svg_rows and (prefer_svg or not painted) else None
            if mask is not None:
                used_svg = True
            elif painted:
                mask = painted_rows(painter, font, glyph_id)
            else:
                mask = glyph_rows(face, glyph_id)
            if compare_contacts:
                glyph_masks[size, glyph_id] = mask
            return mask

        @lru_cache(maxsize=8192)
        def at(placements):
            return place_cluster(placements, rows, size, units)

        @lru_cache(maxsize=8192)
        def phase_results(left, right):
            return measure_pixel_phase(left, right, rows, size, units)

        for word, boundary in occurrences:
            pair, index = boundary.pair, boundary.index
            left_rows, right_rows = at(boundary.left), at(boundary.right)
            entry = by_pair[pair]
            metrics = gap_metrics(left_rows, right_rows)
            if metrics:
                entry["sizes"].setdefault(size, []).append((metrics, word))
                if (reference_samples is not None and boundary.shape is None
                        and all(script(ord(char)) == "Cyrl" for char in pair)
                        and boundary.left[0][2] == boundary.right[0][2] == 0):
                    reference_samples[pair].append((metrics["lower_quartile_px"], word))
            contact, touches = contact_pixels(left_rows, right_rows)
            template = targets[word][index] if targets else None
            context = pair_contexts.get(template)
            if context_samples is not None and left_rows and right_rows:
                context_samples[pair][template] = ContextSample(word, boundary, contact["overlap_px"] if contact else 0)
            fraction, peak = 0.0, 0
            if pixel_phase and left_rows and right_rows:
                # Each glyph's raster origin advances by at most one pixel over the sweep.
                if metrics and metrics["minimum_px"] <= 0:
                    left, right = relative_placements(boundary.left, boundary.right)
                    fraction, peak = phase_results(left, right)
                record_pixel_phase(entry, size, word, index, fraction, peak)
                record_phase_sides(side_groups, boundary, word, fraction, peak)
                if context is not None:
                    count_pixel_phase(context["pixel_phase"][size], pair, peak)
            if metrics or contact:
                if context is not None:
                    count_pair_scan(context["sizes"][size], pair, contact)
                if (word, index) not in measured:
                    measured.add((word, index))
                    if context is not None:
                        context["measured_pairs"] += 1
                    if boundary.shape:
                        shaped = entry.setdefault("shaped_examples", [])
                        if len(shaped) < 3:
                            shaped.append({"word": word, "pair_index": index, **boundary.shape})
            view = (left_rows, right_rows, touches)
            if contact:
                contact.update(word=word, pair_index=index)
                if boundary.end != index + 2:
                    contact["pair_end"] = boundary.end
            if compare_contacts:
                if not left_rows or not right_rows:
                    state = "no_ink"
                elif contact is None:
                    state = "separate"
                else:
                    state = "overlap" if contact["overlap_px"] else "edge_only"
                contact_states[pair, size, word, index] = RasterState(
                    state, contact, view if contact else None, metrics["minimum_px"] if metrics else None, fraction, peak
                )
            if contact:
                previous = entry["raster_contacts"].get(size)
                contexts = previous["contexts"] + 1 if previous else 1
                if previous is None or contact_strength(contact) > contact_strength(previous):
                    entry["raster_contacts"][size] = {**contact, "contexts": contexts}
                    if not compare_contacts:
                        contact_views[pair, size] = view
                else:
                    previous["contexts"] = contexts
        if context_samples is not None:
            compare_context_overlaps(context_samples, by_pair, pair_contexts, specimen.reference_context, size, units)
        if side_groups is not None:
            phase_sides[size] = summarize_phase_sides(side_groups)
        if reference_samples:
            comparisons = latin_references(font, rows, lambda pair: measure_latin_gap(font, at, pair),
                                           reference_samples, size)
            for pair, evidence in comparisons:
                by_pair[pair]["latin_reference"] = evidence
    for entry in by_pair.values():
        for size, history in entry["sizes"].items():
            closest, sample = min(history, key=lambda item: item[0]["minimum_px"])
            entry["sizes"][size] = {
                "minimum_px": closest["minimum_px"],
                "lower_quartile_px": median(metrics["lower_quartile_px"] for metrics, _ in history),
                "shared_rows_at_minimum": closest["shared_rows"],
                "word_at_minimum": sample,
            }
    useful = {pair: entry for pair, entry in by_pair.items()
              if entry["sizes"] or entry["raster_contacts"] or entry.get("pixel_phase")}
    boundaries = {(word, boundary.index): boundary for word, boundary in occurrences} if compare_contacts else {}
    return Measurements(useful, sorted(missing), contact_views, contact_states,
                        sum(words[word] for word, _ in measured), within_clusters, mixed_direction,
                        units, boundaries, glyph_masks, used_svg, pair_contexts, phase_sides)


def context_shift(reference, sample, size, units):
    sides = ((reference.left, sample.left), (reference.right, sample.right))
    for old, new in sides:
        if tuple(gid for gid, _, _ in old) != tuple(gid for gid, _, _ in new):
            return "glyphs_changed", None
    shifts = {(x-ox, y-oy) for old, new in sides
              for (_, ox, oy), (_, x, y) in zip(old, new)}
    if len(shifts) != 1:
        return "relative_positions", None
    dx, dy = shifts.pop()
    if not (dx or dy):
        return "undetermined", None
    return "common_shift", [dx * size / units, -dy * size / units]


def compare_context_overlaps(samples, pairs, summaries, preferred, size, units):
    for pair, contexts in samples.items():
        if len(contexts) < 2:
            continue
        # A missing glyph or a merged cluster may make the preferred template unavailable.
        reference = preferred if preferred in contexts else next(template for template in summaries if template in contexts)
        old = contexts[reference]
        for template, current in contexts.items():
            if template == reference:
                continue
            stats = summaries[template]["sizes"][size]
            stats["compared_pairs"] = stats.get("compared_pairs", 0) + 1
            if bool(old.overlap_px) == bool(current.overlap_px):
                continue
            reason, shift = context_shift(old.boundary, current.boundary, size, units)
            change = {
                "size_px": size, "reference_context": reference, "context": template,
                "reference_word": old.word, "reference_pair_index": old.boundary.index,
                "word": current.word, "pair_index": current.boundary.index,
                "reference_overlap_px": old.overlap_px, "overlap_px": current.overlap_px,
                "reason": reason,
            }
            if shift is not None:
                change["common_shift_px"] = shift
            counts = stats.setdefault("overlap_changes", {})
            counts[reason] = counts.get(reason, 0) + 1
            pairs[pair].setdefault("context_overlap_changes", []).append(change)


def common_shift(before, after, size, word, index):
    old, new = (measurement.boundaries[word, index] for measurement in (before, after))
    if old.end != new.end or len(old.left) != len(new.left) or len(old.right) != len(new.right):
        return None
    placements = list(zip(old.left + old.right, new.left + new.right))
    # Cross-multiply so equal design positions compare exactly across different units per em.
    shifts = {(x * before.units - ox * after.units, y * before.units - oy * after.units)
              for (_, ox, oy), (_, x, y) in placements}
    if len(shifts) != 1 or (0, 0) in shifts:
        return None
    if any(before.glyph_masks[size, a] != after.glyph_masks[size, b]
           for (a, _, _), (b, _, _) in placements):
        return None
    dx, dy = shifts.pop()
    divisor = before.units * after.units
    return [dx * size / divisor, -dy * size / divisor]


def compare_rasters(before, after):
    moved_gaps = set()
    other_gaps = {key[:2] for key in before.contact_states.keys() - after.contact_states.keys()}
    for context, current in after.contact_states.items():
        pair, size, word, index = context
        old = before.contact_states.get(context)
        if old is None:
            other_gaps.add((pair, size))
            continue
        gap_changed = old.minimum_gap != current.minimum_gap
        if not gap_changed and old.state == current.state:
            continue
        shift = common_shift(before, after, size, word, index)
        if gap_changed:
            (moved_gaps if shift else other_gaps).add((pair, size))
        if old.state != current.state:
            change = {"word": word, "size_px": size, "pair_index": index,
                      "before": old.state, "after": current.state}
            if shift:
                change["common_shift_px"] = shift
            after.pairs.setdefault(pair, {"count": 0, "examples": [word], "sizes": {}, "raster_contacts": {}})
            after.pairs[pair].setdefault("raster_changes", []).append(change)
    for pair, size in sorted(moved_gaps - other_gaps):
        old_sizes = before.pairs.get(pair, {}).get("sizes", {})
        current = after.pairs.get(pair, {})
        new_sizes = current.get("sizes", {})
        if size in old_sizes and size in new_sizes and old_sizes[size]["minimum_px"] != new_sizes[size]["minimum_px"]:
            current.setdefault("position_only_gap_sizes", []).append(size)


def compare_word_contacts(before, after, sizes):
    results = {size: {"new_contacts": [], "resolved_overlaps": []} for size in sizes}
    if before is None:
        return results
    compare_rasters(before, after)
    for pair, entry in after.pairs.items():
        for change in entry.get("raster_changes", ()):
            old_state, new_state = change["before"], change["after"]
            if new_state == "overlap" or (old_state == "separate" and new_state == "edge_only"):
                kind = "new_contacts"
            elif old_state == "overlap" and new_state in {"separate", "edge_only"}:
                kind = "resolved_overlaps"
            else:
                continue
            size = change["size_px"]
            key = pair, size, change["word"], change["pair_index"]
            old, new = before.contact_states[key], after.contact_states[key]
            row = {
                "pair": pair, **change,
                "before_overlap_px": old.contact["overlap_px"] if old.contact else 0,
                "after_overlap_px": new.contact["overlap_px"] if new.contact else 0,
                "phase_unchanged": old.phase_overlap_px == new.phase_overlap_px
                and abs(old.phase_overlap_fraction - new.phase_overlap_fraction) < 1e-9,
            }
            results[size][kind].append(row)
    return results


def compare_phase_occurrences(before, after, sizes, selected_pairs=()):
    counts = {size: dict.fromkeys(("compared", "introduced", "resolved", "increased", "decreased", "mixed"), 0)
              for size in sizes}
    cases = []
    selected = set(selected_pairs)
    for (pair, size, word, index), current in after.contact_states.items():
        if selected and pair not in selected:
            continue
        old = before.contact_states.get((pair, size, word, index))
        if old is None or old.state == "no_ink" or current.state == "no_ink":
            continue
        counts[size]["compared"] += 1
        old_px, new_px = old.phase_overlap_px, current.phase_overlap_px
        fraction_change = current.phase_overlap_fraction - old.phase_overlap_fraction
        if old_px == new_px and abs(fraction_change) < 1e-9:
            continue
        if not old_px:
            kind = "introduced"
        elif not new_px:
            kind = "resolved"
        elif (new_px > old_px and fraction_change < -1e-9) or (new_px < old_px and fraction_change > 1e-9):
            kind = "mixed"
        elif new_px > old_px or fraction_change > 1e-9:
            kind = "increased"
        else:
            kind = "decreased"
        counts[size][kind] += 1
        cases.append({
            "pair": pair, "word": word, "pair_index": index, "size_px": size, "kind": kind,
            "before": {"overlap_px": old_px, "overlap_fraction": old.phase_overlap_fraction},
            "after": {"overlap_px": new_px, "overlap_fraction": current.phase_overlap_fraction},
        })
    priority = {"introduced": 0, "increased": 1, "mixed": 2, "resolved": 3, "decreased": 4}
    cases.sort(key=lambda row: (priority[row["kind"]], -row["after"]["overlap_fraction"],
                                -row["after"]["overlap_px"], row["size_px"], row["word"], row["pair_index"]))
    return {"sizes": counts, "cases": cases}


def contact_changes(after, before):
    changes = {key: [] for key in ("introduced", "persistent", "resolved", "unchanged", "uncompared")}
    previous = before["sizes"] if before else {}
    for size, metric in after["sizes"].items():
        old = previous.get(size)
        if old is None:
            if metric["minimum_px"] <= 0:
                changes["uncompared"].append(size)
            continue
        was_touching = old["minimum_px"] <= 0
        is_touching = metric["minimum_px"] <= 0
        if was_touching and not is_touching:
            changes["resolved"].append(size)
        elif is_touching and not was_touching:
            changes["introduced"].append(size)
        elif is_touching:
            key = "unchanged" if metric == old else "persistent"
            changes[key].append(size)
    return changes


def review_gaps(entry):
    moved = set(entry.get("position_only_gap_sizes", ()))
    return {key: [size for size in sizes if size not in moved]
            for key, sizes in entry.get("contact_changes", {}).items()}


def review_priority(entry):
    if any(change["after"] == "overlap" and "common_shift_px" not in change
           for change in entry.get("raster_changes", ())):
        return -1
    changes = review_gaps(entry)
    if changes:
        if changes["introduced"] or changes["uncompared"]:
            return 0
        if changes["persistent"]:
            return 1
        if changes["resolved"]:
            return 2
        return 4 if changes["unchanged"] else 3
    return 0 if entry["raster_contacts"] or "possibly_touching" in entry["observations"] else 3


def excess_against_latin(entry):
    reference = entry.get("latin_reference")
    if reference and reference["difference_px"] >= max(2, .04 * reference["size_px"]):
        return reference["difference_px"]
    return 0


def latin_wide_pairs(records):
    groups = {"close_edges": [], "similar_edges": []}
    for row in records:
        entry = row["after"]
        if not excess_against_latin(entry):
            continue
        reference = entry["latin_reference"]
        distance = reference["examples"][0]["edge_difference_px"]
        group = "close_edges" if distance <= .012 * reference["size_px"] else "similar_edges"
        groups[group].append((reference["difference_px"], distance, row["pair"]))
    return {group: [pair for _, _, pair in sorted(rows, key=lambda row: (-row[0], row[1], row[2]))]
            for group, rows in groups.items()}


def prioritize(current, sizes, previous=None):
    reference_size = min(sizes, key=lambda size: abs(36-size))
    groups = defaultdict(list)

    def category(pair):
        return script(ord(pair[0])), tuple(char.isupper() for char in pair)

    for pair, entry in current.items():
        metrics = entry["sizes"].get(reference_size)
        if metrics:
            groups[category(pair)].append(metrics["lower_quartile_px"])

    for pair, entry in current.items():
        candidates = groups[category(pair)]
        reference = entry["sizes"].get(reference_size)
        entry["observations"] = []
        if any(metrics["minimum_px"] <= 0 for metrics in entry["sizes"].values()):
            entry["observations"].append("possibly_touching")
        if previous is not None:
            entry["contact_changes"] = contact_changes(entry, previous.get(pair))
        entry["relative_gap_px"] = None
        if reference and len(candidates) >= 5:
            delta = reference["lower_quartile_px"] - median(candidates)
            entry["relative_gap_px"] = delta
            threshold = max(1, reference_size * .04)
            if delta >= threshold:
                entry["observations"].append("wider_in_sample")
            elif delta <= -threshold:
                entry["observations"].append("narrower_in_sample")
    return sorted(current, key=lambda pair: (
        review_priority(current[pair]),
        -excess_against_latin(current[pair]),
        -abs(current[pair]["relative_gap_px"] or 0),
        -current[pair]["count"],
        pair,
    ))


def proof_word(after, before, prefer_overlap=False):
    if prefer_overlap:
        for entry in (after, before):
            contacts = (entry or {}).get("raster_contacts", {})
            strongest = max(contacts.values(), key=contact_strength, default=None)
            if strongest and strongest["overlap_px"]:
                return strongest["word"]
    if after.get("raster_changes"):
        overlap = [change for change in after["raster_changes"]
                   if change["after"] == "overlap" and "common_shift_px" not in change]
        if overlap:
            return max(overlap, key=lambda change: change["size_px"])["word"]
    changes = review_gaps(after)
    for label in ("introduced", "persistent", "uncompared", "resolved", "unchanged"):
        if changes.get(label):
            entry = before if label == "resolved" else after
            return entry["sizes"][max(changes[label])]["word_at_minimum"]
    if "possibly_touching" in after["observations"]:
        metric = min(after["sizes"].values(), key=lambda item: item["minimum_px"])
        return metric["word_at_minimum"]
    if excess_against_latin(after):
        return after["latin_reference"]["word"]
    if after["raster_contacts"]:
        return max(after["raster_contacts"].values(), key=contact_strength)["word"]
    return after["examples"][0]


def contact_image(contact, view):
    left, top, right, bottom = contact["bounds_px"]
    left, top, right, bottom = left-2, top-2, right+2, bottom+2
    width, height = right-left+1, bottom-top+1
    if width * height > 65536:
        return ""
    image = Image.new("RGB", (width, height), "#fafbf8")
    colors = ((35, 103, 140), (36, 119, 93), (185, 37, 56))
    for rows, color in zip(view, colors):
        for y in range(top, bottom+1):
            if y not in rows:
                continue
            start, *_, bits = rows[y]
            for x in range(max(left, start), min(right+1, start+bits.bit_length())):
                if bits & (1 << (x-start)):
                    image.putpixel((x-left, y-top), color)
    with BytesIO() as data:
        image.save(data, format="PNG")
        encoded = base64.b64encode(data.getvalue()).decode("ascii")
    zoom = max(1, min(5, 120 // max(width, height)))
    return (f'<img class="contact-map" src="data:image/png;base64,{encoded}" width="{width*zoom}" height="{height*zoom}" '
            'alt="Фрагмент растра с выделенной зоной контакта">')


def contact_example(contact, image):
    word = contact["word"]
    index = contact["pair_index"]
    end = contact.get("pair_end", index + 2)
    context = f'{html.escape(word[:index])}<b>{html.escape(word[index:end])}</b>{html.escape(word[end:])}'
    overlap, edge = contact_strength(contact)
    return (
        f'<div class="raster-contact">{image}'
        f'<small>«<bdi>{context}</bdi>» · общих пикселей {overlap} · соседних {edge} · строк растра {contact["contact_rows"]}</small></div>'
    )


def describe_raster_changes(changes):
    if not changes:
        return ""
    labels = {
        "overlap": "появилось наложение", "edge_only": "пиксели стали соседними",
        "separate": "маски разошлись", "no_ink": "один из кластеров исчез из растра",
    }
    grouped = defaultdict(list)
    for change in changes:
        grouped["common_shift_px" in change, change["after"]].append(change)
    details = []
    for (shifted, kind), group in sorted(grouped.items()):
        example = group[0]
        counts = Counter(change["size_px"] for change in group)
        by_size = ", ".join(f"{size} px × {count}" for size, count in sorted(counts.items()))
        movement = "При общем сдвиге пары " if shifted else ""
        details.append(f'<div>{movement}{labels[kind]} · {by_size} · например, «{html.escape(example["word"])}»</div>')
    return f'<div class="size contact-changes">{"".join(details)}</div>'


def pair_scan_tables(fonts):
    columns = []
    names = {"before": "До", "after": "Образец" if len(fonts) == 1 else "После"}
    for label, measurements in fonts.items():
        phase = measurements.get("pixel_phase")
        rows = []
        for size, result in measurements["sizes"].items():
            shift = ""
            if phase is not None:
                count, measured = len(phase[size]["overlap_pairs"]), phase[size]["measured_pairs"]
                shift = f"<td>{count}" + (f" из {measured}" if measured != result["measured_pairs"] else "") + "</td>"
            rows.append(f'<tr><td>{size} px</td><td>{result["measured_pairs"]}</td>'
                        f'<td>{len(result["overlap_pairs"])}</td><td>{result["edge_only_pairs"]}</td>{shift}</tr>')
        phase_header = "<th>При сдвиге</th>" if phase is not None else ""
        columns.append(f'<table><caption>{names[label]}</caption><thead><tr><th>Кегль</th><th>Замеры</th>'
                       f'<th>Наложения</th><th>Касания по краю</th>{phase_header}</tr></thead>'
                       f'<tbody>{"".join(rows)}</tbody></table>')
    return f'<div class="pair-scan">{"".join(columns)}</div>'


CONTEXT_OVERLAP_REASONS = {
    "common_shift": "Общий сдвиг пары",
    "relative_positions": "Другое положение букв относительно друг друга",
    "glyphs_changed": "Другие глифы",
    "undetermined": "Причина не определена",
}


def context_reason_totals(scan):
    counts = Counter()
    for row in scan["sizes"].values():
        counts.update(row.get("overlap_changes", {}))
    return dict(counts)


def context_label(template):
    return "Отдельные пары" if template == "{pair}" else html.escape(template.replace("{pair}", "…"))


def pair_scan_panel(scan):
    head = f'Перебор · {len(scan["alphabet"])} букв, {scan["requested_pairs"]} пар.'
    if "contexts" not in scan:
        return f'<p>{head} Каждая пара набрана отдельно.</p>{pair_scan_tables(scan["fonts"])}'
    sections = []
    for template, fonts in scan["contexts"].items():
        totals = []
        for label, measurements in fonts.items():
            counts = context_reason_totals(measurements)
            if counts:
                side = {"before": "До · ", "after": "После · "}[label] if len(fonts) > 1 else ""
                summary = " · ".join(f"{CONTEXT_OVERLAP_REASONS[reason]} {count}" for reason, count in counts.items())
                totals.append(f'<div class="size">{side}{summary}</div>')
        sections.append(f'<section class="pair-context"><h3>{context_label(template)}</h3>'
                        f'{pair_scan_tables(fonts)}{"".join(totals)}</section>')
    reference = scan.get("reference_context")
    comparison = (f'<p>Наложения сравниваются с шаблоном «{context_label(reference)}». '
                  f'При пропуске замера берётся первый доступный шаблон.</p>' if reference else "")
    return f'<p>{head} Замеряется стык на месте <code>{{pair}}</code>.</p>{comparison}{"".join(sections)}'


def describe_context_overlaps(record, fonts, titles):
    details = []
    for label, _ in fonts:
        for change in (record[label] or {}).get("context_overlap_changes", ()):
            before, after = (html.escape(change[key]) for key in ("reference_word", "word"))
            side = f"{titles[label]} · " if len(fonts) > 1 else ""
            pixels = f'общие пиксели {change["reference_overlap_px"]} → {change["overlap_px"]}'
            reason = CONTEXT_OVERLAP_REASONS[change["reason"]]
            details.append(f'<div class="size">{side}{change["size_px"]} px · «<bdi>{before}</bdi>» → «<bdi>{after}</bdi>» · '
                           f'{pixels} · {reason}</div>')
    if not details:
        return ""
    return f'<details><summary>Наложения в разных окружениях · {len(details)}</summary>{"".join(details)}</details>'


def phase_count_label(sizes):
    results = " · ".join(
        f'{size} px — {len(row["overlap_pairs"])} из {row["measured_pairs"]}'
        for size, row in sizes.items()
    )
    return f'Пары с наложением при сдвиге · {results}'


def describe_pixel_phase(result):
    if not result["max_overlap_px"]:
        return '<div class="size">Общие пиксели при всех сдвигах · 0</div>'
    share = f'{100 * result["worst_overlap_fraction"]:.3g}'.replace(".", ",")
    word = html.escape(result["word"])
    return (f'<div class="size">Доля положений с наложением · до {share}% в «<bdi>{word}</bdi>» · '
            f'максимум общих пикселей {result["max_overlap_px"]}</div>')


def phase_sides_panel(groups):
    tables = []
    names = {"before": "До", "after": "После" if len(groups) > 1 else "Образец"}
    for label, sizes in groups.items():
        rows = []
        for size, entries in sizes.items():
            forms = Counter((entry["letter"], entry["side"]) for entry in entries)
            for entry in entries[:5]:
                letter = html.escape(entry["letter"])
                side = {"left": "Слева", "right": "Справа"}[entry["side"]]
                glyph_ids = ", ".join(map(str, entry["glyph_ids"]))
                form = f' <small>глифы {glyph_ids}</small>' if forms[entry["letter"], entry["side"]] > 1 else ""
                examples = ", ".join(f"<bdi>{html.escape(pair)}</bdi>" for pair in entry["pairs"][:4])
                affected, tested = entry["affected_neighbors"], entry["tested_neighbors"]
                rows.append(f'<tr><td>{size} px</td><td><bdi>{letter}</bdi>{form}</td><td>{side}</td>'
                            f'<td>{affected} из {tested}</td><td>{examples}</td></tr>')
        if rows:
            tables.append(f'<table><caption>{names[label]}</caption><thead><tr><th>Кегль</th><th>Буква</th>'
                          f'<th>Сторона</th><th>Соседи с наложением</th><th>Примеры</th></tr></thead>'
                          f'<tbody>{"".join(rows)}</tbody></table>')
    if not tables:
        return ""
    return ('<details><summary>Повторяющиеся наложения по сторонам букв</summary>'
            f'<div class="pair-scan">{"".join(tables)}</div></details>')


def describe_latin_reference(reference):
    if not reference:
        return ""
    size = reference["size_px"]
    examples = " · ".join(f'<bdi class="word after" style="font-size:{size}px;font-family:after">{row["pair"]}</bdi> '
                          f'<small>{row["gap_px"]:g} px</small>' for row in reference["examples"])
    return (f'<p>Просвет по нижнему квартилю на {size} px · {reference["gap_px"]:g} px '
            f'· разница с латиницей {reference["difference_px"]:+g} px</p>'
            f'<p>Латинские пары с похожими краями · {examples}</p>')


def latin_reference_panel(report):
    groups = report.get("latin_wide_pairs", {})
    if not any(groups.values()):
        return ""
    names = {"close_edges": "Близкие края", "similar_edges": "Приблизительное сходство"}
    by_pair = {row["pair"]: row["after"] for row in report["pairs"]
               if "latin_reference" in row["after"]}
    tables = []
    for group, pairs in groups.items():
        rows = []
        for pair in pairs[:8]:
            entry = by_pair[pair]
            reference = entry["latin_reference"]
            word = html.escape(reference["word"])
            donors = ", ".join(item["pair"] for item in reference["examples"])
            size = reference["size_px"]
            contacts = entry["raster_contacts"].values()
            status = ""
            if any(row["overlap_px"] for row in contacts):
                status = "<br><small>Есть наложение</small>"
            elif contacts:
                status = "<br><small>Есть касание по краю</small>"
            rows.append(f'<tr><td><bdi>{html.escape(pair)}</bdi></td>'
                        f'<td><bdi class="word after" style="font-size:{size}px;font-family:after">{word}</bdi></td>'
                        f'<td>{donors}</td><td>{reference["difference_px"]:+g} px{status}</td></tr>')
        if rows:
            count = f' · {len(rows)} из {len(pairs)}' if len(rows) < len(pairs) else ""
            tables.append(f'<table><caption>{names[group]}{count}</caption><thead><tr><th>Пара</th><th>Слово</th>'
                          '<th>Латинские пары</th><th>Разница</th></tr></thead>'
                          f'<tbody>{"".join(rows)}</tbody></table>')
    size = next(iter(by_pair.values()))["latin_reference"]["size_px"]
    return (f'<section><h2>Широкие пары относительно латиницы</h2><p>Замеры на {size} px</p>'
            f'<div class="pair-scan latin-reference">{"".join(tables)}</div></section>')


def size_intervals(sizes):
    spans = []
    for size in sorted(set(sizes)):
        if spans and size == spans[-1][1] + 1:
            spans[-1][1] = size
        else:
            spans.append([size, size])
    return ", ".join(str(first) if first == last else f"{first}–{last}" for first, last in spans)


def phase_changes_panel(changes, limit, font_labels=("before", "after")):
    labels = {"introduced": "Появилось", "increased": "Усилилось", "mixed": "Смешанное изменение",
              "resolved": "Исчезло", "decreased": "Ослабло"}
    headings = "".join(f"<th>{label}</th>" for label in labels.values())
    counts = "".join(
        f'<tr><td>{size} px</td><td>{row["compared"]}</td>'
        f'{"".join(f"<td>{row[kind]}</td>" for kind in labels)}</tr>'
        for size, row in changes["sizes"].items()
    )
    table = ('<div class="phase-change-table"><table><thead><tr><th>Кегль</th><th>Проверено стыков</th>'
             f'{headings}</tr></thead><tbody>{counts}</tbody></table></div>')
    if len(changes["sizes"]) > 8:
        table = f'<details><summary>Сводка по кеглям · {len(changes["sizes"])}</summary>{table}</details>'
    overview = f'<section><h2>Изменения наложений в словах при переборе сдвига</h2>{table}</section>'
    cases = changes["cases"]
    if not cases:
        return overview

    def evidence(side):
        share = f'{100 * side["overlap_fraction"]:.3g}'.replace(".", ",")
        return f'{share}% · {side["overlap_px"]} px'

    occurrences = defaultdict(list)
    for row in cases:
        key = row["word"], row["pair_index"], row["pair"], row["kind"]
        occurrences[key].append(row)
    before_label, after_label = font_labels
    rows = []
    for group in list(occurrences.values())[:limit]:
        row = group[0]
        word, pair = html.escape(row["word"]), html.escape(row["pair"])
        size = row["size_px"]
        sizes = f"{size} px"
        if len(group) > 1:
            intervals = size_intervals(item["size_px"] for item in group)
            samples = "".join(
                f'<small>{item["size_px"]} px · {evidence(item["before"])} → {evidence(item["after"])}</small>'
                for item in sorted(group, key=lambda item: item["size_px"])
            )
            sizes = (f'<details class="phase-size-detail"><summary>{intervals} px</summary>{samples}</details>'
                     f'<small>Образец {size} px</small>')
        rows.append(f'<tr><td>{labels[row["kind"]]}</td><td><bdi>{pair}</bdi> · {row["pair_index"] + 1}</td>'
                    f'<td>{sizes}</td><td><bdi class="word {before_label}" style="font:{size}px {before_label}">{word}</bdi>'
                    f'<br><small>{evidence(row["before"])}</small></td>'
                    f'<td><bdi class="word {after_label}" style="font:{size}px {after_label}">{word}</bdi>'
                    f'<br><small>{evidence(row["after"])}</small></td></tr>')
    opened = " open" if cases[0]["kind"] in {"introduced", "increased", "mixed"} else ""
    return (overview + f'<details{opened}><summary>Изменённые стыки в словах · {len(rows)} из {len(occurrences)}</summary>'
            '<div class="phase-change-table"><table><thead><tr><th>Изменение</th><th>Пара и позиция</th>'
            '<th>Кегль</th><th>До</th><th>После</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details>')


def proof_panel(fonts, report, views, sizes, limit, show_locations=True):
    rows = []
    for record in report["pairs"][:limit]:
        pair = record["pair"]
        labels = {
            "possibly_touching": "Просвет ≤ 0 px",
            "wider_in_sample": "Шире похожих пар",
            "narrower_in_sample": "Уже похожих пар",
        }
        changes = review_gaps(record["after"])
        observations = [labels[item] for item in record["after"]["observations"]
                        if not changes or item != "possibly_touching"]
        if changes:
            contact_labels = {
                "introduced": "Просвет стал ≤ 0",
                "persistent": "Просвет остаётся ≤ 0",
                "resolved": "После правки появился просвет",
                "unchanged": "Прежний просвет ≤ 0",
                "uncompared": "Просвет ≤ 0 без замера до правки",
            }
            phase = record["after"].get("position_only_gap_sizes", ())
            observations.extend(f'{label} ({", ".join(map(str, changes[key]))} px)'
                                for key, label in contact_labels.items() if changes[key])
            if phase:
                observations.append(f'Просвет изменился при общем сдвиге ({", ".join(map(str, phase))} px)')
        caption = ", ".join(observations)
        titles = {"before": "До", "after": "После" if len(fonts) > 1 else "Образец"}
        samples = [f'<h3>{titles[label]}</h3>' for label, _ in fonts]
        for size in sizes:
            example, layer = views[pair, size]
            for label, _ in fonts:
                column = record.get(label)
                metric = column["sizes"].get(size) if column else None
                contact, image = layer.get(label, (None, ""))
                rendered_word = (
                    f'<bdi class="word {label}" style="font-size:{size}px;font-family:{label}">{html.escape(example)}</bdi>'
                    if report["displayable"][label][example] else ""
                )
                description = "нет замера горизонтального просвета"
                if metric:
                    description = f'мин. {metric["minimum_px"]} px в «{html.escape(metric["word_at_minimum"])}»'
                    if metric["minimum_px"] <= 0 and not column["raster_contacts"].get(size):
                        description += " · маски раздельны"
                samples.append(
                    f'<div class="sample-cell"><div><span class="size">{size} px</span> '
                    f'{rendered_word} <small>{description}</small></div>'
                )
                if contact:
                    samples.append(contact_example(contact, image))
                phase_sample = column["pixel_phase"].get(size) if column and "pixel_phase" in column else None
                if phase_sample:
                    samples.append(describe_pixel_phase(phase_sample))
                samples.append("</div>")
        rows.append(f'<article><h2>{html.escape(pair)} <small>{html.escape(caption)}</small></h2>'
                    f'{describe_latin_reference(record["after"].get("latin_reference"))}'
                    f'{describe_raster_changes(record["after"].get("raster_changes", []))}'
                    f'{describe_context_overlaps(record, fonts, titles)}'
                    f'<div class="sample" style="--columns:{len(fonts)}">{"".join(samples)}</div></article>')
    coverage = "".join(
        f'<p>Пропущенные буквы ({html.escape(label)}) · {html.escape(missing)}</p>'
        for label, missing in report["missing_letters"].items() if missing
    )
    skipped = report["unmeasured_adjacencies"]
    grouped = report["within_clusters"]
    inside = f" · внутри кластеров {grouped}" if grouped else ""
    mixed_direction = report.get("mixed_direction_adjacencies", 0)
    mixed = f" · в словах с разными направлениями {mixed_direction}" if mixed_direction else ""
    locations = "".join(
        f'<p>{"До" if label == "before" else "После"} · '
        f'{html.escape(", ".join(f"{tag} {value:g}" for tag, value in values.items()))}</p>'
        for label, values in report["axis_locations"].items() if values
    ) if show_locations else ""
    style = ";".join(f"--{label}-axes:{css_axes(values)}" for label, values in report["axis_locations"].items())
    unavailable = html.escape(", ".join(report.get("unmeasured_pairs", [])))
    missing_pairs = f"<p>Нет замера для пар {unavailable}</p>" if unavailable else ""
    pair_scan = pair_scan_panel(report["pair_scan"]) if "pair_scan" in report else ""
    phase_summary = ""
    if "pixel_phase" in report:
        names = {"before": "До · ", "after": "После · " if len(fonts) > 1 else ""}
        lines = "".join(f'<div class="size">{names[label]}{phase_count_label(sizes)}</div>'
                        for label, sizes in report["pixel_phase"].items())
        phase_summary = ("<p>Проверены все горизонтальные сдвиги пары в пределах одного пикселя. "
                         f"Положение контуров относительно друг друга сохраняется.</p>{lines}"
                         f'{phase_sides_panel(report["pixel_phase_by_side"])}')
    pair_scope = "выбранных пар" if "unmeasured_pairs" in report else "измеренных пар"
    return (
        f'<div style="{html.escape(style, quote=True)}">'
        f'{phase_summary}'
        f'{phase_changes_panel(report["phase_changes"], limit) if "phase_changes" in report else ""}'
        f'{pair_scan}'
        f'{latin_reference_panel(report)}'
        f'<p>Показано {len(rows)} из {len(report["pairs"])} {pair_scope}. '
        f'Соседств без прямого замера · {skipped}{inside}{mixed}.</p>'
        f'{missing_pairs}'
        f'{coverage}{locations}{"".join(rows)}</div>'
    )


def write_page(path, fonts, reports, views, limit, palettes, optical_size=False):
    font_css = []
    for label, source in fonts:
        encoded = base64.b64encode(source.read_bytes()).decode("ascii")
        subtype = "otf" if source.suffix.lower() == ".otf" else "ttf"
        font_css.append(f"@font-face{{font-family:{label};src:url(data:font/{subtype};base64,{encoded})}}")
        font_css.append(f".word.{label}{{font-variation-settings:var(--{label}-axes)}}")
        if label in palettes:
            font_css.append(f"@font-palette-values --{label}{{font-family:{label};base-palette:{palettes[label]}}}")
            font_css.append(f".word.{label}{{font-palette:--{label}}}")
    notes = []
    if optical_size:
        notes.append("<p>Оптический размер · opsz следует за кеглем в пределах диапазона каждого шрифта.</p>")
    if palettes:
        notes.append(f'<p>Палитра CPAL {next(iter(palettes.values()))}.</p>')
    if any(panel.get("svg_rasterized") for panel in reports):
        notes.append("<p>Рисунки OpenType SVG измерены по прозрачности растра librsvg. "
                     "Для текстовых образцов браузер выбирает цветовой формат сам.</p>")
    if len(reports) == 1:
        content = proof_panel(fonts, reports[0], views[0], reports[0]["sizes_px"], limit)
    else:
        labels = {
            "introduced": "новых",
            "persistent": "оставшихся",
            "resolved": "с появившимся просветом",
            "unchanged": "неизменившихся",
            "uncompared": "без замера до правки",
            "possibly_touching": "возможных",
        }
        panels = []
        for report, view in zip(reports, views):
            axis_text = " · ".join(f"{tag} {value:g}" for tag, value in report["axis_locations"]["after"].items())
            sizes = report["sizes_px"]
            if optical_size:
                axis_text = f"{sizes[0]} px" + (f" · {axis_text}" if axis_text else "")
            counts = report["contact_counts"]
            if len(fonts) == 2:
                counts = Counter(key for row in report["pairs"] for key, sizes in review_gaps(row["after"]).items()
                                 if sizes)
            contacts = ", ".join(f"{count} {labels[key]}" for key, count in counts.items())
            moved = report["raster_position_change_counts"].get("overlap", 0)
            overlap = report["raster_change_counts"].get("overlap", 0) - moved
            extra = f" · мест с новым наложением {overlap}" if overlap else ""
            if moved:
                extra += f" · наложений при общем сдвиге {moved}"
            if "phase_changes" in report:
                raised = sum(row["introduced"] + row["increased"] + row["mixed"]
                             for row in report["phase_changes"]["sizes"].values())
                if raised:
                    extra += f" · новых или изменившихся рисков при сдвиге {raised}"
            summary = html.escape(f"{axis_text} · просветы ≤ 0 px {contacts or '0'}{extra}")
            locations = report["axis_locations"]
            show_locations = "before" in locations and locations["before"] != locations["after"]
            panel = proof_panel(fonts, report, view, sizes, limit, show_locations=show_locations)
            panels.append(f'<details><summary>{summary}</summary>{panel}</details>')
        panel_label = "Проверено сочетаний кегля и осей" if optical_size else "Проверено положений осей"
        content = f'<p>{panel_label} · {len(reports)}</p>{"".join(panels)}'
    show_contact_legend = any(layers for panel in views for _, layers in panel.values())
    path.write_text(f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Интервалы в тексте</title>
<style>
{''.join(font_css)}
body{{margin:2rem auto;padding:0 1rem;max-width:70rem;color:#1b2824;background:#fafbf8;font:16px/1.5 system-ui}}
article{{border-top:1px solid #ccd4ce;padding:1rem 0}}h2,h3{{margin:0 0 .4rem}}h3,small,.size{{font-size:.875rem;color:#4f6257}}
.pair-scan{{display:flex;flex-wrap:wrap;gap:1rem 2rem}}
.phase-change-table{{overflow-x:auto}}
.phase-change-table table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}
.phase-change-table th,.phase-change-table td{{text-align:left;padding:.25rem .55rem;border-bottom:1px solid #ccd4ce}}
.phase-change-table .phase-size-detail{{padding:0;border:0}}
.phase-size-detail small{{display:block;white-space:nowrap}}
.latin-reference{{overflow-x:auto}}
.pair-scan table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}
.pair-scan caption,.pair-scan th,.pair-scan td{{text-align:left;padding:.15rem .5rem}}
.pair-scan thead{{border-bottom:1px solid #ccd4ce}}
.pair-context{{margin:.75rem 0 1rem}}
.sample{{display:grid;grid-template-columns:repeat(var(--columns),minmax(0,1fr));gap:.5rem 1rem;overflow-wrap:anywhere}}
.sample-cell{{padding-bottom:.35rem}}.contact-changes{{margin:.4rem 0 .65rem}}
.word{{font-kerning:normal;font-optical-sizing:none}}
.raster-contact{{display:flex;align-items:center;gap:.45rem;margin:.25rem 0 .45rem}}
.contact-map{{image-rendering:pixelated;max-width:100%;border:1px solid #ccd4ce;flex:none}}
details{{border-top:1px solid #ccd4ce;padding:0.6rem 0}}summary{{cursor:pointer}}
</style>
<h1>Интервалы в тексте</h1>
{''.join(notes)}
{('<p>На снимках растра красным отмечено место соприкосновения.</p>' if show_contact_legend else '')}
<main>{content}</main></html>""", encoding="utf-8")


def raster_views(pairs, sizes, measured, prefer_overlap=False):
    views = {}
    priority = {"overlap": 0, "no_ink": 1, "separate": 2, "edge_only": 3}
    for row in pairs:
        pair = row["pair"]
        for size in sizes:
            after = row["after"]["raster_contacts"].get(size)
            before = (row["before"] or {}).get("raster_contacts", {}).get(size)
            changes = [change for change in row["after"].get("raster_changes", ()) if change["size_px"] == size]
            overlap = next((contact for contact in (after, before) if contact and contact["overlap_px"]), None)
            if prefer_overlap and overlap:
                contact = overlap
            elif changes:
                contact = min(changes, key=lambda change: ("common_shift_px" in change, priority[change["after"]]))
            else:
                contact = after or before
            example = contact["word"] if contact else row["example"]
            layers = {}
            if contact:
                for label, measurement in measured.items():
                    if "before" in measured:
                        context = (pair, size, example, contact["pair_index"])
                        state = measurement.contact_states.get(context)
                        detected, view = (state.contact, state.view) if state else (None, None)
                    else:
                        detected = measurement.pairs[pair]["raster_contacts"].get(size)
                        view = measurement.contact_views.get((pair, size))
                    if detected:
                        layers[label] = detected, contact_image(detected, view)
            views[pair, size] = (example, layers)
    return views


def empty_pair_scan(sizes):
    return {
        "measured_pairs": 0,
        "sizes": {size: {"measured_pairs": 0, "overlap_pairs": [], "edge_only_pairs": 0} for size in sizes},
    }


def empty_phase_counts(sizes):
    return {size: {"measured_pairs": 0, "overlap_pairs": []} for size in sizes}


def count_pixel_phase(row, pair, peak):
    row["measured_pairs"] += 1
    if peak:
        row["overlap_pairs"].append(pair)


def pixel_phase_counts(pairs, sizes):
    counts = empty_phase_counts(sizes)
    for pair, entry in pairs.items():
        for size, result in entry.get("pixel_phase", {}).items():
            count_pixel_phase(counts[size], pair, result["max_overlap_px"])
    return counts


def phase_priority(entry):
    return max(((case["worst_overlap_fraction"], case["max_overlap_px"])
                for case in (entry or {}).get("pixel_phase", {}).values()), default=(0, 0))


def count_pair_scan(row, pair, contact):
    row["measured_pairs"] += 1
    if contact and contact["overlap_px"]:
        row["overlap_pairs"].append(pair)
    elif contact:
        row["edge_only_pairs"] += 1


def scan_pairs(pairs, sizes):
    scan = empty_pair_scan(sizes)
    for pair, entry in pairs.items():
        contacts = entry["raster_contacts"]
        if entry["sizes"] or contacts or entry.get("raster_changes"):
            scan["measured_pairs"] += 1
        for size in entry["sizes"].keys() | contacts.keys():
            count_pair_scan(scan["sizes"][size], pair, contacts.get(size))
    return scan


def measure_proof(fonts, faces, words, sizes, locations, palettes, svg_sources, prefer_svg, limit, selected_pairs,
                  specimen=None, pixel_phase=False, latin_reference_size=None):
    measured = {}
    for label, path in fonts:
        try:
            measured[label] = measure(path, faces[label], words, sizes, locations[label],
                                      palettes.get(label), svg_sources.get(label), prefer_svg,
                                      compare_contacts=len(fonts) == 2, specimen=specimen, pixel_phase=pixel_phase,
                                      latin_reference_size=latin_reference_size if label == "after" else None)
        except (freetype.FT_Exception, ValueError) as error:
            raise ValueError(f"{path}: cannot rasterize glyphs: {error}") from error
    after = measured["after"].pairs
    before = measured["before"].pairs if "before" in measured else None
    missing = {label: result.missing for label, result in measured.items()}
    if before is not None:
        compare_rasters(measured["before"], measured["after"])
    ordered = prioritize(after, sizes, before)
    if selected_pairs:
        ordered = [pair for pair in selected_pairs if pair in after]
    elif specimen:
        def worst_overlap(entry):
            return max((contact["overlap_px"] for contact in entry["raster_contacts"].values()), default=0)

        ordered.sort(key=lambda pair: (-worst_overlap(after[pair]),
                                      -worst_overlap(before[pair]) if before and pair in before else 0))
    if pixel_phase and not selected_pairs:
        ordered.sort(key=lambda pair: (phase_priority(after[pair]), phase_priority(before.get(pair) if before else None)),
                     reverse=True)
    pairs = []
    prefer_overlap = bool(specimen and specimen.contexts)
    for pair in ordered:
        old = before.get(pair) if before is not None else None
        example = proof_word(after[pair], old, prefer_overlap)
        pairs.append({"pair": pair, "after": after[pair], "before": old, "example": example})
    views = raster_views(pairs[:limit], sizes, measured, prefer_overlap)
    examples = {word for word, _ in views.values()} | {row["example"] for row in pairs[:limit]}
    counts = Counter()
    raster_counts = Counter()
    raster_changes = Counter()
    position_changes = Counter()
    for record in pairs:
        entry = record["after"]
        if "contact_changes" in entry:
            counts.update(key for key, sizes_at_contact in entry["contact_changes"].items() if sizes_at_contact)
        elif "possibly_touching" in entry["observations"]:
            counts["possibly_touching"] += 1
        raster_counts.update("overlap" if contact["overlap_px"] else "edge_only"
                             for contact in entry["raster_contacts"].values())
        raster_changes.update(change["after"] for change in entry.get("raster_changes", ()))
        position_changes.update(change["after"] for change in entry.get("raster_changes", ())
                                if "common_shift_px" in change)
    if specimen:
        requested = len(specimen.alphabet) ** 2 * max(1, len(specimen.contexts))
    else:
        requested = sum((sum(char.isalpha() for char in word)-1)*count for word, count in words.items())
    report = {
        "sizes_px": sizes, "axis_locations": locations, "unique_words": len(words),
        "missing_letters": {key: "".join(value) for key, value in missing.items()},
        "unmeasured_adjacencies": requested - measured["after"].measured_adjacencies,
        "within_clusters": measured["after"].within_clusters,
        "displayable": {key: {word: not set(word) & set(value) for word in examples} for key, value in missing.items()},
        "pairs": pairs, "contact_counts": dict(counts), "raster_contact_counts": dict(raster_counts),
        "raster_change_counts": dict(raster_changes), "raster_position_change_counts": dict(position_changes),
    }
    if latin_reference_size is not None:
        report["latin_wide_pairs"] = latin_wide_pairs(pairs)
    if selected_pairs:
        report["unmeasured_pairs"] = [pair for pair in selected_pairs if pair not in after]
    if pixel_phase:
        report["pixel_phase"] = {label: pixel_phase_counts(result.pairs, sizes) for label, result in measured.items()}
        report["pixel_phase_by_side"] = {label: result.phase_sides for label, result in measured.items()}
        if before is not None:
            report["phase_changes"] = compare_phase_occurrences(measured["before"], measured["after"], sizes, selected_pairs)
    if specimen:
        report["pair_scan"] = {
            "alphabet": specimen.alphabet, "requested_pairs": len(specimen.alphabet) ** 2,
            "fonts": {label: scan_pairs(result.pairs, sizes) for label, result in measured.items()},
        }
        if specimen.contexts:
            report["pair_scan"]["requested_adjacencies"] = requested
            report["pair_scan"]["contexts"] = {
                template: {label: result.pair_contexts[template] for label, result in measured.items()}
                for template in specimen.contexts
            }
            if len(specimen.contexts) > 1:
                report["pair_scan"]["reference_context"] = specimen.reference_context
    if measured["after"].mixed_direction:
        report["mixed_direction_adjacencies"] = measured["after"].mixed_direction
    svg_rasterized = [label for label, item in measured.items() if item.used_svg]
    if svg_rasterized:
        report["svg_rasterized"] = svg_rasterized
    return report, views


def raster_inputs(fonts, faces, palette_index, svg_mode):
    palettes = {}
    for label, path in fonts:
        face = faces[label]
        if face.has_color_layers or face.has_color_paint or (
            svg_mode != "ignore" and face.has_color_svg and face.has_color_palettes
        ):
            palette = palette_index if palette_index is not None else 0
            if not 0 <= palette < len(face.color_palettes):
                raise ValueError(f"{path}: choose an existing zero-based CPAL palette index.")
            palettes[label] = palette
    if palette_index is not None and not palettes:
        raise ValueError("--palette requires a color font with CPAL palettes.")
    svg_sources = {label: svg_masks(path, palettes.get(label))
                   for label, path in fonts if svg_mode != "ignore" and faces[label].has_color_svg}
    if svg_mode == "prefer" and not svg_sources:
        raise ValueError("--svg prefer requires a font with OpenType SVG artwork.")
    return palettes, svg_sources


def proof(args):
    sizes = list(dict.fromkeys(args.size or [14, 18, 24, 36, 48]))
    if not all(8 <= size <= 192 for size in sizes) or args.limit < 1:
        raise ValueError("Use sizes between 8 and 192 px and a positive --limit.")
    if args.output.suffix.lower() != ".html":
        raise ValueError("The proof output must be an .html path.")
    selected_pairs = list(dict.fromkeys(unicodedata.normalize("NFC", pair) for pair in args.pair))
    if any(len(pair) != 2 or not pair.isalpha() for pair in selected_pairs):
        raise ValueError("Each --pair must contain two letters.")
    limit = max(args.limit, len(selected_pairs))
    words, specimen = proof_words(args)
    if not words:
        raise ValueError("The specimen must contain letters.")
    fonts = [("after", args.font)]
    if args.before:
        fonts.insert(0, ("before", args.before))
    faces = {label: hb.Face(path.read_bytes()) for label, path in fonts}
    palettes, svg_sources = raster_inputs(fonts, faces, args.palette, args.svg)
    optical_size = any(args.optical_bounds.values())
    if optical_size:
        samples = [
            ([size], {label: optical_location(location, args.optical_bounds[label], size)
                      for label, location in locations.items()})
            for size in sizes for locations in args.locations
        ]
    else:
        samples = [(sizes, locations) for locations in args.locations]
    reference_size = min(sizes, key=lambda size: (abs(size - 64), -size)) if args.latin_reference else None
    reports, views = zip(*(
        measure_proof(fonts, faces, words, panel_sizes, location, palettes, svg_sources, args.svg == "prefer",
                      limit, selected_pairs, specimen, args.pixel_phase,
                      reference_size if reference_size in panel_sizes else None)
        for panel_sizes, location in samples
    ))
    available_pairs = {row["pair"] for panel in reports for row in panel["pairs"]}
    if selected_pairs and not available_pairs:
        raise ValueError("The specimen has no measurable examples for the chosen pairs.")
    report = reports[0]
    if len(reports) > 1:
        contacts = Counter()
        raster_contacts = Counter()
        raster_changes = Counter()
        position_changes = Counter()
        for panel in reports:
            contacts.update(panel["contact_counts"])
            raster_contacts.update(panel["raster_contact_counts"])
            raster_changes.update(panel["raster_change_counts"])
            position_changes.update(panel["raster_position_change_counts"])
        report = {
            "columns": args.columns, "rows": len(reports) // args.columns,
            "contact_counts": dict(contacts), "raster_contact_counts": dict(raster_contacts),
            "raster_change_counts": dict(raster_changes),
            "raster_position_change_counts": dict(position_changes), "panels": reports,
        }
    report["engines"] = {"freetype": ".".join(map(str, freetype.version())), "harfbuzz": hb.version_string()}
    if optical_size:
        report["optical_size"] = True
    colr_palettes = {label: palette for label, palette in palettes.items()
                     if faces[label].has_color_layers or faces[label].has_color_paint}
    if colr_palettes:
        report["colr_palettes"] = colr_palettes
    used_svg = {label for panel in reports for label in panel.get("svg_rasterized", ())}
    if used_svg:
        report["svg_rasterized"] = [label for label, _ in fonts if label in used_svg]
        report["engines"]["librsvg"] = svg_engine().version
        svg_palettes = {label: palette for label, palette in palettes.items() if label in used_svg}
        if svg_palettes:
            report["svg_palettes"] = svg_palettes
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report_file = args.output.with_suffix(".json")
    write_page(args.output, fonts, reports, views, limit, palettes, optical_size)
    report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        "html": str(args.output), "report": str(report_file), "locations": len(reports),
        "measured_pairs": len(available_pairs), "contact_counts": report["contact_counts"],
        "raster_contact_counts": report["raster_contact_counts"],
        "raster_change_counts": report["raster_change_counts"],
        "raster_position_change_counts": report["raster_position_change_counts"],
        "missing_letters": reports[0]["missing_letters"],
    }
    if optical_size:
        summary["optical_size"] = True
        summary["panels"] = [{"sizes_px": panel["sizes_px"], "axis_locations": panel["axis_locations"]}
                             for panel in reports]
    if specimen:
        summary["requested_pairs"] = reports[0]["pair_scan"]["requested_pairs"]
        summary["scan_measured_pairs_by_location"] = [
            {label: row["measured_pairs"] for label, row in panel["pair_scan"]["fonts"].items()}
            for panel in reports
        ]
        if specimen.contexts:
            summary["requested_adjacencies"] = reports[0]["pair_scan"]["requested_adjacencies"]
            summary["scan_overlaps_by_location"] = [
                {template: {label: sum(len(size["overlap_pairs"]) for size in row["sizes"].values())
                            for label, row in fonts.items()}
                 for template, fonts in panel["pair_scan"]["contexts"].items()}
                for panel in reports
            ]
            if len(specimen.contexts) > 1:
                summary["scan_overlap_causes_by_location"] = [
                    {template: {label: context_reason_totals(row) for label, row in fonts.items()}
                     for template, fonts in panel["pair_scan"]["contexts"].items()}
                    for panel in reports
                ]
    if args.pixel_phase:
        if args.before:
            summary["phase_changes_by_location"] = [panel["phase_changes"]["sizes"] for panel in reports]
        summary["pixel_phase_counts_by_location"] = [
            {label: {size: {"measured_pairs": row["measured_pairs"], "overlap_pairs": len(row["overlap_pairs"])}
                     for size, row in sizes.items()}
             for label, sizes in panel["pixel_phase"].items()}
            for panel in reports
        ]
        summary["pixel_phase_focus_by_location"] = [
            {label: {size: [
                {key: entry[key] for key in ("letter", "side", "glyph_ids", "affected_neighbors", "tested_neighbors")}
                for entry in entries[:3]
            ] for size, entries in sizes.items() if entries}
             for label, sizes in panel["pixel_phase_by_side"].items()}
            for panel in reports
        ]
    print(json.dumps(summary, ensure_ascii=False))
