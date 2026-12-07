# Лицензии и распространение

Для кода, скилла и документации проекта действует [лицензия Font Extend](../LICENSE). Шрифты, контуры в примерах и сторонние библиотеки распространяются на условиях их собственных лицензий.

## Шрифты

Единственный готовый шрифт в ZIP Font Extend — исходный `AlloVariable.ttf` из Allo 1.1.1. Сборщик сверяет его SHA-256 и кладёт рядом `OFL-Allo.txt` с авторством Josh Puckett и Inter Project Authors. Этот выпуск разрешено включать в программный комплект по OFL 1.1. В его лицензии не объявлено зарезервированное имя семейства. [Релиз Allo 1.1.1](https://github.com/joshpuckett/allo/releases/tag/v1.1.1) · [Лицензия Allo 1.1.1](https://github.com/joshpuckett/allo/blob/v1.1.1/OFL.txt)

Примеры с контурами GLIF и SVG находятся под OFL 1.1. В таблице указано, какой текст с авторством относится к каждому примеру.

| Исходный шрифт | Материалы в репозитории | Лицензия |
| --- | --- | --- |
| Allo | [`demo/glyphs`](../demo/glyphs/), [`demo/allo-variable`](../demo/allo-variable/) | [Allo OFL](../demo/OFL.txt) |
| Bungee Color и Bungee SVG | [`demo/bungee`](../demo/bungee/), [`demo/bungee-svg`](../demo/bungee-svg/) | [Bungee OFL](../demo/bungee/OFL.txt) |
| DM Serif Text | [`demo/dm-serif-study`](../demo/dm-serif-study/) | [DM Serif Text OFL](../demo/dm-serif-study/OFL.txt) |
| Fraunces | [`demo/fraunces`](../demo/fraunces/), [`demo/fraunces-optical-study`](../demo/fraunces-optical-study/) | [Fraunces OFL](../demo/fraunces/OFL.txt) |
| Kalam | [`demo/kalam`](../demo/kalam/) | [Kalam OFL](../demo/kalam/OFL.txt) |
| Lobster Two | [`demo/lobster`](../demo/lobster/) | [Lobster Two OFL](../demo/lobster/OFL.txt) |
| Nabla | [`demo/nabla`](../demo/nabla/) | [Nabla OFL](../demo/nabla/OFL.txt) |
| Onest | [`demo/round-study`](../demo/round-study/) | [Onest OFL](../demo/round-study/OFL.txt) |
| Oswald | [`demo/oswald-study`](../demo/oswald-study/) | [Oswald OFL](../demo/oswald-study/OFL.txt) |
| Poiret One | [`demo/poiret-study`](../demo/poiret-study/) | [Poiret One OFL](../demo/poiret-study/OFL.txt) |
| PT Serif | [`demo/italic-study`](../demo/italic-study/) | [PT Serif OFL](../demo/italic-study/OFL.txt) |
| Source Serif 4 | [`demo/blind-serif`](../demo/blind-serif/) | [Source Serif 4 OFL](../demo/blind-serif/OFL.txt) |
| Vollkorn | [`demo/vollkorn-study`](../demo/vollkorn-study/) | [Vollkorn OFL](../demo/vollkorn-study/OFL.txt) |

Исходные шрифты из матрицы тестов скачиваются отдельно в `demo/input/`. Сборщик берёт из этой папки только закреплённый Allo. Файлы шрифтов, созданные при проверках, хранятся локально в `demo/output/`.

При распространении изменённого OFL-шрифта сохраняй авторство и OFL. Если лицензия объявляет **Reserved Font Names**, выбери другое имя семейства. Это актуально, например, для `Source` у Source Serif 4 и DM Serif Text, `PT Sans`, `PT Serif` и `ParaType` у PT Serif, `Lobster` и `Lobster Two` у Lobster Two. Демо Allo сохраняет лицензию рядом с новым TTF и использует имя семейства `Cyrillic Trial`. Для шрифта, который ты сам положил в проект, действуют условия его автора. [Официальный текст OFL 1.1](https://openfontlicense.org/open-font-license-official-text/) · [FAQ SIL](https://openfontlicense.org/ofl-faq/)

## Библиотеки внутри ZIP

Комплектный Python и колёса библиотек сохраняют поставляемые авторами тексты лицензий. Дополнительные уведомления для Python Build Standalone и FreeType находятся в `runtime/licenses/`. В Windows-комплекте `runtime/LICENSE.txt` также содержит условия распространения двоичных сборок Python с кодом Microsoft. [Python Build Standalone](https://docs.astral.sh/python-build-standalone/distributions/) · [Условия CPython для Windows](https://github.com/python/cpython/blob/v3.13.15/PC/crtlicense.txt)

В ZIP для Windows и macOS FriBiDi поставляется как отдельная динамическая библиотека по LGPL 2.1 или более поздней версии. В том же ZIP находятся текст лицензии `runtime/licenses/FriBiDi.txt`, исходный архив версии 1.0.18 и рецепт сборки конкретного пакета в `runtime/licenses/FriBiDi-source/`. [FriBiDi 1.0.18](https://github.com/fribidi/fribidi/releases/tag/v1.0.18) · [MSYS2](https://packages.msys2.org/base/mingw-w64-fribidi) · [conda-forge](https://github.com/conda-forge/fribidi-feedstock)
