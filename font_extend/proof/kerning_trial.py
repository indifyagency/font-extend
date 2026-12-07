"""Compare rebuilt kerning values in the same words and raster positions."""

import html
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import uharfbuzz as hb

from font_extend.opentype.variable_glyphs import optical_location
from font_extend.proof.spacing_proof import (
    compare_phase_occurrences, compare_word_contacts, input_lines, measure, raster_inputs, specimen_words,
)
from font_extend.proof.trial_preview import save_trial_report, specimen_page


CONTACT_TYPES = (("relative", "overlap"), ("relative", "edge_only"), ("shifted", "overlap"), ("shifted", "edge_only"))


def trial_inputs(args, pairs):
    sizes = list(dict.fromkeys(args.size or [16, 24, 48]))
    if not all(8 <= size <= 192 for size in sizes):
        raise ValueError("Use sizes between 8 and 192 px.")
    lines = input_lines(args) if args.text or args.text_file else []
    return sizes, list(dict.fromkeys([*pairs, *lines]))


def trial_measurements(measured, baseline, targets, sizes):
    contacts = compare_word_contacts(baseline, measured, sizes)
    results = {size: {"target": {}, **contacts[size], "new_phase_overlaps": []} for size in sizes}
    for pair, entry in measured.pairs.items():
        if pair in targets:
            for size, data in entry["sizes"].items():
                phase = entry["pixel_phase"].get(size, {})
                results[size]["target"][pair] = {
                    **data, "examples_measured": entry["count"],
                    "worst_overlap_fraction": phase.get("worst_overlap_fraction", 0.0),
                    "max_overlap_px": phase.get("max_overlap_px", 0),
                }
    if baseline:
        for case in compare_phase_occurrences(baseline, measured, sizes)["cases"]:
            if case["kind"] == "introduced":
                results[case["size_px"]]["new_phase_overlaps"].append({
                    "pair": case["pair"], "word": case["word"], "pair_index": case["pair_index"], **case["after"],
                })
    return results


def summarize_contacts(rows):
    counts = Counter(("shifted" if "common_shift_px" in row else "relative", row["after"]) for row in rows)
    return [counts[key] for key in CONTACT_TYPES]


def report_tables(records, pairs):
    metrics = {(size, pair): [] for size in records[0]["sizes"] for pair in pairs}
    contacts = {size: [] for size in records[0]["sizes"]}
    cases, phases = [], []
    for record in records:
        label = html.escape(record["label"])
        for size, row in record["sizes"].items():
            applied_by_pair = row["applied"] if "applied" in row else record["applied"]
            size_label = f'{size} px'
            if "location" in row:
                size_label += f' · opsz {row["location"]["opsz"]:g}'
            for pair, target in row["target"].items():
                amount = target["max_overlap_px"]
                word = html.escape(target["word_at_minimum"])
                applied = applied_by_pair[pair]
                metrics[size, pair].append(f'<tr><td>{label}</td><td>{size_label}</td><td>{html.escape(pair)}</td>'
                                           f'<td>{format(applied, "+d") if applied else "0"} ед.</td>'
                                           f'<td>{target["minimum_px"]:g} px · <bdi>{word}</bdi></td>'
                                           f'<td>{target["lower_quartile_px"]:g} px</td><td>{amount}</td></tr>')
            columns = "".join(f"<td>{count}</td>" for count in summarize_contacts(row["new_contacts"]))
            contacts[size].append(f'<tr><td>{label}</td><td>{size} px</td>{columns}'
                                  f'<td>{len(row["resolved_overlaps"])}</td>'
                                  f'<td>{len(row["new_phase_overlaps"])}</td></tr>')
            for item in row["new_contacts"]:
                reason = "Общий сдвиг" if "common_shift_px" in item else "Изменение стыка"
                state = "Наложение" if item["after"] == "overlap" else "Касание"
                cases.append(f'<tr><td>{label}</td><td>{size} px</td><td>{html.escape(item["pair"])}</td>'
                             f'<td><bdi>{html.escape(item["word"])}</bdi></td><td>{state}</td><td>{reason}</td></tr>')
            for item in row["new_phase_overlaps"]:
                share = f'{100 * item["overlap_fraction"]:.3g}'.replace(".", ",")
                phases.append(f'<tr><td>{label}</td><td>{size} px</td><td>{html.escape(item["pair"])}</td>'
                              f'<td><bdi>{html.escape(item["word"])}</bdi></td>'
                              f'<td>{share}%</td><td>{item["overlap_px"]}</td></tr>')
    summaries = (
        '<h2>Проверяемые пары</h2><div class="scroll"><table><thead><tr><th>Правка</th><th>Кегль</th><th>Пара</th>'
        '<th>Кернинг</th><th>Мин. просвет</th><th>Просвет по нижнему квартилю</th>'
        '<th>Макс. общих пикселей при сдвиге</th></tr></thead>'
        f'<tbody>{"".join(row for group in metrics.values() for row in group)}</tbody></table></div>'
        '<h2 id="contacts">Новые контакты в словах</h2>'
        '<p>Общий сдвиг меняет положение пары, сохраняя расстояние между её буквами.</p>'
        '<div class="scroll"><table><thead><tr><th>Правка</th><th>Кегль</th>'
        '<th>Наложения при изменении стыка</th><th>Касания при изменении стыка</th>'
        '<th>Наложения при общем сдвиге</th><th>Касания при общем сдвиге</th><th>Устранено наложений</th>'
        '<th>Новых наложений при переборе сдвига</th></tr></thead>'
        f'<tbody>{"".join(row for group in contacts.values() for row in group)}</tbody></table></div>'
    )
    position_cases = ('<details><summary>Слова с новыми контактами</summary><div class="scroll"><table>'
                      '<thead><tr><th>Правка</th><th>Кегль</th><th>Пара</th><th>Слово</th><th>Контакт</th>'
                      f'<th>Причина</th></tr></thead><tbody>{"".join(cases)}</tbody></table></div></details>') if cases else ""
    phase_cases = ('<details><summary>Новые наложения при переборе сдвига</summary><div class="scroll"><table>'
                   '<thead><tr><th>Правка</th><th>Кегль</th><th>Пара</th><th>Слово</th><th>Доля сдвигов</th>'
                   f'<th>Общие пиксели</th></tr></thead><tbody>{"".join(phases)}</tbody></table></div></details>') if phases else ""
    return summaries + position_cases + phase_cases


