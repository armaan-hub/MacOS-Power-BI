"""UX29.A1 OI-749: the Data view field list draws the 14 px field box, not the default grey 28 px square."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtQml import QQmlExpression, qmlContext

import test_ux8_tooltip_pages as ux85


def test_the_data_view_field_boxes_are_14_px(tmp_path: Path) -> None:
    controller = ux85._controller(tmp_path)
    win = ux85._Win(controller)
    try:
        controller.setCurrentView("Data")
        win.settle(0.8)
        boxes = [i for i in ux85._items(win.window.contentItem()) if i.objectName().startswith("fieldCheck_") and i.isVisible()]
        assert len(boxes) == 4  # Region, Product, Units, Sales
        for box in boxes:
            size = QQmlExpression(qmlContext(box), box, "indicator.width + 'x' + indicator.height").evaluate()[0]
            assert size == "14x14", box.objectName()
    finally:
        win.close()
