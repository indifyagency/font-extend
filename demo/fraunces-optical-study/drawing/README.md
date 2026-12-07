# Вариативная «П» для Fraunces

Агент взял стойки, засечки и ширину из латинской H. При `opsz=9` оба варианта совпадают. На крупных кеглях агент выбрал более тонкую перекладину по ритму E, F и T. При весе 400 на `opsz=144` сечение показало 17,58 ед. у выбранной версии и 37,11 у усиленной. При весе 900 получилось 24,41 и 48,83 ед.

Авторские мастера покрывают `wght=400…900` и `opsz=9…144` при `SOFT=0` и `WONK=1`. На других сочетаниях требуется отдельная доводка. Исходный шрифт берётся из закреплённой ревизии в матрице.

Контроль за пределами авторских весов показывает, зачем нужны крайние мастера. При `wght=100` и `opsz=24` стойки «П» остались толщиной около 462 ед. при 78 ед. у латинской H. На весах 400, 650 и 900 при том же `opsz` расхождение составляет около одной единицы. Сечения измерены через `inspect --section y=350 --shape-review`.

Для расширенной версии агент добавил два рисунка на весе 100 при `opsz=9` и `opsz=144`. На 24 px толщина стоек «П» стала 78 ед. Прежние мастера сохранены. Контуры и шаг на 561 сочетании из диапазона 400–900 остались прежними. [Манифест расширенной версии](expanded-masters.json) · [Новые контрольные слова](light-holdout.txt).

Для `SOFT=100` агент добавил шесть рисунков. Засечки и стойки следуют латинской H, скруглённые внутренние углы и перекладина согласованы с E, F и T. При `SOFT=0` прежняя версия и новая совпали в 1 782 проверенных сочетаниях. При переключении `WONK` контуры и шаг «П» совпали в 315 проверенных точках. [Манифест мягкой версии](soft-masters.json) · [Контрольные слова](soft-holdout.txt).

Запуск из корня проекта.

```bash
PYTHONPATH=demo .venv/bin/python -c 'from matrix import fixture; fixture("Fraunces.ttf")'
study=demo/fraunces-optical-study/drawing
out=demo/output/fraunces-drawing
font=demo/input/matrix/Fraunces.ttf
mkdir -p "$out/default"
cp "$study/default/U+041F.glif" "$out/default/"
.venv/bin/python font_extend_cli.py seed "$font" "$out/default" --chars АРОЕКТ
.venv/bin/python font_extend_cli.py glyph-trial "$font" "$out/default" П "$out/trial.html" \
  --masters "$study/hairline-masters.json" --variant "Усиленная=$study/default/U+041F.glif" \
  --variant-masters "Усиленная=$study/reinforced-masters.json" --section x=850 \
  --text-file "$study/specimen.txt" --axis wght=400 --optical-size --size 9 --size 24 --size 72 --size 144
for variant in hairline reinforced; do
  .venv/bin/python font_extend_cli.py build "$font" "$out/default" "$out/$variant.ttf" \
    --family "Fraunces Optical Drawing $variant" --masters "$study/$variant-masters.json"
done
.venv/bin/python font_extend_cli.py proof "$out/hairline.ttf" "$out/holdout.html" --before "$out/reinforced.ttf" \
  --optical-size --pixel-phase --axis-grid wght=400,650,900 --size-range 12 24 \
  --size 48 --size 72 --size 144 --text-file "$study/holdout.txt"
.venv/bin/python font_extend_cli.py build "$font" "$out/default" "$out/expanded.ttf" \
  --family 'Fraunces Optical Drawing Expanded' --masters "$study/expanded-masters.json"
.venv/bin/python font_extend_cli.py proof "$out/expanded.ttf" "$out/light-holdout.html" --before "$out/hairline.ttf" \
  --optical-size --pixel-phase --axis-grid wght=100,200,300,400,650,900 --size-range 10 24 \
  --size 48 --size 72 --size 144 --text-file "$study/light-holdout.txt"
.venv/bin/python font_extend_cli.py build "$font" "$out/default" "$out/soft.ttf" \
  --family 'Fraunces Optical Drawing Soft' --masters "$study/soft-masters.json"
.venv/bin/python font_extend_cli.py proof "$out/soft.ttf" "$out/soft-holdout.html" --before "$out/expanded.ttf" \
  --optical-size --pixel-phase --axis-grid wght=100,250,400,650,900 --axis-grid SOFT=0,50,100 \
  --size 9 --size 12 --size 16 --size 20 --size 24 --size 48 --size 72 --size 144 \
  --text-file "$study/soft-holdout.txt"
```