def preview_lines(lines, records, pairs):
    examples = []
    for record in records:
        for size in record["sizes"].values():
            examples.extend(item["word"] for item in (*size["new_contacts"], *size["new_phase_overlaps"]))
    words = list(dict.fromkeys(specimen_words(lines)))
    for pair in pairs:
        example = next((word for word in words if word != pair and pair in word), None)
        if example:
            examples.append(example)
    focused = [word for word in dict.fromkeys(examples) if word not in lines][:6]
    return list(dict.fromkeys([*pairs, *focused, *lines]))


def compare_variants(output, pairs, variants, sizes, lines, palette, svg_mode, kerned_advance, recipe_paths,
                     location, optics):
    fonts = [(index, path) for index, (_, path, _) in enumerate(variants)]
    faces = {index: hb.Face(path.read_bytes()) for index, path in fonts}
    palettes, svg_sources = raster_inputs(fonts, faces, palette, svg_mode)
    words = Counter(specimen_words(lines))
    records = []
    baselines = {}
    samples = [([size], optical_location(location, optics, size)) for size in sizes] if optics else [(sizes, location)]
    for index, (delta, path, rules) in enumerate(variants):
        sizes_report = {}
        face = hb.Font(faces[index])
        missing_letters = set()
        for sample_sizes, coordinates in samples:
            measured = measure(path, faces[index], words, sample_sizes, coordinates, palettes.get(index),
                               svg_sources.get(index), svg_mode == "prefer", compare_contacts=True, pixel_phase=True)
            sample = sample_sizes[0]
            measurements = trial_measurements(measured, baselines.get(sample), pairs, sample_sizes)
            if index == 0:
                baselines[sample] = measured
            missing_letters.update(measured.missing)
            face.set_variations(coordinates)
            applied = {pair: kerned_advance(face, pair) for pair in pairs}
            if optics:
                measurements[sample].update(location=coordinates, applied=applied)
            sizes_report.update(measurements)
        missing = set(pairs) - set().union(*(row["target"] for row in sizes_report.values()))
        if missing:
            raise ValueError(f'These pairs have no measurable gap in the tested samples: {", ".join(sorted(missing))}.')
        label = "Исходное" if delta == 0 else f"{delta:+d} ед."
        record = {"label": label, "delta": delta, "rules": rules,
                  "missing_letters": "".join(sorted(missing_letters)), "sizes": sizes_report}
        if not optics:
            record.update(location=location, applied=applied)
        if delta in recipe_paths:
            record["recipe"] = str(recipe_paths[delta])
        records.append(record)
    report = {"pairs": pairs, "variants": records}
    heading = html.escape(", ".join(pairs) + " · варианты кернинга")
    navigation = '<p><a href="#contacts">Новые контакты</a> · <a href="#specimens">Сравнить слова</a></p>'
    if optics:
        report["optical_size"] = True
        navigation += '<p>Оптический размер · opsz следует за кеглем в пределах диапазона шрифта.</p>'
    content = specimen_page(heading, navigation + report_tables(records, pairs),
                            [(row["label"], path) for row, (_, path, _) in zip(records, variants)],
                            faces, palettes, [location] * len(variants), preview_lines(lines, records, pairs),
                            sizes, optics=optics)
    if recipe_paths:
        directory = next(iter(recipe_paths.values())).parent
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=directory) as work:
            for record in records:
                path = Path(work) / recipe_paths[record["delta"]].name
                path.write_text(json.dumps(record["rules"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            companion = save_trial_report(output, content, report)
            for path in recipe_paths.values():
                (Path(work) / path.name).replace(path)
    else:
        companion = save_trial_report(output, content, report)
    summary = {"html": str(output), "report": str(companion), "pairs": pairs, "variants": []}
    if optics:
        summary["optical_size"] = True
    for row in records:
        by_size = {size: {
            "target_gaps_px": {pair: metric["lower_quartile_px"] for pair, metric in data["target"].items()},
            "new_overlaps": sum(item["after"] == "overlap" for item in data["new_contacts"]),
            "new_shifted_overlaps": sum(item["after"] == "overlap" and "common_shift_px" in item
                                        for item in data["new_contacts"]),
            "new_edge_contacts": sum(item["after"] == "edge_only" for item in data["new_contacts"]),
            "new_phase_overlaps": len(data["new_phase_overlaps"]),
        } for size, data in row["sizes"].items()}
        variant = {"delta": row["delta"], "recipe": row.get("recipe"), "sizes": by_size}
        if optics:
            for size, data in row["sizes"].items():
                by_size[size].update(location=data["location"], applied=data["applied"])
        else:
            variant["applied"] = row["applied"]
        summary["variants"].append(variant)
    print(json.dumps(summary, ensure_ascii=False))
