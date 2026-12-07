"""Compare outlines and text from actual builds of one new glyph."""

import html
import json
from collections import Counter

import uharfbuzz as hb

from font_extend.proof.aperture_preview import aperture_diagrams_html
from font_extend.proof.bearing_trial import summarize
from font_extend.proof.spacing_proof import input_lines, measure, raster_inputs, specimen_words
from font_extend.proof.trial_preview import save_trial_report, specimen_page


def specimen_inputs(args, char):
    sizes = list(dict.fromkeys(args.size or [16, 24, 48]))
    if not all(8 <= size <= 192 for size in sizes):
        raise ValueError("Use sizes between 8 and 192 px.")
    lines = input_lines(args) if args.text or args.text_file else []
    return sizes, list(dict.fromkeys([char, *lines]))


def active_glyph(face, char, location):
    face.set_variations(location)
    buffer = hb.Buffer()
    buffer.add_str(char)
    buffer.guess_segment_properties()
    hb.shape(face, buffer)
    if len(buffer.glyph_infos) != 1:
        raise ValueError(f"{char}: the drawing trial expects one shaped glyph with axis alternates enabled.")
    return buffer.glyph_infos[0].codepoint


def numbers(values):
    return ", ".join(f"{value:.2f}".rstrip("0").rstrip(".") for value in values) if values else "—"


