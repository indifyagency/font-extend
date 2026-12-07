"""Find raster contacts between a shaped mark and its surroundings in a word."""

import unicodedata
from bisect import bisect_right
from collections import Counter
from functools import lru_cache

import uharfbuzz as hb

from font_extend.glyphs.glyph_raster import glyph_rows, open_face, painted_rows, place_cluster
from font_extend.proof.spacing_proof import (
    contact_image, contact_pixels, phase_masks, shape_word_clusters, specimen_words,
)


def contact_key(item):
    return item["word"], item["letter_index"], item["target"], item["relation"]


def word_mark_targets(lines, targets):
    wanted = set(targets)
    words = {}
    for word in dict.fromkeys(specimen_words(lines)):
        base = None
        occurrences = Counter()
        for index, char in enumerate(word):
            for scalar in unicodedata.normalize("NFD", char):
                if scalar.isalpha():
                    base = index, ord(scalar)
                elif base and (base[1], ord(scalar)) in wanted:
                    occurrences[(*base, ord(scalar))] += 1
        if occurrences:
            words[word] = occurrences
    return words


def raster_rows(path, font, size, location, palette, svg_rows):
    face = open_face(path)
    if location:
        face.set_var_design_coords(tuple(location.values()))
    face.set_pixel_sizes(0, size)
    painter = None
    if palette is not None and (font.face.has_color_layers or font.face.has_color_paint):
        painter = hb.RasterPaint()
        painter.palette = palette
        scale = size / font.face.upem
        painter.transform = (scale, 0, 0, scale, 0, 0)

    @lru_cache(maxsize=8192)
    def rows(glyph_id):
        if painter is not None and (font.face.glyph_has_color_paint(glyph_id)
                                    or font.face.get_glyph_color_layers(glyph_id)):
            return painted_rows(painter, font, glyph_id)
        if svg_rows is not None:
            bitmap = svg_rows(glyph_id, size)
            if bitmap is not None:
                return bitmap
        return glyph_rows(face, glyph_id)

    return rows


def mark_contact(mark, other, rows, size, units, initial):
    initial_contact, touched = contact_pixels(*initial)
    best_contact, best_view = initial_contact, (*initial, touched)
    peak = initial_contact["overlap_px"] if initial_contact else 0
    fraction = 0
    for width, masks in phase_masks(mark, other, rows, size, units):
        contact, touched = contact_pixels(*masks)
        if contact and contact["overlap_px"]:
            fraction += width
            if contact["overlap_px"] > peak:
                peak = contact["overlap_px"]
                best_contact, best_view = contact, (*masks, touched)
    if best_contact is None:
        return None, None
    return {
        "overlap_px": initial_contact["overlap_px"] if initial_contact else 0,
        "edge_px": initial_contact["edge_px"] if initial_contact else 0,
        "max_overlap_px": peak,
        "overlap_fraction": round(float(fraction), 6),
        "bounds_px": best_contact["bounds_px"],
    }, (best_contact, best_view)


def word_contacts(path, font, words, size, location, palette, svg_rows, include_images=True):
    report = {"measured_marks": 0, "neighbor_overlaps": 0, "base_cluster_overlaps": 0,
              "unmeasured": [], "contacts": []}
    tested, views = set(), {}
    if not words:
        return report, tested, {}
    rows = raster_rows(path, font, size, location, palette, svg_rows)
    units = font.face.upem

    @lru_cache(maxsize=8192)
    def place(placements):
        return place_cluster(placements, rows, size, units)

    for word, occurrences in words.items():
        clusters, direction, _ = shape_word_clusters(font, word)
        starts = sorted(clusters)
        missing = any(not gid for glyphs in clusters.values() for gid, _, _ in glyphs)
        for (index, base, mark), count in occurrences.items():
            target = chr(base) + chr(mark)
            info = {"word": word, "letter_index": index, "target": target}
            cluster_index = bisect_right(starts, index) - 1
            reason = None
            if direction != "ltr" or cluster_index < 0:
                reason = "unavailable_run"
            elif missing:
                reason = "missing_glyph"
            elif count != 1:
                reason = "repeated_mark"
            else:
                start = starts[cluster_index]
                end = starts[cluster_index + 1] if cluster_index + 1 < len(starts) else len(word)
                placements = tuple(clusters[start])
                mark_id = font.get_nominal_glyph(mark)
                matches = [offset for offset, (gid, _, _) in enumerate(placements) if gid == mark_id]
                if start != index or any(char.isalpha() for char in word[index + 1:end]):
                    reason = "shared_cluster"
                elif len(matches) != 1 or len(placements) < 2:
                    composed = unicodedata.normalize("NFC", target)
                    ready = font.get_nominal_glyph(ord(composed)) if len(composed) == 1 else None
                    reason = "precomposed" if ready and placements[0][0] == ready else "mark_not_separate"
                else:
                    selected = matches[0]
                    mark_glyph = (placements[selected],)
                    if not place(mark_glyph):
                        reason = "no_mark_ink"
            if reason:
                report["unmeasured"].append({**info, "reason": reason})
                continue
            report["measured_marks"] += 1
            info["letter_end"] = end
            partners = [("base_cluster", word[start:end], placements[:selected] + placements[selected + 1:])]
            for relation, neighbor in (("left", cluster_index - 1), ("right", cluster_index + 1)):
                if 0 <= neighbor < len(starts):
                    begin = starts[neighbor]
                    stop = starts[neighbor + 1] if neighbor + 1 < len(starts) else len(word)
                    partners.append((relation, word[begin:stop], tuple(clusters[begin])))
            for relation, text, other in partners:
                key = word, index, target, relation
                if not place(other):
                    continue
                tested.add(key)
                hit, view = mark_contact(mark_glyph, other, rows, size, units, (place(mark_glyph), place(other)))
                if hit is None:
                    continue
                if hit["max_overlap_px"]:
                    field = "base_cluster_overlaps" if relation == "base_cluster" else "neighbor_overlaps"
                    report[field] += 1
                report["contacts"].append({**info, "relation": relation, "other": text, **hit})
                if include_images:
                    views[key] = view
    strongest = sorted(report["contacts"], key=lambda item: (-item["max_overlap_px"], -item["edge_px"]))
    pictures = {key: contact_image(*views[key]) for item in strongest[:12] if (key := contact_key(item)) in views}
    return report, tested, pictures
