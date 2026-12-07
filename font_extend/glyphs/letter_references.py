"""References for drawing Russian letters from a font's existing shapes."""

from math import atan, cos, degrees
from statistics import mean, median

from fontTools.pens.boundsPen import BoundsPen

LOOKALIKES = dict(zip("АВЕКМНОРСТХаеорсух", "ABEKMHOPCTXaeopcyx"))
STARTER_DONORS = {char: donor for char, donor in LOOKALIKES.items() if char != "у"} | {"Ё": "Ë", "ё": "ë"}

# Cyrillic references take precedence where the font already has them.
GUIDES = {
    "Б": (("чаша", "ВBR"), ("верх", "ГEF")),
    "Г": (("стойка и верх", "ПТEFH"),),
    "Д": (("основа и диагональ", "ЛАAHV"), ("вынос вниз", "ЦЩpq")),
    "Ё": (("основа", "ЕE"), ("две точки", "Ë̈:")),
    "Ж": (("диагонали и стык", "КХKX"), ("стойка", "НHI")),
    "З": (("двойной изгиб", "ЭВ3BS"), ("терминалы", "CS")),
    "И": (("стойки", "НПHI"), ("диагональ", "N")),
    "Й": (("основа", "ИHN"), ("кратка", "ĔĂ̆")),
    "Л": (("диагональ и верх", "ДАAV"), ("правая стойка", "ПHI")),
    "П": (("стойки", "НHI"), ("верхняя перекладина", "ГТEF")),
    "Ф": (("боковины чаши", "ОЮOQ"), ("центральная стойка", "НПHI")),
    "Ц": (("стойки", "ИПHI"), ("нижнее соединение", "ЩДUL"), ("нижний вынос", "ЩДpqQ")),
    "Ч": (("изгиб и стык", "УЧUY"), ("правая стойка", "ПHI")),
    "Ш": (("три стойки и просветы", "ИЦHIM"), ("нижнее соединение", "U")),
    "Щ": (("три стойки", "ШЦHIM"), ("вынос вниз", "ЦДpq")),
    "У": (("диагонали и нижний вывод", "YVУу"),),
    "Ъ": (("получаша", "ЬЫBR"), ("верхний вход", "ГET")),
    "Ы": (("чаша", "ЬЪBR"), ("стойка и просвет", "НШHI")),
    "Ь": (("нижняя чаша", "ВЫBR"), ("стойка", "НHI")),
    "Э": (("кривая и терминалы", "СЗCO"), ("средняя перекладина", "ЕEF")),
    "Ю": (("круглая часть", "ОФOQ"), ("стойка и соединение", "НHT")),
    "Я": (("верхняя чаша и просвет", "ВRPB"), ("наклонная ножка", "КRK")),
    "б": (("нижняя чаша", "оьobd"), ("изгиб и верхний вынос", "6bf")),
    "в": (("две чаши", "ВB8"), ("стойка строчной высоты", "пnh")),
    "г": (("стойка и верх", "птnr"),),
    "д": (("основа и диагональ", "лЛaAv"), ("ножки", "цщpq")),
    "ё": (("основа", "еe"), ("две точки", "ëï̈")),
    "ж": (("диагонали и стык", "кхkx"), ("центральная стойка", "нni")),
    "з": (("двойной изгиб и терминалы", "эв3sc"),),
    "и": (("стойки и диагональ", "нпhnN"),),
    "й": (("основа", "иhn"), ("кратка", "ĕă̆")),
    "к": (("стойка и развилка", "КkK"),),
    "л": (("диагональ и стык", "дЛAv"), ("правая стойка", "пnh")),
    "м": (("наружные стойки", "нпnh"), ("диагонали", "МMv")),
    "н": (("стойки", "пnh"), ("средняя перекладина", "НHt")),
    "п": (("стойки и верх", "нnhП"),),
    "т": (("перекладина и стойка", "гTt"), ("ритм стоек в курсиве", "m")),
    "ф": (("боковины чаши", "оюo"), ("верхний и нижний вынос", "bpq")),
    "ц": (("стойки", "ищnh"), ("плоское нижнее соединение", "LIl"), ("округлое нижнее соединение", "u"),
          ("вынос вниз", "щдpq")),
    "ч": (("изгиб и стык", "уuv"), ("правая стойка", "пnh")),
    "ш": (("три стойки и просветы", "ицimnu"),),
    "щ": (("три стойки", "шцimn"), ("плоское нижнее соединение", "LIl"), ("округлое нижнее соединение", "u"),
          ("вынос вниз", "цдpq")),
    "ъ": (("нижняя чаша", "ьыbo"), ("верхний вход", "гrt")),
    "ы": (("чаша и стойка", "ьъbo"), ("вторая стойка и просвет", "ниni")),
    "ь": (("чаша и стойка", "ыъbo"),),
    "э": (("дуга и терминалы", "сзco"), ("перекладина", "еet")),
    "ю": (("круглая часть", "офo"), ("стойка и соединение", "нпhn")),
    "я": (("чаша и просвет", "вяRPa"), ("наклонная ножка", "кkR")),
}


