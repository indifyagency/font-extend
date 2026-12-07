# Две авторские формы «п» для Fraunces

Агент нарисовал обычную форму с плоской перекладиной и наклонной правой стойкой. Для второй формы он использовал вертикальную стойку, округлённые внутренние углы и слегка выпуклую перекладину. У каждой формы четыре авторских положения. Условия исходной пары `n` и `n.alt` выбирают форму «п» при наборе текста.

Проверенная область рисунка охватывает `wght=400…900`, `opsz=9…144` и `SOFT=0`. Плотная проверка от 9 до 24 px помогла агенту расширить левое поле у малых мастеров. На заданных словах остался случай однопиксельного наложения «ап» при весе 900 и 15 px, возникающий в 2,25% горизонтальных положений.

Запуск из корня проекта.

```bash
PYTHONPATH=demo .venv/bin/python -c 'from matrix import fixture; fixture("Fraunces.ttf")'
study=demo/fraunces-optical-study/conditional-drawing
out=demo/output/fraunces-conditional-drawing
font=demo/input/matrix/Fraunces.ttf
mkdir -p "$out/default"
cp "$study/main/default/U+043F.glif" "$out/default/"
.venv/bin/python font_extend_cli.py seed "$font" "$out/default" --chars аеорсх
.venv/bin/python font_extend_cli.py build "$font" "$out/default" "$out/main.ttf" \
  --family 'Fraunces Drawing Before Switch' --masters "$study/main/masters.json"
.venv/bin/python font_extend_cli.py build "$font" "$out/default" "$out/selected.ttf" \
  --family 'Fraunces Conditional Drawing' --masters "$study/main/masters.json" \
  --axis-drawings "$study/axis-drawings.json"
.venv/bin/python font_extend_cli.py check "$font" "$out/selected.ttf" --chars аеопрсх \
  --glyphs "$out/default" --masters "$study/main/masters.json" --axis-drawings "$study/axis-drawings.json"
.venv/bin/python font_extend_cli.py proof "$out/selected.ttf" "$out/holdout.html" --before "$out/main.ttf" \
  --optical-size --pixel-phase --axis-grid wght=400,650,900 --axis-grid WONK=0,1 \
  --size 9 --size-range 12 24 --size 48 --size 72 --size 96 --size 144 --text-file "$study/holdout.txt"
```
