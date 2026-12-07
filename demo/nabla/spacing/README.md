# Интервалы в Nabla

Агент настроил 23 пары с «П». Цветовые слои и мастера берутся из соседнего каталога. Остальные 11 букв в образце собраны из компонентов, которые ссылаются на исходную латиницу.

Запусти из корня проекта после загрузки исходного Nabla через `demo/matrix.py`.

```bash
mkdir -p demo/output/nabla-spacing/patches
cp demo/nabla/default/*.glif demo/nabla/spacing/companions/*.glif demo/output/nabla-spacing/patches/
base=demo/input/matrix/Nabla.ttf
out=demo/output/nabla-spacing
assets=demo/nabla
drawings=(--masters "$assets/masters.json" --color-layers "$assets/color.json")
.venv/bin/python font_extend_cli.py build "$base" "$out/patches" "$out/before.ttf" \
  --family 'Isometric Cyrillic Spacing Trial' "${drawings[@]}"
.venv/bin/python font_extend_cli.py build "$base" "$out/patches" "$out/after.ttf" \
  --family 'Isometric Cyrillic Spacing Trial' "${drawings[@]}" --kerning "$assets/spacing/kerning.json"
.venv/bin/python font_extend_cli.py check "$base" "$out/after.ttf" --chars АВЕКМНОПРСТХ \
  --glyphs "$out/patches" "${drawings[@]}" --kerning "$assets/spacing/kerning.json"
.venv/bin/python font_extend_cli.py proof "$out/after.ttf" "$out/compare.html" --before "$out/before.ttf" \
  --text-file "$assets/spacing/words.txt" --axis-grid EDPT=0,50,100,150,200 --axis-grid EHLT=0,12,24 \
  --size 14 --size 18 --size 24 --size 42 --size 72 --palette 0
```

Для дополнительного набора `holdout.txt` используй глубины `125,175,190,195,200` и палитру 6.

Для контрольных слов `fresh-words.txt` используй `--axis-grid EDPT=60,130,165,185,198 --axis-grid EHLT=4,18 --size 14 --size 18 --size 24 --size 52 --palette 3`. Этот набор составлен после подбора поправок.
