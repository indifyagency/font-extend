"""Compare mark placements shaped from rebuilt fonts."""

import html
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import uharfbuzz as hb

from font_extend.proof.mark_contacts import contact_key, word_contacts, word_mark_targets
from font_extend.opentype.mark_positions import has_composed_mark, shape_mark
from font_extend.proof.spacing_proof import raster_inputs
from font_extend.proof.trial_preview import save_trial_report, specimen_page
from font_extend.opentype.variable_glyphs import optical_location


def mark_recipe(positions, defaults):
    recipe = {}
    for base, marks in positions.items():
        entries = recipe[chr(base)] = {}
        for mark, placements in marks.items():
            point = placements[0][1]
            masters = [{"location": {tag: value for tag, value in location.items() if value != defaults[tag]},
                        "position": other} for location, other in placements[1:]]
            entries[f"U+{mark:04X}"] = {"default": point, "masters": masters} if masters else point
    return recipe


def mark_measurement(font, base, mark, size):
    shaped = shape_mark(font, base, mark)
    separate = shaped is None and has_composed_mark(font, base, mark)
    if separate:
        shaped = shape_mark(font, base, mark, separate=True)
    if shaped is None:
        raise ValueError(f"{chr(base) + chr(mark)}: the font did not shape a separate base and mark.")
    if any(shaped.advance):
        raise ValueError(f"{chr(base) + chr(mark)}: the shaped mark must have zero advance.")
    result = {"position": shaped.position, "advance": shaped.advance, "forced_separation": separate}
    letter = font.get_glyph_extents(shaped.base_id)
    sign = font.get_glyph_extents(shaped.mark_id)
    if letter is not None and sign is not None and letter.height and sign.height:
        x, y = shaped.position
        scale = size / font.face.upem
        gap = max(y + sign.y_bearing + sign.height - letter.y_bearing,
                  letter.y_bearing + letter.height - (y + sign.y_bearing))
        centre = x + sign.x_bearing + sign.width / 2 - (letter.x_bearing + letter.width / 2)
        result.update(vertical_bounds_gap_px=round(gap * scale, 2),
                      horizontal_bounds_center_delta_px=round(centre * scale, 2))
    return result


def mark_table(records):
    def pixels(value):
        return "—" if value is None else f"{value:g} px"

    rows = []
    for record in records:
        label = html.escape(record["label"])
        for size, data in record["sizes"].items():
            heading = f"{size} px"
            for cluster, sample in data["marks"].items():
                x, y = sample["position"]
                gap = pixels(sample.get("vertical_bounds_gap_px"))
                centre = pixels(sample.get("horizontal_bounds_center_delta_px"))
                note = "Знак отделён для проверки" if sample["forced_separation"] else ""
                rows.append(f"<tr><td>{label}</td><td>{heading}</td><td>{html.escape(cluster)}</td>"
                            f"<td>{x}, {y}</td><td>{gap}</td><td>{centre}</td><td>{note}</td></tr>")
    return ('<details><summary>Координаты знаков</summary><p>Просвет измерен между границами рисунков по вертикали. '
            'Отрицательное значение означает, что эти границы пересекаются по высоте.</p>'
            '<div class="scroll"><table><thead><tr><th>Вариант</th><th>Кегль</th><th>Буква со знаком</th>'
            '<th>x, y в единицах шрифта</th><th>Просвет</th><th>Сдвиг центра знака</th><th>Набор</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details>')


