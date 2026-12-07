"""Compare rebuilt sidebearing variants using the proof raster."""

import html
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from statistics import median
from types import SimpleNamespace

import uharfbuzz as hb

from font_extend.proof.spacing_proof import (
    compare_phase_occurrences, compare_word_contacts, contact_image, input_lines, mean_phase_gap,
    measure, phase_changes_panel, pixel_phase_counts, proof_words, raster_inputs, relative_placements, specimen_words,
)
from font_extend.proof.trial_preview import save_trial_report, specimen_page


@dataclass(slots=True)
class BearingVariant:
    kind: str
    delta: int
    metrics: dict
    path: Path
    rules: list | None


def trial_specimens(args, char):
    sizes = list(dict.fromkeys(args.size or [16, 24, 32]))
    if not all(8 <= size <= 192 for size in sizes):
        raise ValueError("Use sizes between 8 and 192 px.")
    pairs, specimen = proof_words(SimpleNamespace(all_pairs=args.alphabet, pair_context=args.pair_context,
                                                text=[], text_file=None))
    if char not in specimen.alphabet:
        raise ValueError("Include the target letter in --alphabet.")
    specimens = {"pairs": (pairs, specimen)}
    lines = input_lines(args) if args.text or args.text_file else []
    if lines:
        specimens["text"] = Counter(specimen_words(lines)), None
    return specimens, sizes, lines


def compare_counts(counts, char, reference):
    for size, row in counts.items():
        pairs = set(row["overlap_pairs"])
        baseline = set(reference[size]["overlap_pairs"]) if reference else pairs
        row.update(target_overlap_pairs=sorted(pair for pair in pairs if char in pair),
                   introduced_pairs=sorted(pairs - baseline), resolved_pairs=sorted(baseline - pairs))
    return counts


def summarize(measured, sizes, char, reference):
    baseline = reference["sizes"] if reference else None
    counts = compare_counts(pixel_phase_counts(measured.pairs, sizes), char, baseline)
    for size, row in counts.items():
        target = [measured.pairs[pair]["pixel_phase"][size] for pair in row["target_overlap_pairs"]]
        row["target_worst_fraction"] = max((item["worst_overlap_fraction"] for item in target), default=0.0)
        row["target_max_overlap_px"] = max((item["max_overlap_px"] for item in target), default=0)
    return {
        "sizes": counts, "missing_letters": "".join(measured.missing),
        "contexts": {
            template: compare_counts(report["pixel_phase"], char, reference["contexts"][template] if reference else None)
            for template, report in measured.pair_contexts.items()
        },
    }


def comparison_row(label, field, sample, size, result):
    pairs = [f"<bdi>{html.escape(pair)}</bdi>" for pair in result["target_overlap_pairs"]]
    examples = ", ".join(pairs[:6])
    if len(pairs) > 6:
        rest = ", ".join(pairs[6:])
        examples = (f'<details class="pairs"><summary>{examples} · ещё {len(pairs)-6}</summary>'
                    f'{rest}</details>')
    severity = ""
    if "target_worst_fraction" in result and result["target_overlap_pairs"]:
        fraction = f'{100 * result["target_worst_fraction"]:.3g}'.replace(".", ",")
        severity = f'<br><small>До {fraction}% сдвигов · общие пиксели {result["target_max_overlap_px"]}</small>'
    return (f'<tr><td>{label}</td><td>{field}</td><td>{sample}</td><td>{size} px</td>'
            f'<td>{len(result["overlap_pairs"])} из {result["measured_pairs"]}</td>'
            f'<td>{len(result["introduced_pairs"])}</td><td>{len(result["resolved_pairs"])}</td>'
            f'<td>{examples}{severity}</td></tr>')


