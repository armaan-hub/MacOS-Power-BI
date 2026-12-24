"""UX10.5: Undo and Redo on the report, one recorder for every kind of change.

The controller hands the live report to `ReportHistory.capture` after each user action; a report that differs from the last
copy puts that copy on the undo list. Kept in memory only, never saved. Not a step: the active page and slicer picks.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

MAX_STEPS = 50
_PICK_KEYS = ("slicerPicked", "slicerRange")  # what a slicer has picked, saved on the visual
_VIEW_VISUAL_KEYS = ("table_sort",)  # OI-068: a header sort is saved but is not a step
_VIEW_KEYS = ("active_page_id", "chart_types", "pages")  # chart_types is only written by a save


@dataclass
class Step:
    report: dict[str, Any]  # the report to go back (or forward) to; never changed after it was copied
    pages: list[str]  # pages the change touched, the one the user was on first
    prior_page: str  # the page shown before the change
    picks: dict[str, dict[str, Any]] = field(default_factory=dict)  # of the visuals that only `report` has


def _empty(value: Any) -> bool:
    return value == [] or value == {}  # an empty list that a reader added (setdefault) is no change


def _clean_page(page: dict[str, Any]) -> dict[str, Any]:
    out = {key: value for key, value in page.items() if key != "visuals" and not _empty(value)}
    out["visuals"] = [
        {key: value for key, value in visual.items() if key not in (*_PICK_KEYS, *_VIEW_VISUAL_KEYS) and not _empty(value)}
        for visual in page.get("visuals", [])
    ]
    return out


def _clean(report: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """What is compared: (report-level parts, {page id: page}) in page order. Shallow, so an unchanged report costs little."""
    rest = {key: value for key, value in report.items() if key not in _VIEW_KEYS and not _empty(value)}
    return rest, {str(page.get("id", "")): _clean_page(page) for page in report.get("pages", [])}


def slicer_pick(visual: dict[str, Any]) -> dict[str, Any]:
    return {key: deepcopy(visual[key]) for key in _PICK_KEYS if key in visual}


def _ids(report: dict[str, Any]) -> set[str]:
    return {str(visual.get("id")) for page in report.get("pages", []) for visual in page.get("visuals", [])}


def returned_visuals(report: dict[str, Any], current: dict[str, Any]) -> set[str]:
    return _ids(report) - _ids(current)


def model_signature(catalog: list[dict[str, Any]], model: dict[str, Any]) -> tuple[Any, frozenset[str]]:
    """(fields and relationships, measure names): when this changes, an old report could point at something that is gone."""
    fields = frozenset(
        (str(table.get("name")), str(column), str(table.get("columnTypes", {}).get(column, "")))
        for table in catalog
        for column in [*table.get("headers", []), *(str(item.get("name")) for item in table.get("calculatedColumns", []))]
    )
    relationships = repr(model.get("relationships", []))
    return (fields, relationships), frozenset(str(item.get("name")) for item in model.get("measures", []))


class ReportHistory:
    def __init__(self) -> None:
        self.undo_steps: list[Step] = []
        self.redo_steps: list[Step] = []
        self._copy: dict[str, Any] = {"pages": []}
        self._clean: tuple[dict[str, Any], dict[str, Any]] = ({}, {})
        self._signature: tuple[Any, frozenset[str]] = (None, frozenset())
        self._page = ""
        self.picks: dict[str, dict[str, Any]] = {}  # the slicer picks as last seen
        self.ended_by_model = False  # the lists were emptied by a model change

    def reset(self, report: dict[str, Any], signature: tuple[Any, frozenset[str]], page_id: str) -> None:
        self.undo_steps.clear()
        self.redo_steps.clear()
        self.ended_by_model = False
        self._signature = signature
        self.rebase(report, page_id)

    def rebase(self, report: dict[str, Any], page_id: str) -> None:
        """Take a new copy without making a step. Pages that did not change are shared with the last copy."""
        clean = _clean(report)
        old_pages = {str(page.get("id", "")): page for page in self._copy.get("pages", [])}
        copy = {key: deepcopy(value) for key, value in report.items() if key != "pages"}
        copy["pages"] = [
            old_pages[page_id_] if page_id_ in old_pages and self._clean[1].get(page_id_) == cleaned else deepcopy(page)
            for page, (page_id_, cleaned) in zip(report.get("pages", []), clean[1].items())
        ]
        self._copy = copy
        # the cleaned form of the COPY: the live dicts change in place, so it must not be built from them
        self._clean = _clean(copy)
        self._page = page_id

    def capture(self, report: dict[str, Any], signature: tuple[Any, frozenset[str]], page_id: str,
                picks: dict[str, dict[str, Any]]) -> bool:
        """Compare the report with the last copy. True when the undo or redo list changed."""
        seen, self.picks = self.picks, picks
        old_model, old_measures = self._signature
        self._signature = signature
        if signature[0] != old_model or not old_measures <= signature[1]:  # a new measure alone keeps the lists
            had = bool(self.undo_steps or self.redo_steps)
            self.undo_steps.clear()
            self.redo_steps.clear()
            self.ended_by_model = self.ended_by_model or had
            self.rebase(report, page_id)
            return had
        clean = _clean(report)
        if clean == self._clean and list(clean[1]) == list(self._clean[1]):
            self._page = page_id
            return False
        touched = [
            key for key in {**self._clean[1], **clean[1]} if self._clean[1].get(key) != clean[1].get(key)
        ]
        touched.sort(key=lambda key: key != page_id)  # the page the user is on first
        gone = _ids(self._copy) - _ids(report)
        self.undo_steps.append(Step(self._copy, touched, self._page, {key: seen[key] for key in gone if key in seen}))
        self.ended_by_model = False
        del self.undo_steps[:-MAX_STEPS]
        self.redo_steps.clear()
        self.rebase(report, page_id)
        return True

    def step(self, redo: bool) -> Step | None:
        """Take the next step and keep the present report for the way back. The caller applies it, then calls rebase."""
        source, other = (self.redo_steps, self.undo_steps) if redo else (self.undo_steps, self.redo_steps)
        if not source:
            return None
        step = source.pop()
        gone = _ids(self._copy) - _ids(step.report)
        other.append(Step(self._copy, step.pages, step.prior_page, {key: self.picks[key] for key in gone if key in self.picks}))
        return step


def restored_report(step: Step, current: dict[str, Any]) -> dict[str, Any]:
    """A fresh copy of the step's report with the slicer picks as they are now (a pick is not a step); a visual that the
    step brings back keeps the pick it had when it was removed."""
    report = deepcopy(step.report)
    views = {
        visual.get("id"): {key: visual[key] for key in _VIEW_VISUAL_KEYS if key in visual}
        for page in current.get("pages", []) for visual in page.get("visuals", [])
    }
    for page in report.get("pages", []):
        for visual in page.get("visuals", []):
            if visual.get("id") in views:  # the header sort stays as it is now
                for key in _VIEW_VISUAL_KEYS:
                    visual.pop(key, None)
                visual.update(deepcopy(views[visual.get("id")]))
    picks = {
        visual.get("id"): slicer_pick(visual)
        for page in current.get("pages", [])
        for visual in page.get("visuals", [])
    }
    for page in report.get("pages", []):
        for visual in page.get("visuals", []):
            for key in _PICK_KEYS:
                visual.pop(key, None)
            now = picks.get(visual.get("id"))
            if now is None:
                removed = step.picks.get(str(visual.get("id")), {})
                now = {key: removed[key] for key in _PICK_KEYS if key in removed}
            visual.update(deepcopy(now))
    return report