def word_contact_table(records, pictures):
    summary, examples, skipped = [], [], []
    relations = {"base_cluster": "Своя буква и её знаки", "left": "Слева", "right": "Справа"}
    reasons = {"precomposed": "Готовая буква", "shared_cluster": "Общий глиф с другой буквой",
               "unavailable_run": "Неподдерживаемое направление", "missing_glyph": "Есть пропущенные глифы",
               "repeated_mark": "Знак повторяется", "mark_not_separate": "Знак не найден отдельно",
               "no_mark_ink": "У знака нет видимых пикселей"}
    for index, record in enumerate(records):
        label = html.escape(record["label"])
        for size, data in record["sizes"].items():
            scan = data["word_contacts"]
            summary.append(f'<tr><td>{label}</td><td>{size} px</td><td>{scan["measured_marks"]}</td>'
                           f'<td>{scan["neighbor_overlaps"]}</td><td>{scan["base_cluster_overlaps"]}</td>'
                           f'<td>{scan["new_neighbor_overlaps"]}</td><td>{scan["resolved_neighbor_overlaps"]}</td>'
                           f'<td>{len(scan["unmeasured"])}</td></tr>')
            ordered = sorted(scan["contacts"], key=lambda item: (-item["max_overlap_px"], -item["edge_px"]))
            for hit in ordered[:12]:
                word = hit["word"]
                start, end = hit["letter_index"], hit["letter_end"]
                fragment = (f'{html.escape(word[:start])}<b>{html.escape(word[start:end])}</b>'
                            f'{html.escape(word[end:])}')
                target = html.escape(hit["target"])
                other = html.escape(hit["other"])
                relation = relations[hit["relation"]]
                if hit.get("introduced"):
                    relation += " · новое"
                percentage = f'{100 * hit["overlap_fraction"]:.1f}%'
                picture = pictures.get((index, size, contact_key(hit)), "")
                examples.append(f'<tr><td>{label}</td><td>{size} px</td><td>{fragment}</td><td>{target}</td>'
                                f'<td>{other} · {relation}</td><td>{hit["max_overlap_px"]} / {hit["edge_px"]}</td>'
                                f'<td>{percentage}</td><td>{picture}</td></tr>')
            for item in scan["unmeasured"][:12]:
                skipped.append(f'<tr><td>{label}</td><td>{size} px</td><td>{html.escape(item["word"])}</td>'
                               f'<td>{html.escape(item["target"])}</td><td>{reasons[item["reason"]]}</td></tr>')
    result = ('<details><summary>Контакты знаков в словах</summary>'
              '<p>Соседние буквы и сам знак растеризуются в реальных позициях слова. Наложения считаются '
              'с учётом горизонтального сдвига в пределах пикселя.</p>'
              '<div class="scroll"><table><thead><tr><th>Вариант</th><th>Кегль</th><th>Знаков измерено</th>'
              '<th>Наложения на соседей</th><th>Наложения на свою букву</th><th>Новых у соседей</th>'
              f'<th>Устранено у соседей</th><th>Пропущено</th></tr></thead><tbody>{"".join(summary)}</tbody></table></div>')
    if examples:
        result += ('<h3>Контакты в словах</h3><p>Синий цвет показывает знак, зелёный — другой контур, '
                   'красный — зону контакта.</p><div class="scroll"><table><thead><tr>'
                   '<th>Вариант</th><th>Кегль</th><th>Слово</th><th>Знак</th><th>Сосед</th>'
                   '<th>Макс. общих пикселей / смежные без сдвига</th><th>Доля сдвига с наложением</th>'
                   f'<th>Фрагмент</th></tr></thead><tbody>{"".join(examples)}</tbody></table></div>')
    if skipped:
        result += ('<h3>Пропущенные знаки</h3><div class="scroll"><table><thead><tr>'
                   '<th>Вариант</th><th>Кегль</th><th>Слово</th><th>Знак</th><th>Причина</th>'
                   f'</tr></thead><tbody>{"".join(skipped)}</tbody></table></div>')
    return result + '</details>'


def suggestion_note(suggestion):
    states = {
        "improved": "Подобран вариант, который уменьшает наложения на измеренных словах.",
        "unchanged": "На измеренных словах исходное положение свободно от наложений.",
        "unmeasured": "В образце не удалось измерить ни одного отдельного знака.",
        "no_safe_shift": "В пределах поиска не найдено улучшения, прошедшего проверки.",
    }
    note = states[suggestion["status"]]
    parts = [f'<p>{note}</p>']
    for key, label in (("training", "Слова для подбора"), ("holdout", "Контрольные слова")):
        if key in suggestion:
            data = suggestion[key]
            before, after = data["before"]["overlaps"], data["after"]["overlaps"]
            parts.append(f'<p>{label} · наложений {before} → {after}</p>')
    return "".join(parts)