def outline_table(records):
    rows = []
    for row in records:
        glyph = row["outline"]
        counters = ", ".join(f"{size} px — {count}" for size, count in glyph["closed_counters"].items())
        rows.append(f'<tr><td>{html.escape(row["label"])}</td><td>{numbers([glyph["width"]])}</td>'
                    f'<td>{numbers([glyph["left"], glyph["right"]]) if glyph["bounds"] else "—"}</td>'
                    f'<td>{numbers(glyph["bounds"])}</td><td>{counters}</td></tr>')
    return ("<h2>Контур</h2><div class=\"scroll\"><table><thead><tr><th>Вариант</th><th>Шаг</th>"
            "<th>Поля слева и справа</th><th>Границы Xmin, Ymin, Xmax, Ymax</th>"
            "<th>Замкнутые просветы контура</th></tr></thead>"
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def section_table(records):
    rows = []
    for row in records:
        for section in row["outline"].get("sections", ()):
            rows.append(f'<tr><td>{html.escape(row["label"])}</td>'
                        f'<td>{section["axis"].upper()}={numbers([section["at"]])}</td>'
                        f'<td>{numbers(section["widths"])}</td><td>{numbers(section["gaps"])}</td></tr>')
    if not rows:
        return ""
    return ('<details><summary>Сечения контура</summary><div class="scroll"><table><thead>'
            '<tr><th>Вариант</th><th>Сечение</th><th>Толщины</th><th>Просветы</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details>')


def height_table(records, zones):
    labels = {"body": "строчные", "capital": "прописные", "ascender": "верхний вынос",
              "baseline": "у базовой линии", "descender": "нижний вынос"}
    statuses = {"aligned": "В пределах допуска", "alternate": "Другой вариант высоты. Сравни в словах.",
                "review": "Вне диапазона. Сверь в словах."}
    rows = []
    for row in records:
        for check in row["outline"]["shape_review"]:
            guides = []
            for name in (*check["expected"], *check["alternatives"]):
                if name in zones:
                    band = zones[name]
                    low, high = (numbers([band[key]]) for key in ("min", "max"))
                    interval = low if low == high else f"{low}–{high}"
                    margin = numbers([band["margin"]])
                    guides.append(f'{labels[name]} · {interval} (±{margin}) · <bdi>{" ".join(band["references"])}</bdi>')
            edge = "Верх" if check["edge"] == "top" else "Низ"
            rows.append(f'<tr><td>{html.escape(row["label"])}</td><td>{edge}</td>'
                        f'<td>{numbers([check["value"]])}</td><td>{"<br>".join(guides)}</td>'
                        f'<td>{statuses[check["status"]]}</td></tr>')
    if not rows:
        return ""
    return ('<h2>Высота относительно латиницы</h2><div class="scroll"><table><thead>'
            '<tr><th>Вариант</th><th>Край</th><th>Координата</th><th>Ориентиры</th><th>Подсказка</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def slant_table(records, references):
    rows = []
    for row in records:
        check = row["outline"].get("slant")
        if not check:
            continue
        reference = references[check["case"]]
        anchors = " ".join(reference["anchors"])
        message = "Сверь наклон в словах." if check["status"] == "review" else "В пределах допуска"
        rows.append(f'<tr><td>{html.escape(row["label"])}</td><td>{numbers([check["angle"]])}°</td>'
                    f'<td>{numbers([reference["angle"]])}° (±{numbers([reference["tolerance"]])}°)'
                    f' · <bdi>{anchors}</bdi></td><td>{message}</td></tr>')
    if not rows:
        return ""
    return ('<h2>Наклон левого штриха от вертикали</h2><div class="scroll"><table><thead>'
            '<tr><th>Вариант</th><th>Угол вправо</th><th>Ориентиры латиницы</th><th>Подсказка</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def thickness_table(records, references):
    rows = []
    for row in records:
        check = row["outline"].get("thickness")
        if not check:
            continue
        reference = references[check["reference"]]
        anchors = " ".join(reference["anchors"])
        if check["status"] == "aligned":
            message = "В пределах допуска"
        else:
            comparison = "Толще" if check["difference"] > 0 else "Тоньше"
            message = f"{comparison} ориентира. Сверь в словах."
        rows.append(f'<tr><td>{html.escape(row["label"])}</td><td>{numbers([check["thickness"]])}</td>'
                    f'<td>{numbers([reference["thickness"]])} (±{numbers([reference["tolerance"]])})'
                    f' · <bdi>{anchors}</bdi></td><td>{message}</td></tr>')
    if not rows:
        return ""
    return ('<h2>Толщина левого штриха</h2><div class="scroll"><table><thead>'
            '<tr><th>Вариант</th><th>Толщина в единицах шрифта</th><th>Ориентиры латиницы</th><th>Подсказка</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def counter_table(records, reference):
    examples = [(row["label"], row["outline"]["counter_geometry"])
                for row in records if "counter_geometry" in row["outline"]]
    if not examples:
        return ""
    if reference:
        examples.append((f'{reference["char"]} · латинский ориентир', reference["spaces"]))
    rows = []
    for label, spaces in examples:
        if not spaces:
            rows.append(f'<tr><td>{html.escape(label)}</td><td colspan="6">Нет замкнутых просветов</td></tr>')
        for space in spaces:
            rim = space["rim"]
            extent = f'{numbers([space["width"]])} × {numbers([space["height"]])}'
            rows.append(f'<tr><td>{html.escape(label)}</td><td>{space["number"]}</td><td>{extent}</td>'
                        f'<td>{numbers([space["area"]])}</td><td>{numbers(space["section_point"])}</td>'
                        f'<td>{numbers([rim["left"], rim["right"]])}</td>'
                        f'<td>{numbers([rim["top"], rim["bottom"]])}</td></tr>')
    return ('<h2>Геометрия замкнутых просветов</h2>'
            '<p>Размеры в единицах шрифта, площадь в квадратных единицах. На стыке сечение включает весь штрих'
            ' до следующего просвета.</p>'
            '<div class="scroll"><table><thead><tr><th>Вариант</th><th>Просвет</th><th>Ширина × высота</th><th>Площадь</th>'
            '<th>Точка сечения X, Y</th><th>Штрих слева и справа</th><th>Штрих сверху и снизу</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def aperture_panel(examples):
    if not examples:
        return ""
    rows = []
    for label, geometry, _ in examples:
        side = "слева" if geometry["side"] == "left" else "справа"
        for section in geometry["sections"]:
            gaps, widest = [], []
            for gap in section["gaps"]:
                size = numbers([gap["height"]])
                visible = " + ".join(numbers([run["height"]]) for run in gap["straight_entries"]) or "0"
                gaps.append(f'{visible} из {size}')
                best = gap["best_entry"]
                if best:
                    angle = best["angle_degrees"]
                    widest.append(f'{numbers([best["width"]])} · {angle:+d}°' if angle else
                                  f'{numbers([best["width"]])} · 0°')
                else:
                    widest.append("—")
            x = numbers([section["x"]])
            rows.append(f'<tr><td>{html.escape(label)}</td><td>{section["depth_percent"]}% {side}</td>'
                        f'<td>{x}</td><td>{"<br>".join(gaps) or "—"}</td>'
                        f'<td>{"<br>".join(widest) or "—"}</td></tr>')
        if not geometry["sections"]:
            rows.append(f'<tr><td>{html.escape(label)}</td><td colspan="4">Нет контура для замера</td></tr>')
    return ('<h2>Вход в открытые просветы</h2>'
            + aperture_diagrams_html(examples) +
            '<p>Просветы в каждом сечении перечислены сверху вниз. Ширина прохода измерена поперёк его направления.'
            ' Положительный угол ведёт вверх от края к сечению. Если прохода среди проверенных углов нет,'
            ' проверь рисунок. Он может открываться по кривой.</p>'
            '<div class="scroll"><table><thead><tr><th>Вариант</th><th>Глубина от края контура</th>'
            '<th>X в единицах шрифта</th><th>Вход по горизонтали из полной высоты</th>'
            '<th>Ширина и угол лучшего прохода</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def spacing_table(records):
    rows = []
    for row in records:
        for size, result in row["samples"]["sizes"].items():
            if not result["measured_pairs"]:
                continue
            pairs = ", ".join(f'<bdi>{html.escape(pair)}</bdi>' for pair in result["target_overlap_pairs"])
            rows.append(f'<tr><td>{html.escape(row["label"])}</td><td>{size} px</td>'
                        f'<td>{len(result["overlap_pairs"])} из {result["measured_pairs"]}</td>'
                        f'<td>{len(result["introduced_pairs"])}</td><td>{len(result["resolved_pairs"])}</td><td>{pairs}</td></tr>')
    if not rows:
        return ""
    return ('<details><summary>Наложения в образцах при сдвиге</summary><div class="scroll"><table><thead>'
            '<tr><th>Вариант</th><th>Кегль</th><th>Пар с наложением</th><th>Новых</th><th>Устранено</th>'
            '<th>Пары с этой буквой</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details>')


def drawing_panel(records, zones, stems, aperture_examples):
    return (outline_table(records) + height_table(records, zones) + slant_table(records, stems["slant"])
            + thickness_table(records, stems["thickness"]) + counter_table(records, stems.get("counter"))
            + aperture_panel(aperture_examples)
            + section_table(records) + spacing_table(records))


def coverage_table(coverage):
    rows = []
    for label, item in coverage.items():
        bounds = ", ".join(f"{tag} {low:g}–{high:g}" if low != high else f"{tag} {low:g}"
                           for tag, (low, high) in item["authored_ranges"].items())
        endpoints = " · ".join(", ".join(f"{tag} {value:g}" for tag, value in point.items())
                               for point in item["missing_endpoints"])
        rows.append(f'<tr><td>{html.escape(label)}</td><td>{item["authored_locations"]}</td>'
                    f'<td>{html.escape(bounds)}</td><td>{html.escape(endpoints) or "—"}</td></tr>')
    if not rows:
        return ""
    return ('<details><summary>Покрытие авторских мастеров</summary><div class="scroll"><table><thead>'
            '<tr><th>Вариант</th><th>Рисунков</th><th>Диапазоны осей</th><th>Крайние положения без мастера</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div></details>')


def summary_variants(records):
    variants = []
    for row in records:
        outline = row["outline"]
        summary = {
            "label": row["label"], "width": outline["width"], "bounds": outline["bounds"],
            "counters": outline["closed_counters"], "slant": outline.get("slant"), "thickness": outline.get("thickness"),
            "shape_review": [check for check in outline["shape_review"] if check["status"] != "aligned"],
        }
        if "outside_authored_ranges" in row:
            summary["outside_authored_ranges"] = row["outside_authored_ranges"]
        if "counter_geometry" in outline:
            summary["counter_geometry"] = outline["counter_geometry"]
        if "aperture_geometry" in outline:
            summary["aperture_geometry"] = outline["aperture_geometry"]
        variants.append(summary)
    return variants


def compare_drawings(output, char, variants, sizes, lines, palette, svg_mode, shapes, fixed, optics):
    fonts = [(index, path) for index, (_, path, _, _, _) in enumerate(variants)]
    coverage = {label: item for label, _, _, item, _ in variants if item}
    alternate_coverage = {label: states for label, _, _, _, states in variants if states}
    faces = {index: hb.Face(path.read_bytes()) for index, path in fonts}
    palettes, svg_sources = raster_inputs(fonts, faces, palette, svg_mode)
    words = Counter(specimen_words(lines))
    panels, sections, summaries = [], [], []
    for sample_index, (sample_sizes, location, zones, stems, _) in enumerate(shapes):
        records, aperture_examples, warnings = [], [], []
        for index, (label, path, outlines, item, states) in enumerate(variants):
            measured = measure(path, faces[index], words, sample_sizes, location, palettes.get(index),
                               svg_sources.get(index), svg_mode == "prefer", compare_contacts=False, pixel_phase=True)
            samples = summarize(measured, sample_sizes, char, records[0]["samples"] if records else None)
            outline, mask = outlines[sample_index]
            if mask is not None:
                aperture_examples.append((label, outline["aperture_geometry"], mask))
            record = {"label": label, "location": location, "outline": outline, "samples": samples}
            item = states.get(outline["glyph"], item)
            if item:
                outside = {tag: location[tag] for tag, (low, high) in item["authored_ranges"].items()
                           if not low <= location[tag] <= high}
                if outside:
                    record["outside_authored_ranges"] = outside
                    positions = ", ".join(f"{tag} {value:g}" for tag, value in outside.items())
                    warnings.append(f"<li>{html.escape(label)} · {html.escape(positions)}</li>")
            records.append(record)
        panel = {"variants": records, "reference_zones": zones,
                 "reference_slant": stems["slant"], "reference_thickness": stems["thickness"]}
        aperture_reference = stems.get("aperture")
        if aperture_reference:
            aperture_examples.append((f'{aperture_reference["char"]} · латинский ориентир',
                                      aperture_reference, stems["aperture_mask"]))
        section = drawing_panel(records, zones, stems, aperture_examples)
        if warnings:
            section = '<p>За пределами авторских мастеров</p>' + f'<ul>{"".join(warnings)}</ul>' + section
        summary = {"variants": summary_variants(records)}
        if "counter" in stems:
            panel["counter_reference"] = summary["counter_reference"] = stems["counter"]
        if "aperture" in stems:
            panel["aperture_reference"] = summary["aperture_reference"] = stems["aperture"]
        if optics:
            panel["sizes_px"] = summary["sizes_px"] = sample_sizes
            panel["location"] = summary["location"] = location
            label = f"{', '.join(map(str, sample_sizes))} px · opsz {location['opsz']:g}"
            if warnings:
                label += " · за пределами мастеров"
            opening = " open" if not sections else ""
            section = f'<details{opening}><summary>{label}</summary>{section}</details>'
        panels.append(panel)
        sections.append(section)
        summaries.append(summary)
    if optics:
        report = {"glyph": char, "optical_size": True, "panels": panels}
        summary = {"optical_size": True, "panels": summaries}
    else:
        report = {"glyph": char, **panels[0]}
        summary = summaries[0]
    if coverage:
        report["master_coverage"] = summary["master_coverage"] = coverage
    if alternate_coverage:
        report["axis_master_coverage"] = summary["axis_master_coverage"] = alternate_coverage
    coverage_rows = {**coverage, **{f"{label} · {glyph}": item for label, states in alternate_coverage.items()
                                   for glyph, item in states.items()}}
    body = coverage_table(coverage_rows) + "".join(sections)
    content = specimen_page(f'{html.escape(char)} · варианты рисунка', body,
                            [(label, path) for label, path, _, _, _ in variants], faces, palettes,
                            [fixed] * len(variants), lines, sizes, optics=optics)
    companion = save_trial_report(output, content, report)
    print(json.dumps({"html": str(output), "report": str(companion), "glyph": char, **summary}, ensure_ascii=False))
