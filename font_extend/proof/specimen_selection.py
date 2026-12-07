"""Find words a partially extended font already covers."""

import unicodedata
from collections import defaultdict

from font_extend.proof.spacing_proof import specimen_words


RUSSIAN_TEXT = (
    "Утром жёлтый трамвай прошёл через тихий двор. С крыш упали первые капли дождя.",
    "Фёдор положил ключи на полку, снял пальто и сел у окна. На столе лежали груши, сыр и хлеб.",
    "На афише крупно написано: Джаз, кино и живая музыка. Следующий сеанс начнётся в пять.",
    "За рекой росли липы и берёзы. По тропе бежал рыжий пёс, а у моста стояла чёрная лодка.",
    "Щенок залез в ящик, где хранились щётки, тряпки и старый плащ. Хозяин тихо щёлкнул пальцами.",
    "Из окна мастерской видно цех, рынок, пекарню и рощу. Вчера улицу перекрыли из-за ремонта.",
    "Во дворе нашли объявление о съёмке, а на лестнице — почтовый конверт и маленький фонарь.",
    "Яркий свет, чёткий звук, широкая сцена. Пушистый снег укрыл ступени и двускатную крышу.",
    "Клуб, цирк, школа и выставка открыты. Вход со двора, подъём на лифте, объезд через площадь.",
    "Эхо, берег, воздух, маяк, фарфор, форма, арфа, фара, сахар, цеха, роща, театр, сфера, хлеб.",
    "Лёд, лён, тёща, ёж, юла, вьюга, въезд, объём, съезд, чаща, щука, мощь, щель, цапля, циркуль.",
    "Вера, Володя, Жанна, Зоя, Илья, Люба, Олег, Пётр, Рая, Софья, Ульяна, Фёдор, Эмма, Юля, Яков.",
)


def word_pairs(word, focus):
    return {left + right for left, right in zip(word, word[1:])
            if not focus or left in focus or right in focus}


def words_from(lines):
    return dict.fromkeys(specimen_words(unicodedata.normalize("NFC", line) for line in lines))


def proof_overlap_pairs(report):
    panels = report.get("panels", [report]) if isinstance(report, dict) else []
    if not isinstance(panels, list) or not panels:
        raise ValueError("Choose a proof JSON generated with --pixel-phase.")
    pairs = set()
    for panel in panels:
        phases = panel.get("pixel_phase") if isinstance(panel, dict) else None
        sizes = phases.get("after") if isinstance(phases, dict) else None
        if not isinstance(sizes, dict) or not sizes:
            raise ValueError("Choose a proof JSON generated with --pixel-phase.")
        for result in sizes.values():
            overlaps = result.get("overlap_pairs") if isinstance(result, dict) else None
            if not isinstance(overlaps, list) or any(
                not isinstance(pair, str) or len(pair) != 2 or not pair.isalpha() for pair in overlaps
            ):
                raise ValueError("The proof JSON must contain a list of overlapping letter pairs.")
            pairs.update(overlaps)
    return pairs


def select_words(covered, alphabet, focus, lines, limit, excluded=(), targets=None):
    expected = set(alphabet)
    if not expected or any(not char.isalpha() for char in expected) or not set(focus) <= expected:
        raise ValueError("Provide an alphabet of letters and use only those letters in --focus.")
    if not 1 <= limit <= 100:
        raise ValueError("Choose a --limit from 1 to 100.")
    words = words_from(lines)
    excluded = words_from(excluded)
    if targets is not None:
        targets = {pair for pair in targets if set(pair) <= expected and (not focus or set(pair).intersection(focus))}
    eligible, next_words = {}, defaultdict(list)
    blocked = 0
    for word in words:
        letters = set(word)
        if word in excluded or not letters <= expected or (focus and not letters.intersection(focus)):
            continue
        pairs = word_pairs(word, focus)
        if targets is not None and not pairs.intersection(targets):
            continue
        missing = letters - covered
        if missing:
            blocked += 1
            if len(missing) == 1:
                next_words[next(iter(missing))].append(word)
        else:
            eligible[word] = pairs

    remaining = set().union(*eligible.values())
    available_pairs = len(remaining)
    shown_letters = {char for word in eligible for char in word}
    remaining_letters = shown_letters & set(focus) if focus else shown_letters.copy()
    chosen = []
    candidates = eligible.copy()
    while candidates and len(chosen) < limit:
        word = max(candidates, key=lambda item: (
            len(candidates[item] & targets & remaining) if targets is not None else 0,
            len(remaining_letters.intersection(item)), len(candidates[item] & remaining), -len(item),
        ))
        remaining_letters.difference_update(word)
        remaining.difference_update(candidates.pop(word))
        chosen.append(word)

    next_letters = sorted(next_words, key=lambda char: (-len(next_words[char]), alphabet.index(char)))
    selected_pairs = set().union(*(eligible[word] for word in chosen))
    report = {
        "covered": "".join(char for char in alphabet if char in covered),
        "missing": "".join(char for char in alphabet if char not in covered),
        "without_words": "".join(char for char in (focus or alphabet) if char in covered and char not in shown_letters),
        "focus": focus, "eligible_words": len(eligible), "blocked_words": blocked,
        "words": chosen, "available_pairs": available_pairs,
        "selected_pairs": sorted(selected_pairs),
        "next_letters": [{"letter": char, "unlocks_words": len(next_words[char]), "examples": next_words[char][:3]}
                         for char in next_letters],
    }
    if targets is not None:
        usable = set().union(*eligible.values())
        report["proof_pairs"] = {
            "requested": len(targets), "selected": sorted(targets & selected_pairs),
            "without_examples": sorted(targets - usable), "not_selected": sorted((targets & usable) - selected_pairs),
        }
    return report