def compare_marks(output, variants, targets, lines, sizes, location, optics, palette, recipe_paths, suggestion=None):
    fonts = [(index, path) for index, (_, path, _) in enumerate(variants)]
    faces = {index: hb.Face(path.read_bytes()) for index, path in fonts}
    palettes, svg_sources = raster_inputs(fonts, faces, palette, "auto")
    target_text = {(base, mark): chr(base) + chr(mark) for base, mark in targets}
    words = word_mark_targets(lines, targets)
    baselines, pictures = {}, {}
    separated = set()
    records = []
    for index, (label, path, recipe) in enumerate(variants):
        font = hb.Font(faces[index])
        record = {"label": label, "mark_positions": recipe, "sizes": {}}
        if recipe_paths:
            record["recipe"] = str(recipe_paths[index])
        for size in sizes:
            coords = optical_location(location, optics, size)
            font.set_variations(coords)
            marks = {}
            for base, mark in targets:
                try:
                    sample = mark_measurement(font, base, mark, size)
                except ValueError as error:
                    raise ValueError(f"{label} at {size} px, axes {coords}: {error}") from error
                marks[target_text[base, mark]] = sample
                if sample["forced_separation"]:
                    separated.add((base, mark))
            entry = {"location": coords, "marks": marks}
            if lines:
                scan, tested, views = word_contacts(path, font, words, size, coords,
                                                     palettes.get(index), svg_sources.get(index))
                overlaps = {contact_key(item) for item in scan["contacts"]
                            if item["relation"] != "base_cluster" and item["max_overlap_px"]}
                baseline, previously_tested = baselines.setdefault(size, (overlaps, tested))
                introduced = (overlaps - baseline) & previously_tested
                scan["new_neighbor_overlaps"] = len(introduced)
                scan["resolved_neighbor_overlaps"] = len((baseline - overlaps) & tested)
                for item in scan["contacts"]:
                    if contact_key(item) in introduced:
                        item["introduced"] = True
                entry["word_contacts"] = scan
                pictures.update({(index, size, key): view for key, view in views.items()})
            record["sizes"][size] = entry
        records.append(record)
    samples = list(dict.fromkeys([*target_text.values(), *lines,
                                  *(chr(base) + "\u034f" + chr(mark) for base, mark in targets
                                    if (base, mark) in separated)]))
    body = '<p><a href="#specimens">Сравнить слова</a></p>' + mark_table(records)
    if suggestion is not None:
        body = suggestion_note(suggestion) + body
    if lines:
        body += word_contact_table(records, pictures)
    if separated:
        body += "<p>Если в обычном тексте выбрана готовая буква, её знак показан отдельно в дополнительной строке.</p>"
    report = {"targets": list(target_text.values()), "texts": samples, "variants": records}
    if suggestion is not None:
        report["suggestion"] = suggestion
    if optics:
        report["optical_size"] = True
    content = specimen_page("Варианты положения знаков", body,
                            [(label, path) for label, path, _ in variants], faces, palettes,
                            [location] * len(variants), samples, sizes, optics=optics)
    if recipe_paths:
        directory = recipe_paths[0].parent
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=directory) as work:
            for path, (_, _, recipe) in zip(recipe_paths, variants, strict=True):
                (Path(work) / path.name).write_text(json.dumps(recipe, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8")
            companion = save_trial_report(output, content, report)
            for path in recipe_paths:
                (Path(work) / path.name).replace(path)
    else:
        companion = save_trial_report(output, content, report)
    summary = {"html": str(output), "report": str(companion), "targets": report["targets"], "variants": []}
    if suggestion is not None:
        summary["suggestion"] = suggestion
    for record in records:
        variant = {key: value for key, value in record.items() if key not in {"mark_positions", "sizes"}}
        variant["sizes"] = {}
        for size, data in record["sizes"].items():
            variant["sizes"][size] = dict(data)
            if "word_contacts" in data:
                scan = data["word_contacts"]
                variant["sizes"][size]["word_contacts"] = {
                    key: value for key, value in scan.items() if key not in {"contacts", "unmeasured"}
                } | {"unmeasured": len(scan["unmeasured"])}
        summary["variants"].append(variant)
    if optics:
        summary["optical_size"] = True
    print(json.dumps(summary, ensure_ascii=False))