NOTES = {
    "Ф": "Сопоставь толщины, высоту и ширину чаши отдельно. Проверь силуэт и оба просвета в ОФО.",
    "ф": "Сопоставь высоту и ширину чаши отдельно от стойки. Проверь оба просвета в слове.",
    "ц": "Сравни плоское и округлое соединения в слове. Толщину нижнего выноса проверь отдельно.",
    "щ": "Сравни плоское и округлое соединения в слове. Сверь ритм стоек и нижний вынос с ц.",
}


ITALIC_GUIDES = {
    "д": (("петля и нижний вынос", "gqд"), ("вариант с верхним выносом", "db")),
    "и": (("округлое нижнее соединение", "uи"),),
    "й": (("основа в курсиве", "иu"),),
    "к": (("вариант со стойкой строчной высоты", "нпn"),),
    "п": (("округлое верхнее соединение", "nп"),),
    "т": (("вариант с тремя стойками", "mт"),),
    "ш": (("соединения с двумя просветами", "uш"),),
    "щ": (("три стойки и вынос в курсиве", "шцu"),),
    "у": (("курсивная развилка и нижний вынос", "yvq"),),
}


ITALIC_NOTES = {
    "к": "Сравни высокую и короткую стойку в слове «кружку». Проверь ритм рядом со строчными.",
    "ъ": "Проверь, читается ли левое плечо в «съёмка» и «объём» на размере основного текста.",
}


def reference_hint(target, available, italic=False):
    analog = LOOKALIKES.get(target)
    if analog:
        groups = (("сходная форма", analog),)
    else:
        groups = GUIDES.get(target, (("общие пропорции", "HOnob"),))
    if italic:
        groups = (*ITALIC_GUIDES.get(target, ()), *groups)
    selected = []
    for role, options in groups:
        matches = "".join(dict.fromkeys(char for char in options if char != target and ord(char) in available))
        if matches:
            selected.append({"role": role, "characters": matches})
    if not selected:
        cohort = "НОАЕМHOB" if target.isupper() else "ноаепobn"
        matches = "".join(dict.fromkeys(char for char in cohort if char != target and ord(char) in available))
        if matches:
            selected.append({"role": "общие пропорции", "characters": matches})
    return {
        "target": target,
        "references": "".join(dict.fromkeys(char for group in selected for char in group["characters"])),
        "groups": selected,
        "note": (ITALIC_NOTES.get(target) if italic else None)
                or NOTES.get(target, "Сопоставь части в этом начертании. Проверь рисунок и просветы на собранной букве."),
    }


ZONE_REFERENCES = {
    "body": ("xnoae", 3),
    "capital": ("HEIOAT", 3),
    "ascender": ("bdhlk", 3),
    "baseline": ("HExnoae", 1),
    "descender": ("pqgy", 1),
}


def outline_zones(glyphs, mapping, upm):
    bounds = {}
    for char in dict.fromkeys(char for characters, _ in ZONE_REFERENCES.values() for char in characters):
        name = mapping.get(ord(char))
        if name is not None:
            pen = BoundsPen(glyphs)
            glyphs[name].draw(pen)
            if pen.bounds:
                bounds[char] = pen.bounds
    zones = {}
    for zone, (characters, edge) in ZONE_REFERENCES.items():
        references = {char: bounds[char][edge] for char in characters if char in bounds}
        if len(references) >= 2:
            zones[zone] = {"min": min(references.values()), "max": max(references.values()), "references": references}
    body = zones.get("body")
    height = median(body["references"].values()) if body else upm / 2
    for band in zones.values():
        band["margin"] = max(1, round(0.05 * height, 2))
    return zones


def outline_review(char, bounds, zones, italic):
    if not bounds:
        return []
    upper = alternate = lower = ()
    if char in "АБВГДЕЖЗИКЛМНОПРСТУХЦЧШЩЪЫЬЭЮЯ":
        upper = ("capital",)
    if char in "авгежзиклмнопрстухцчшщъыьэюя":
        upper = ("body",)
    if italic and char == "к":
        alternate = ("ascender",)
    if italic and char in "вд":
        upper = ("body", "ascender")
    if char in "АБВГЕЁЖЗИЙКЛМНОПРСТХЧШЪЫЬЭЮЯабвгеёжзийклмнопстхчшъыьэюя":
        lower = ("baseline",)
    if char in "ру":
        lower = ("descender",)

    checks = []
    for edge, value, expected, alternatives in (("top", bounds[3], upper, alternate),
                                                 ("bottom", bounds[1], lower, ())):
        if not expected:
            continue
        matching = []
        for zone in (*expected, *alternatives):
            band = zones.get(zone)
            if band and band["min"] - band["margin"] <= value <= band["max"] + band["margin"]:
                matching.append(zone)
        if any(zone in expected for zone in matching):
            status = "aligned"
        elif any(zone not in zones for zone in expected):
            continue
        else:
            status = "alternate" if matching else "review"
        checks.append({"edge": edge, "value": value, "expected": expected, "alternatives": alternatives,
                       "matched": matching, "status": status})
    return checks


