"""UX21.B5 OI-466: visuals are found by title, so two shapes of one kind need two titles; the glyph still draws the kind."""
from __future__ import annotations

import os
import tempfile

from PySide6.QtCore import QObject, QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from tools.ui_charts import _items
from ux56_harness import open_studio


def _find(studio, name):
    return next(item for item in _items(studio.window.contentItem()) if item.objectName() == name)


def _insert(studio, kind):
    """What a press on a shape in Insert > Shapes does: the palette's signal."""
    studio.window.findChild(QObject, "shapePalette").shapeChosen.emit(kind)
    studio.settle(0.3)
    return str(studio.controller.activeVisualObjects[-1]["id"])


def _strokes(studio, ids):
    """The dark pixels of each shape's glyph, the shapes laid out in one row and read from one grab."""
    for place, visual_id in enumerate(ids):
        studio.controller.move_visual(visual_id, 40 + 160 * place, 80)
    studio.settle(1.5)
    shot = studio.window.grabWindow()
    shot.save(os.path.join(os.environ.get("UX21_SHOTS", tempfile.gettempdir()), "UX21_B5_466.png"))
    found = []
    for visual_id in ids:
        glyph = next(i for i in _items(_find(studio, f"reportShape_{visual_id}")) if i.property("shapeName") is not None)
        at = glyph.mapToScene(QPointF(0, 0))
        cut = shot.copy(round(at.x()), round(at.y()), int(glyph.width()) - 8, int(glyph.height()) - 12)  # not the resize grip
        found.append({(x, y) for x in range(cut.width()) for y in range(cut.height()) if cut.pixelColor(x, y).lightness() < 170})
    return found


def _same_kind(a, b):
    """Every dark pixel of one has a dark pixel of the other within 1 px (two places differ only in antialiasing)."""
    near = lambda p, s: any((p[0] + dx, p[1] + dy) in s for dx in (-1, 0, 1) for dy in (-1, 0, 1))
    return bool(a) and bool(b) and all(near(p, b) for p in a) and all(near(p, a) for p in b)


def _click(studio, visual_id):
    item = _find(studio, f"reportShape_{visual_id}")
    at = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    QTest.mouseClick(studio.window, Qt.LeftButton, Qt.NoModifier, QPoint(int(at.x()), int(at.y())))
    studio.settle(0.3)


def _titles(controller):
    return [v["title"] for v in controller.activeVisualObjects]


def test_oi466_the_second_shape_of_a_kind_is_the_one_a_click_reaches() -> None:
    with open_studio("Region,Sales\nEast,1\n") as studio:
        controller = studio.controller
        first, second = _insert(studio, "Oval"), _insert(studio, "Oval")
        controller.move_visual(second, 400, 300)
        studio.settle()
        assert len(set(_titles(controller))) == 2, _titles(controller)
        controller.selectVisual(_titles(controller)[0])
        _click(studio, second)
        assert list(controller.selectedVisualIds) == [second]
        controller.remove_visual(controller.selectedVisualIds[0])
        studio.settle()
        assert [str(v["id"]) for v in controller.activeVisualObjects] == [first]
        # insert again after the delete, and paste a copy: still one title each, still drawn as an Oval
        third = _insert(studio, "Oval")
        controller.copy_selected_visual()
        controller.paste_visual()
        studio.settle()
        assert len(set(_titles(controller))) == 3, _titles(controller)
        pasted = str(controller.activeVisualObjects[-1]["id"])
        triangle = _insert(studio, "Triangle")
        oval, *others, other_kind = _strokes(studio, [first, third, pasted, triangle])
        assert [_same_kind(oval, o) for o in others] == [True, True], _titles(controller)
        assert not _same_kind(oval, other_kind)  # the check tells two kinds apart