def comparison_table(groups):
    rows = "".join(row for group in groups.values() for row in group)
    return f"""<div class="scroll"><table><thead><tr><th>Правка</th><th>Поле</th><th>Набор</th><th>Кегль</th>
<th>Пар с наложением</th><th>Новых</th><th>Устранено</th><th>Пары с этой буквой</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def side_effects(current, original, char, side, targets, sizes):
    offset = 0 if side == "right" else 1
    neighbors = sorted(pair for pair in current if pair[offset] == char and pair not in targets and pair in original)
    results = {}
    for size in sizes:
        target_gaps = {}
        for pair in sorted(targets & current.keys() & original.keys()):
            before, after = (entries[pair]["sizes"].get(size) for entries in (original, current))
            if before is not None and after is not None:
                target_gaps[pair] = {"before_px": before["lower_quartile_px"], "after_px": after["lower_quartile_px"]}
        compared, widened = [], []
        resolved = 0
        for pair in neighbors:
            old, new = original[pair], current[pair]
            old_phase, new_phase = old.get("pixel_phase", {}).get(size), new.get("pixel_phase", {}).get(size)
            if old_phase and new_phase and old_phase["max_overlap_px"] and not new_phase["max_overlap_px"]:
                resolved += 1
            if not old_phase or not new_phase or old_phase["max_overlap_px"] or new_phase["max_overlap_px"]:
                continue
            before, after = old["sizes"].get(size), new["sizes"].get(size)
            if before is None or after is None:
                continue
            delta = after["lower_quartile_px"] - before["lower_quartile_px"]
            compared.append(delta)
            if delta > 0:
                widened.append({"pair": pair, "word": after["word_at_minimum"], "delta_px": delta})
        widened.sort(key=lambda item: (-item["delta_px"], item["pair"]))
        results[size] = {"target_gaps": target_gaps, "other_clear_pairs": len(compared), "widened": widened,
                         "median_clear_change_px": median(compared) if compared else None,
                         "other_resolved_overlaps": resolved}
    return results


def effects_table(records):
    rows = []
    for record in records:
        if record["kind"] == "baseline":
            continue
        for sample, results in record["samples"].items():
            description = "Пары" if sample == "pairs" else "Текст"
            for size, data in results["sizes"].items():
                effect = data["side_effects"]
                gaps = ", ".join(f'<bdi>{html.escape(pair)}</bdi> {values["before_px"]:g} → {values["after_px"]:g} px'
                                 for pair, values in effect["target_gaps"].items())
                median_px = effect["median_clear_change_px"]
                median_text = f"{median_px:+g} px" if median_px is not None else "—"
                examples = ", ".join(f'<bdi>{html.escape(row["pair"])}</bdi> +{row["delta_px"]:g} px'
                                     for row in effect["widened"][:4])
                rows.append(f'<tr><td>{record["label"]}</td><td>{description}</td><td>{size} px</td><td>{gaps or "—"}</td>'
                            f'<td>{effect["other_resolved_overlaps"]}</td><td>{len(effect["widened"])} '
                            f'из {effect["other_clear_pairs"]}</td><td>{median_text}</td><td>{examples}</td></tr>')
    return ('<h2>Что изменилось на выбранной стороне</h2><div class="scroll"><table><thead>'
            '<tr><th>Правка</th><th>Набор</th><th>Кегль</th><th>Просвет выбранных пар</th>'
            '<th>Устранено наложений у других соседей</th>'
            '<th>Пар без наложений стало шире</th><th>Медиана изменения среди пар без наложений</th>'
            f'<th>Примеры</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def measure_word_gaps(measured, char, side, sizes):
    offset = 0 if side == "right" else 1

    @lru_cache(maxsize=8192)
    def gap(left, right, size):
        return mean_phase_gap(left, right, lambda gid: measured.glyph_masks[size, gid], size, measured.units)

    values = {}
    for (word, index), boundary in measured.boundaries.items():
        rtl = boundary.shape and boundary.shape["direction"] == "rtl"
        letters = boundary.pair[::-1] if rtl else boundary.pair
        if letters[offset] != char:
            continue
        left, right = relative_placements(boundary.left, boundary.right)
        for size in sizes:
            value = gap(left, right, size)
            if value is not None:
                values[word, index, boundary.end, boundary.pair, size] = value
    return values


def compare_word_gaps(before, after, sizes):
    by_size = {size: [] for size in sizes}
    cases = []
    for (word, index, end, pair, size), current in after.items():
        previous = before.get((word, index, end, pair, size))
        if previous is None:
            continue
        change = round(current - previous, 3)
        by_size[size].append((previous, current, change))
        if change:
            cases.append({"word": word, "pair": pair, "pair_index": index, "size_px": size,
                          "before_px": round(previous, 3), "after_px": round(current, 3), "change_px": change})
    stats = {}
    for size, rows in by_size.items():
        result = {"compared": len(rows), "widened": sum(delta > 0 for _, _, delta in rows),
                  "narrowed": sum(delta < 0 for _, _, delta in rows)}
        if rows:
            result.update({name: round(median(row[column] for row in rows), 3)
                           for column, name in enumerate(("median_before_px", "median_after_px", "median_change_px"))})
        stats[size] = result
    comparable_sizes = [size for size, result in stats.items() if result["compared"]]
    review_size = min(comparable_sizes or sizes, key=lambda size: (abs(size - 64), -size))
    cases.sort(key=lambda row: (row["size_px"] != review_size, -abs(row["change_px"]), -row["after_px"],
                                row["size_px"], row["word"], row["pair_index"]))
    return {"review_size_px": review_size, "sizes": stats, "cases": cases}


def compare_words(before, after, sizes):
    raster = compare_word_contacts(before, after, sizes)
    phase = compare_phase_occurrences(before, after, sizes)
    contacts = [item for row in raster.values() for item in row["new_contacts"]]
    overlaps = [item for item in contacts if item["after"] == "overlap"]
    phase_counts = Counter()
    for row in phase["sizes"].values():
        phase_counts.update(row)
    summary = {
        "compared": phase_counts["compared"],
        "new_overlaps": len(overlaps),
        "new_shifted_overlaps": sum("common_shift_px" in item for item in overlaps),
        "new_edge_contacts": len(contacts) - len(overlaps),
        "new_phase_overlaps": phase_counts["introduced"],
        "worsened_phase_overlaps": phase_counts["increased"] + phase_counts["mixed"],
        "resolved_phase_overlaps": phase_counts["resolved"],
    }
    return {"summary": summary, "raster": raster, "phase": phase}


def gap_number(value, signed=False):
    if not round(value, 2):
        return "0"
    return format(value, "+.2f" if signed else ".2f").rstrip("0").rstrip(".").replace(".", ",")


def word_gap_table(gaps):
    cases = gaps["cases"]
    if not cases:
        return ""
    rows = []
    for case in cases[:16]:
        rows.append(f'<tr><td>{case["size_px"]} px</td><td><bdi>{html.escape(case["word"])}</bdi></td>'
                    f'<td><bdi>{html.escape(case["pair"])}</bdi> · {case["pair_index"]+1}</td>'
                    f'<td>{gap_number(case["before_px"])} → {gap_number(case["after_px"])} px</td>'
                    f'<td>{gap_number(case["change_px"], True)} px</td></tr>')
    notice = f'<p>Показано {len(rows)} из {len(cases)} изменений.</p>' if len(rows) < len(cases) else ""
    return ('<h3>Где изменились просветы</h3>' + notice + '<div class="scroll"><table><thead>'
            '<tr><th>Кегль</th><th>Слово</th><th>Пара и позиция</th><th>До и после</th><th>Разница</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def word_raster_table(changes, views):
    cases = [item for row in changes.values() for item in row["new_contacts"]]
    if not cases:
        return ""
    cases.sort(key=lambda item: (item["after"] != "overlap", item["size_px"], item["word"], item["pair_index"]))
    rows = []
    for item in cases[:24]:
        state = "Наложение" if item["after"] == "overlap" else "Касание"
        shift = item.get("common_shift_px")
        reason = "Изменение стыка"
        if shift is not None:
            dx, dy = shift
            movement = f"{dx:+.3g}" if not dy else f"{dx:+.3g}, {dy:+.3g}"
            reason = f"Общий сдвиг · {movement} px"
        phase = "Без изменений" if item["phase_unchanged"] else "Изменился"
        context = item["pair"], item["size_px"], item["word"], item["pair_index"]
        view = views.get(context)
        mask = f'<br>{contact_image(view.contact, view.view)}' if view else ""
        rows.append(f'<tr><td>{item["size_px"]} px</td><td><bdi>{html.escape(item["word"])}</bdi></td>'
                    f'<td><bdi>{html.escape(item["pair"])}</bdi> · {item["pair_index"]+1}</td>'
                    f'<td>{state} · {item["after_overlap_px"]} общ. px{mask}</td><td>{reason}</td><td>{phase}</td></tr>')
    notice = '<p>Красным отмечены общие пиксели.</p>' if views else ""
    if len(rows) < len(cases):
        notice += f'<p>Показано {len(rows)} из {len(cases)} контактов.</p>'
    return ('<h3>Контакты на фактической позиции</h3>' + notice + '<div class="scroll"><table><thead>'
            '<tr><th>Кегль</th><th>Слово</th><th>Пара и позиция</th><th>Контакт</th><th>Причина</th>'
            f'<th>Перебор сдвига</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def word_effects_panel(records, raster_views):
    rows, gap_rows, details = [], [], []
    columns = {
        "compared": "Проверено стыков",
        "new_overlaps": "Новых наложений",
        "new_shifted_overlaps": "Из них при общем сдвиге",
        "new_edge_contacts": "Новых касаний",
        "new_phase_overlaps": "Новых при переборе",
        "worsened_phase_overlaps": "Усиления и смешанные при переборе",
        "resolved_phase_overlaps": "Устранено при переборе",
    }
    for index, record in enumerate(records):
        changes = record["samples"].get("text", {}).get("word_changes")
        if changes is None:
            continue
        summary = changes["summary"]
        label = html.escape(record["label"])
        raster = word_raster_table(changes["raster"], raster_views.get(index, {}))
        gaps = word_gap_table(changes["gaps"])
        if raster or gaps or changes["phase"]["cases"]:
            phase = phase_changes_panel(changes["phase"], 12, ("variant0", f"variant{index}"))
            details.append(f'<details><summary>{label}</summary>'
                           f'<div id="word-effects-{index}">{raster}{gaps}{phase}</div></details>')
            label = f'<a href="#word-effects-{index}">{label}</a>'
        counts = "".join(f"<td>{summary[key]}</td>" for key in columns)
        rows.append(f"<tr><td>{label}</td>{counts}</tr>")
        gap = summary["gap_at_review_size"]
        if gap["compared"]:
            gap_rows.append(f'<tr><td>{label}</td><td>{gap["size_px"]} px</td><td>{gap["compared"]}</td>'
                            f'<td>{gap["widened"]}</td><td>{gap["narrowed"]}</td>'
                            f'<td>{gap_number(gap["median_before_px"])} → {gap_number(gap["median_after_px"])} px</td>'
                            f'<td>{gap_number(gap["median_change_px"], True)} px</td></tr>')
    if not rows:
        return ""
    headers = "".join(f"<th>{label}</th>" for label in columns.values())
    gap_summary = ('<h2>Просветы на выбранной стороне в словах</h2>'
                   '<p>Нижний квартиль просвета усреднён по горизонтальным сдвигам. '
                   '<a href="#specimens">Сравнить слова</a></p>'
                   '<div class="scroll"><table><thead><tr><th>Правка</th><th>Кегль</th><th>Стыков</th>'
                   '<th>Стало шире</th><th>Стало уже</th>'
                   '<th>Медиана до и после</th><th>Медиана изменения</th></tr></thead>'
                   f'<tbody>{"".join(gap_rows)}</tbody></table></div>') if gap_rows else ""
    return ('<h2>Побочные контакты в словах</h2><p>Счётчики учитывают слово, позицию и кегль. '
            'Общий сдвиг сохраняет расстояние между буквами пары.</p>'
            f'<div class="scroll"><table><thead><tr><th>Правка</th>{headers}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>{gap_summary}{"".join(details)}')


def make_report(char, side, variants, lines, faces, palettes, sizes, report, alternatives, raster_views):
    fonts = []
    rows, context_rows = defaultdict(list), defaultdict(list)
    for variant, record in zip(variants, report["variants"]):
        label = record["label"]
        fonts.append((label, variant.path))
        for kind, specimen in record["samples"].items():
            description = "Пары" if kind == "pairs" else "Текст"
            for size, result in specimen["sizes"].items():
                rows[kind, size].append(comparison_row(label, variant.metrics[side], description, size, result))
            for template, by_size in specimen["contexts"].items():
                context = "Отдельные пары" if template == "{pair}" else html.escape(template.replace("{pair}", "…"))
                for size, result in by_size.items():
                    context_rows[template, size].append(comparison_row(label, variant.metrics[side], context, size, result))
    heading = f'{html.escape(char)} · {"левое" if side == "left" else "правое"} поле'
    details = (f'<details><summary>По окружениям</summary>{comparison_table(context_rows)}</details>'
               if context_rows else "")
    body = ("<p>Наложения проверены при всех горизонтальных сдвигах в пределах одного пикселя.</p>"
            f"{comparison_table(rows)}{details}")
    if alternatives:
        pairs = html.escape(", ".join(alternatives))
        body = (f'<p>Кернинг испытан для {pairs}. <a href="#specimens">Сравнить слова</a></p>'
                f'{effects_table(report["variants"])}{body}')
    body = word_effects_panel(report["variants"], raster_views) + body
    return specimen_page(heading, body, fonts, faces, palettes, [{} for _ in fonts], lines, sizes)


def compare_variants(output, char, side, variants, specimens, sizes, lines, palette, svg_mode, alternatives):
    fonts = [(index, variant.path) for index, variant in enumerate(variants)]
    faces = {index: hb.Face(path.read_bytes()) for index, path in fonts}
    palettes, svg_sources = raster_inputs(fonts, faces, palette, svg_mode)
    records = []
    baseline = {}
    raster_views = {}
    text_baseline = None
    baseline_gaps = {}
    for index, variant in enumerate(variants):
        samples = {}
        for label, (words, specimen) in specimens.items():
            measured = measure(variant.path, faces[index], words, sizes, {}, palettes.get(index), svg_sources.get(index),
                               svg_mode == "prefer", compare_contacts=label == "text", specimen=specimen, pixel_phase=True)
            sample = summarize(measured, sizes, char, records[0]["samples"][label] if records else None)
            if label == "text":
                gaps = measure_word_gaps(measured, char, side, sizes)
                if text_baseline is None:
                    text_baseline = measured
                    baseline_gaps = gaps
                else:
                    changes = compare_words(text_baseline, measured, sizes)
                    gap_changes = compare_word_gaps(baseline_gaps, gaps, sizes)
                    review_size = gap_changes["review_size_px"]
                    changes["gaps"] = gap_changes
                    changes["summary"]["gap_at_review_size"] = {"size_px": review_size, **gap_changes["sizes"][review_size]}
                    sample["word_changes"] = changes
                    contexts = [(item["pair"], size, item["word"], item["pair_index"])
                                for size, data in changes["raster"].items() for item in data["new_contacts"]
                                if item["after"] == "overlap"]
                    raster_views[index] = {key: measured.contact_states[key] for key in contexts}
            if alternatives:
                old = baseline.setdefault(label, measured.pairs)
                for size, effect in side_effects(measured.pairs, old, char, side, set(alternatives), sizes).items():
                    sample["sizes"][size]["side_effects"] = effect
            samples[label] = sample
        label = "Исходное" if variant.kind == "baseline" else f"{variant.delta:+d} ед."
        if alternatives and variant.kind != "baseline":
            label = f'{"Поле" if variant.kind == "bearing" else "Кернинг"} {label}'
        record = {"kind": variant.kind, "label": label, "delta": variant.delta,
                  "metrics": variant.metrics, "samples": samples}
        if variant.rules is not None:
            record["kerning_rules"] = variant.rules
        records.append(record)
    if not lines:
        baseline = records[0]["samples"]["pairs"]["sizes"]
        lines = list(dict.fromkeys(pair for row in baseline.values() for pair in row["target_overlap_pairs"]))[:6]
        lines = lines or [char * 2]
    report = {"glyph": char, "side": side, "variants": records}
    if alternatives:
        report["compared_pairs"] = alternatives
    content = make_report(char, side, variants, lines, faces, palettes, sizes, report, alternatives, raster_views)
    companion = save_trial_report(output, content, report)
    print(json.dumps({"html": str(output), "report": str(companion),
                      "glyph": char, "side": side, "variants": [
                          {"kind": row["kind"], "delta": row["delta"], "field": row["metrics"][side],
                           **({"word_changes": row["samples"]["text"]["word_changes"]["summary"]}
                              if "word_changes" in row["samples"].get("text", {}) else {}),
                           "samples": {
                               label: {size: {"target_overlap_pairs": len(data["target_overlap_pairs"]),
                                              "target_worst_fraction": data["target_worst_fraction"],
                                              "introduced_pairs": len(data["introduced_pairs"]),
                                              "resolved_pairs": len(data["resolved_pairs"]),
                                              **({"other_resolved_overlaps": data["side_effects"]["other_resolved_overlaps"],
                                                  "other_clear_widened": len(data["side_effects"]["widened"]),
                                                  "target_gaps": data["side_effects"]["target_gaps"]}
                                                 if "side_effects" in data else {})}
                                       for size, data in sample["sizes"].items()}
                               for label, sample in row["samples"].items()
                           }}
                          for row in records
                      ]}, ensure_ascii=False))
