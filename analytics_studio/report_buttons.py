"""UX9.5: report buttons and navigators. Pure functions, no Qt and no controller.

A button is a report visual of type "button" (it existed before UX9.5 with a Web URL). The new keys are saved on the visual and
a button without them behaves as before:
  actionType:        "back" | "bookmark" | "page" | "url"   (no key = a button that only has its old Web URL, or no action)
  actionTargetId:    the bookmark id (bookmark) or the page id (page) the button runs
  actionTargetName:  the name of that target when it was chosen (used to name it in the status bar when it was deleted)
A navigator is a report visual of type "navigator" with navigatorKind "page" or "bookmark": one button per page / per bookmark.
Ctrl+click on a button or a navigator item runs it; a plain click selects it like any visual.
"""

from __future__ import annotations

from typing import Any

ACTION_TYPES = ("back", "bookmark", "page", "url")
ACTION_LABELS = {"": "None", "back": "Back", "bookmark": "Bookmark", "page": "Page navigation", "url": "Web URL"}
NAVIGATOR_KINDS = ("page", "bookmark")
DEFAULT_TEXT = {"back": "Back", "bookmark": "Bookmark"}


def action_type(visual: dict[str, Any]) -> str:
    """The action a button runs: its saved actionType, else "url" for an old button that has a Web URL, else the empty text."""
    saved = visual.get("actionType")
    if isinstance(saved, str) and saved in ACTION_TYPES:
        return saved
    return "url" if str(visual.get("actionUrl", "")).strip() else ""


def label_to_type(label: str) -> str | None:
    """The actionType of a Format pane choice ("" for None), or None when the label is not one of them."""
    for key, text in ACTION_LABELS.items():
        if text == label:
            return key
    return None


def validate_visual(visual: dict[str, Any]) -> str:
    """The reason the saved button / navigator keys of a visual are not usable, or the empty text."""
    kind = visual.get("type")
    if kind == "button":
        if "actionType" in visual and visual["actionType"] not in ACTION_TYPES:
            return "A report button actionType must be back, bookmark, page or url."
        for key in ("actionTargetId", "actionTargetName"):
            if key in visual and not isinstance(visual[key], str):
                return f"A report button {key} must be text."
    elif kind == "navigator":
        if visual.get("navigatorKind") not in NAVIGATOR_KINDS:
            return "A report navigator needs a navigatorKind of page or bookmark."
    return ""


def navigator_pages(pages: list[dict[str, Any]], tooltip_ids: set[str]) -> list[dict[str, str]]:
    """The pages a Page navigator draws, in page order: not hidden, not tooltip pages."""
    return [
        {"id": str(page.get("id", "")), "name": str(page.get("name", ""))}
        for page in pages
        if isinstance(page, dict) and not page.get("hidden", False) and str(page.get("id", "")) not in tooltip_ids
    ]