STEM_ANCHORS = {"uppercase": "HBEIP", "lowercase": "hnbpl"}
STEM_CANDIDATES = "БВГЕЁИКНПРШЩЪЫЬЮвгикнпртшщъыью"
STEM_DONORS = dict(zip("ВЕЁКНРк", "BEEKHPk"))
STEM_REFERENCE_CHARS = "".join(dict.fromkeys("".join(STEM_ANCHORS.values()) + "".join(STEM_DONORS.values())))
STEM_PPEM = 384


def stem_profiles(path, font, mapping, location, zones, chars):
    from font_extend.glyphs.glyph_raster import add_outline_sections

    body = zones.get("body")
    if not body:
        return {}
    height = median(body["references"].values())
    if height <= 0:
        return {}
    glyphs = [{"char": char, "glyph": mapping[ord(char)]} for char in dict.fromkeys(chars) if ord(char) in mapping]
    if not glyphs:
        return {}
    sections = [f"y={height * fraction}" for fraction in (0.22, 0.32, 0.42, 0.52, 0.62, 0.72, 0.82)]
    add_outline_sections(path, font, glyphs, location, sections, ppem=STEM_PPEM)
    sample_pixel = font["head"].unitsPerEm / STEM_PPEM
    profiles = {}
    for glyph in glyphs:
        if not all(row["ink"] for row in glyph["sections"]):
            continue
        x = [row["ink"][0][0] for row in glyph["sections"]]
        y = [row["at"] for row in glyph["sections"]]
        average_x, average_y = mean(x), mean(y)
        dx = [value - average_x for value in x]
        dy = [value - average_y for value in y]
        variance = sum(value**2 for value in dy)
        if not variance:
            continue
        slope = sum(horizontal * vertical for horizontal, vertical in zip(dx, dy)) / variance
        residual = max(abs(horizontal - slope * vertical) for horizontal, vertical in zip(dx, dy))
        if residual > 0.017 * height:
            continue
        angle = atan(slope)
        profile = {"angle": round(degrees(angle), 2)}
        widths = [row["widths"][0] for row in glyph["sections"]]
        middle = median(widths)
        # A crossbar or shoulder can merge with the stem in one or two rows.
        agreeing = [width for width in widths if abs(width - middle) <= max(0.15 * middle, sample_pixel)]
        if middle >= 2 * sample_pixel and len(agreeing) >= 4:
            profile["thickness"] = round(median(agreeing) * cos(angle), 2)
        profiles[glyph["char"]] = profile
    return profiles


def slant_references(profiles):
    references = {}
    for case, chars in STEM_ANCHORS.items():
        angles = {char: profiles[char]["angle"] for char in chars if char in profiles}
        if len(angles) < 3:
            continue
        center = median(angles.values())
        agreeing = {char: angle for char, angle in angles.items() if abs(angle - center) <= 4}
        if len(agreeing) < 3 or len(agreeing) * 2 <= len(angles):
            continue
        angle = median(agreeing.values())
        spread = max(abs(value - angle) for value in agreeing.values())
        references[case] = {"angle": round(angle, 2), "tolerance": round(max(7, 3 * spread), 2),
                            "anchors": agreeing}
    return references


def slant_review(char, profiles, references):
    case = "uppercase" if char.isupper() else "lowercase"
    if char not in profiles or case not in references:
        return None
    angle = profiles[char]["angle"]
    reference = references[case]
    difference = round(angle - reference["angle"], 2)
    return {"char": char, "case": case, "angle": angle, "difference": difference,
            "status": "review" if abs(difference) >= reference["tolerance"] else "aligned"}


def thickness_references(profiles, upm):
    widths = {char: profiles[char]["thickness"] for char in STEM_REFERENCE_CHARS
              if char in profiles and "thickness" in profiles[char]}
    reference_sets = {char: char for char in STEM_DONORS.values()}
    reference_sets.update(STEM_ANCHORS)
    references = {}
    for name, chars in reference_sets.items():
        anchors = {char: widths[char] for char in chars if char in widths}
        minimum = 1 if len(chars) == 1 else 3
        if len(anchors) < minimum:
            continue
        center = median(anchors.values())
        spread = max(abs(value - center) for value in anchors.values())
        tolerance = max(0.2 * center, 3 * spread, 2 * upm / STEM_PPEM)
        references[name] = {"thickness": round(center, 2), "tolerance": round(tolerance, 2), "anchors": anchors}
    return references


def thickness_review(char, profiles, references):
    thickness = profiles.get(char, {}).get("thickness")
    if thickness is None:
        return None
    donor = STEM_DONORS.get(char)
    name = donor if donor in references else "uppercase" if char.isupper() else "lowercase"
    reference = references.get(name)
    if not reference:
        return None
    difference = round(thickness - reference["thickness"], 2)
    return {"char": char, "reference": name, "thickness": thickness, "difference": difference,
            "status": "review" if abs(difference) > reference["tolerance"] else "aligned"}
