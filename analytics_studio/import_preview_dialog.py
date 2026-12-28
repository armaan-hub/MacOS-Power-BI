"""Native preview and confirmation dialog for local file imports."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import threading
from typing import Any, Callable

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QModelIndex,
    QObject,
    QRunnable,
    QThreadPool,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QHeaderView,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStyle,
    QTableView,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from analytics_studio.file_import import (
    ImportCancelledError,
    ImportCandidate,
    ImportLimitError,
    default_options,
    detect_csv_delimiter,
    detect_csv_encoding,
    inspect_excel_options,
    kind_for_path,
    list_excel_ranges,
    list_sqlite_tables,
    normalize_options,
    parse_file,
    parse_head,
    IMPORT_RULES_CURRENT,
)
from analytics_studio.app_theme import LIGHT_TOKENS
from analytics_studio.power_query_values import cell_to_text, is_nested_cell, nested_cell_text
from analytics_studio.transformations import date_rules, infer_column_types


PREVIEW_ROW_LIMIT = 100
ASYNC_PREVIEW_THRESHOLD_BYTES = 256 * 1024
# Large mode (flag ``large_mode_enabled``): the head shown for a file over the normal limits.
LARGE_HEAD_ROWS = 1000
LARGE_MODE_SENTENCE = "It will be loaded into the large-data store."
_DELIMITERS = (
    (",", "Comma"),
    (";", "Semicolon"),
    ("\t", "Tab"),
    (":", "Colon"),
    ("|", "Pipe"),
)
_ENCODINGS = (
    ("utf-8-sig", "65001: Unicode (UTF-8)"),
    ("utf-8", "65001: Unicode (UTF-8, no BOM)"),
    ("utf-16", "1200: Unicode"),
    ("cp1252", "1252: Western European (Windows)"),
)


class _ImportParseSignals(QObject):
    progress = Signal(int, str)
    completed = Signal(int, object)
    failed = Signal(int, str)
    cancelled = Signal(int)
    limit_exceeded = Signal(int, str)


class _ImportParseTask(QRunnable):
    def __init__(
        self,
        request_id: int,
        path: Path,
        options: dict[str, Any],
        cancel_event: threading.Event,
        large_mode: bool = False,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.path = path
        self.options = options
        self.cancel_event = cancel_event
        self.large_mode = large_mode
        self.signals = _ImportParseSignals()

    def run(self) -> None:
        try:
            candidate = parse_file(
                self.path,
                options=self.options,
                cancel_event=self.cancel_event,
                progress_callback=lambda message: self.signals.progress.emit(
                    self.request_id, message
                ),
                import_rules=IMPORT_RULES_CURRENT,
            )
        except ImportCancelledError:
            self.signals.cancelled.emit(self.request_id)
        except Exception as exc:
            if self.large_mode and isinstance(exc, ImportLimitError):
                self.signals.limit_exceeded.emit(self.request_id, exc.limit_kind)
                return
            self.signals.failed.emit(
                self.request_id,
                str(exc) or "Could not parse this file with the selected options.",
            )
        else:
            self.signals.completed.emit(self.request_id, candidate)


class _ImportHeadTask(QRunnable):
    """Parse only the first LARGE_HEAD_ROWS rows of a file that is over the normal limits."""

    def __init__(
        self,
        request_id: int,
        path: Path,
        options: dict[str, Any],
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.path = path
        self.options = options
        self.cancel_event = cancel_event
        self.signals = _ImportParseSignals()

    def run(self) -> None:
        if self.cancel_event.is_set():
            self.signals.cancelled.emit(self.request_id)
            return
        try:
            candidate = parse_head(
                self.path, options=self.options, rows=LARGE_HEAD_ROWS, import_rules=IMPORT_RULES_CURRENT,
            )
        except Exception as exc:
            self.signals.failed.emit(
                self.request_id,
                str(exc) or "Could not preview this file with the selected options.",
            )
        else:
            self.signals.completed.emit(self.request_id, candidate)


class _SourceOptionsSignals(QObject):
    progress = Signal(int, str)
    completed = Signal(int, object)
    failed = Signal(int, str)
    cancelled = Signal(int)


class _SourceOptionsTask(QRunnable):
    def __init__(
        self,
        request_id: int,
        path: Path,
        kind: str,
        options: dict[str, Any],
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.path = path
        self.kind = kind
        self.options = options
        self.cancel_event = cancel_event
        self.signals = _SourceOptionsSignals()

    def run(self) -> None:
        try:
            if self.kind == "excel":
                self.signals.progress.emit(self.request_id, "Checking workbook contents…")
                sheets, recommended = inspect_excel_options(
                    self.path,
                    preferred_sheet=self.options.get("sheet_name"),
                    cancel_event=self.cancel_event,
                    progress_callback=lambda message: self.signals.progress.emit(
                        self.request_id, message
                    ),
                )
                try:
                    ranges = list_excel_ranges(self.path, cancel_event=self.cancel_event)
                except ImportCancelledError:
                    raise
                except Exception:
                    ranges = []  # the sheets stay usable when the Tables and names cannot be read
                result = (sheets, recommended, ranges)
            elif self.kind == "sqlite":
                self.signals.progress.emit(self.request_id, "Listing SQLite tables and views…")
                result = list_sqlite_tables(
                    self.path,
                    cancel_event=self.cancel_event,
                )
            else:
                raise ValueError(f"Unsupported source-options kind {self.kind!r}.")
        except ImportCancelledError:
            self.signals.cancelled.emit(self.request_id)
        except Exception as exc:
            self.signals.failed.emit(
                self.request_id,
                str(exc) or "Could not read source options.",
            )
        else:
            if self.cancel_event.is_set():
                self.signals.cancelled.emit(self.request_id)
            else:
                self.signals.completed.emit(self.request_id, result)


_TYPE_MARKERS = {
    "text": "ABC",
    "whole_number": "123",
    "decimal_number": "1.2",
    "fixed_decimal": "1.2",
    "decimal": "1.2",
    "currency": "1.2",
    "percentage": "%",
    "date": "📅",
    "datetime": "📅",
    "datetime_zone": "📅",
    "time": "CLK",
    "boolean": "T/F",
}


class _HandBuiltButtonBox(QDialogButtonBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ok_button: QPushButton | None = None
        self._cancel_button: QPushButton | None = None

    def button(self, which: QDialogButtonBox.StandardButton) -> QPushButton | None:
        if which == QDialogButtonBox.StandardButton.Ok:
            return self._ok_button
        if which == QDialogButtonBox.StandardButton.Cancel:
            return self._cancel_button
        return super().button(which)


class ImportPreviewTableModel(QAbstractTableModel):
    """Small read-only table model containing at most 100 preview records."""

    def __init__(self, parent: QWidget | None = None, type_markers: bool = False) -> None:
        super().__init__(parent)
        self._type_markers = type_markers
        self._headers: list[str] = []
        self._rows: list[dict[str, Any]] = []
        self._column_types: dict[str, str] = {}

    def set_candidate(self, candidate: ImportCandidate | None, row_limit: int = PREVIEW_ROW_LIMIT) -> None:
        self.beginResetModel()
        if candidate is None:
            self._headers = []
            self._rows = []
            self._column_types = {}
        else:
            self._headers = list(candidate.headers)
            self._rows = list(candidate.rows[:row_limit])
            try:
                with date_rules(getattr(candidate, "options", None) or {}):  # OI-568
                    self._column_types = infer_column_types(
                        self._headers, self._rows, import_rules=getattr(candidate, "import_rules", 1),
                    )
            except Exception:
                self._column_types = {}
        self.endResetModel()

    def set_column_types(self, column_types: Mapping[str, str]) -> None:
        """The types the steps give, over the ones read from the rows shown (UX26.B2 OI-682)."""
        self.beginResetModel()
        self._column_types.update({name: kind for name, kind in column_types.items() if name in self._headers})
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._headers)

    def data(
        self,
        index: QModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.FontRole,
        ):
            return None
        if index.row() >= len(self._rows) or index.column() >= len(self._headers):
            return None
        value = self._rows[index.row()].get(self._headers[index.column()], "")
        if is_nested_cell(value):
            # UX6.3: a nested cell shows its kind word (Record / List / Table), italic, in the accent colour.
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(QColor(LIGHT_TOKENS["accent"]))
            if role == Qt.ItemDataRole.FontRole:
                font = QFont()
                font.setItalic(True)
                return font
            return nested_cell_text(value)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return "(null)" if value is None else cell_to_text(value)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(self._headers):
            name = self._headers[section]
            if not self._type_markers:
                return name
            col_type = self._column_types.get(name, "text")
            marker = _TYPE_MARKERS.get(col_type, "ABC")
            return f"{marker} {name}"
        if orientation == Qt.Orientation.Vertical:
            return section + 1
        return None


class FileImportPreviewDialog(QDialog):
    """Let the user choose file options and inspect a preview before continuing.

    ``candidate`` is intentionally available only after Load or Transform data
    accepts the dialog. Parsing and option changes only update the preview.
    """

    def __init__(
        self,
        path: Path,
        replacing: bool,
        parent: QWidget | None = None,
        initial_options: dict[str, Any] | None = None,
        existing_sqlite_tables: set[str] | None = None,
        source_editing: bool = False,
        replacement_check: Callable[[ImportCandidate], bool] | None = None,
        allow_transform: bool = True,
        large_mode_enabled: bool = False,
    ) -> None:
        super().__init__(parent)
        self.path = Path(path).expanduser().resolve()
        self.replacing = replacing
        self.replacement_check = replacement_check
        self.source_editing = bool(source_editing)
        self.allow_transform = bool(allow_transform) and not self.source_editing
        # Large mode is off unless the caller turns it on (the controller does, later).
        self.large_mode_enabled = bool(large_mode_enabled)
        self.large_request: dict[str, Any] | None = None
        self._large_mode = False
        self._large_limit_kind = ""
        self.initial_options = dict(initial_options or {})
        self.existing_sqlite_tables = set(existing_sqlite_tables or ())
        self._kind: str | None = None
        self._base_options: dict[str, Any] = {}
        self._preview_candidate: ImportCandidate | None = None
        self._accepted_candidate: ImportCandidate | None = None
        self._accepted_action: str | None = None
        self._pending_accept_action: str | None = None
        self._pending_accept_options: dict[str, Any] | None = None
        self._pending_fallback_candidate: ImportCandidate | None = None
        self._last_error = ""
        self._parse_pool = QThreadPool.globalInstance()
        self._parse_tasks: dict[int, _ImportParseTask] = {}
        self._parse_events: dict[int, threading.Event] = {}
        self._active_parse_id: int | None = None
        self._next_parse_id = 0
        self._options_tasks: dict[int, _SourceOptionsTask] = {}
        self._options_events: dict[int, threading.Event] = {}
        self._active_options_id: int | None = None
        self._next_options_id = 0
        self._source_options_pending = False
        # UX6.4 DT-017: the Excel Table or defined name the Navigator has selected (None: a worksheet or a SQLite table).
        self._selected_range: dict[str, str] | None = None

        self.setWindowTitle(
            "Edit source settings" if self.source_editing else "Import data"
        )
        self.setMinimumSize(720, 470)
        self.resize(940, 620)

        self._build_ui()
        self._initialize_file()

    @property
    def candidate(self) -> ImportCandidate | None:
        """Return the parsed candidate only after the user chooses an action."""
        if self.result() == QDialog.DialogCode.Accepted:
            return self._accepted_candidate
        return None

    @property
    def selected_action(self) -> str | None:
        """Return ``load`` or ``transform`` after an accepted preview."""
        if self.result() == QDialog.DialogCode.Accepted:
            return self._accepted_action
        return None

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        self.heading = QLabel(
            "Review source settings" if self.source_editing else "Review source data"
        )
        self.heading.setStyleSheet("font-size: 19px; font-weight: 600;")
        layout.addWidget(self.heading)

        self.file_label = QLabel(str(self.path))
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.file_label.setWordWrap(True)
        self.file_label.setStyleSheet("color: #526477;")
        layout.addWidget(self.file_label)

        self.replacement_label = QLabel(
            "This source is already linked to a table in this project. Importing replaces its source data and reapplies its saved transformation steps."
        )
        self.replacement_label.setWordWrap(True)
        self.replacement_label.setStyleSheet(
            "padding: 8px 10px; color: #6a4d00; background: #fff5d6;"
            "border: 1px solid #e8d391; border-radius: 3px;"
        )
        self.replacement_label.setVisible(self.replacing and not self.source_editing)
        layout.addWidget(self.replacement_label)

        self.options_group = QGroupBox("Source options")
        self.options_form = QFormLayout(self.options_group)
        self.options_form.setContentsMargins(12, 10, 12, 10)
        self.options_form.setHorizontalSpacing(18)
        self.options_form.setVerticalSpacing(7)
        layout.addWidget(self.options_group)

        self.format_note = QLabel()
        self.format_note.setWordWrap(True)
        self.format_note.setStyleSheet("color: #526477; padding: 2px 0;")
        layout.addWidget(self.format_note)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #a4262c; padding: 2px 0;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.notice_label = QLabel()
        self.notice_label.setWordWrap(True)
        self.notice_label.setStyleSheet("color: #526477; padding: 2px 0;")
        self.notice_label.setVisible(False)
        layout.addWidget(self.notice_label)

        self.progress_label = QLabel("Preparing preview…")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        progress_row = QHBoxLayout()
        progress_row.addWidget(self.progress_label, 1)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_widget = QWidget(self)
        self.progress_widget.setLayout(progress_row)
        self.progress_widget.setVisible(False)
        layout.addWidget(self.progress_widget)

        # Main splitter holding Navigator left pane and right preview grid
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, self)

        # Left Navigator pane (shown for Excel)
        self.navigator_panel = QWidget(self)
        nav_layout = QVBoxLayout(self.navigator_panel)
        nav_layout.setContentsMargins(0, 0, 8, 0)
        nav_layout.setSpacing(6)

        self.navigator_search = QLineEdit(self.navigator_panel)
        self.navigator_search.setObjectName("navigatorSearch")
        self.navigator_search.setPlaceholderText("Search")
        self.navigator_search.setClearButtonEnabled(True)
        self.navigator_search.textChanged.connect(self._on_navigator_search_changed)
        nav_layout.addWidget(self.navigator_search)

        nav_options_row = QHBoxLayout()
        nav_options_row.setContentsMargins(0, 0, 0, 0)
        nav_options_row.setSpacing(6)

        self.navigator_display_options = QToolButton(self.navigator_panel)
        self.navigator_display_options.setObjectName("navigatorDisplayOptions")
        self.navigator_display_options.setText("Display Options")
        self.navigator_display_options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        display_menu = QMenu(self.navigator_display_options)
        self._action_enable_previews = display_menu.addAction("Enable data previews")
        self._action_enable_previews.setCheckable(True)
        self._action_enable_previews.setChecked(True)
        self._action_enable_previews.toggled.connect(self._on_enable_previews_toggled)
        self._action_show_selected = display_menu.addAction("Show selected items only")
        self._action_show_selected.setCheckable(True)
        self._action_show_selected.setChecked(False)
        self._action_show_selected.toggled.connect(self._on_show_selected_only_toggled)
        self.navigator_display_options.setMenu(display_menu)
        nav_options_row.addWidget(self.navigator_display_options)
        nav_options_row.addStretch(1)
        nav_layout.addLayout(nav_options_row)

        self.navigator_select_multiple = QCheckBox("Select multiple items", self.navigator_panel)
        self.navigator_select_multiple.setObjectName("navigatorSelectMultiple")
        self.navigator_select_multiple.toggled.connect(self._on_select_multiple_toggled)
        nav_layout.addWidget(self.navigator_select_multiple)

        self.navigator_tree = QTreeWidget(self.navigator_panel)
        self.navigator_tree.setObjectName("navigatorTree")
        self.navigator_tree.setHeaderHidden(True)
        self.navigator_tree.itemClicked.connect(self._on_tree_item_clicked)
        self.navigator_tree.itemChanged.connect(self._on_tree_item_changed)
        nav_layout.addWidget(self.navigator_tree, 1)

        self.main_splitter.addWidget(self.navigator_panel)
        self.navigator_panel.setVisible(False)

        # Right preview pane
        self.right_panel = QWidget(self)
        right_layout = QVBoxLayout(self.right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        self.navigator_item_title = QLabel(self.right_panel)
        self.navigator_item_title.setObjectName("navigatorItemTitle")
        self.navigator_item_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #1e2835; padding: 2px 0;")
        self.navigator_item_title.setVisible(False)
        right_layout.addWidget(self.navigator_item_title)

        self.table = QTableView(self.right_panel)
        self.table.setObjectName("navigatorPreviewTable")
        self.table.horizontalHeader().setObjectName("navigatorPreviewHorizontalHeader")
        self.table.verticalHeader().setObjectName("navigatorPreviewVerticalHeader")
        self.table.setModel(ImportPreviewTableModel(self.table, type_markers=True))
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setDefaultSectionSize(145)
        self.table.verticalHeader().setDefaultSectionSize(25)
        right_layout.addWidget(self.table, 1)

        self.main_splitter.addWidget(self.right_panel)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([320, 620])
        layout.addWidget(self.main_splitter, 1)

        self.count_label = QLabel("Choose a supported source to see a preview.")
        self.count_label.setStyleSheet("color: #526477;")
        layout.addWidget(self.count_label)

        # Hand-built button box maintaining Load | Transform Data | Cancel visual order
        self.buttons = _HandBuiltButtonBox(parent=self)
        self.buttons.clear()
        self.import_button = self.buttons.addButton(
            "Apply settings" if self.source_editing else "Load",
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        self.import_button.setObjectName("navigatorLoadButton")
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(lambda: self._accept_candidate("load"))

        self.transform_button = self.buttons.addButton(
            "Transform Data",
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        self.transform_button.setObjectName("navigatorTransformDataButton")
        self.transform_button.setVisible(self.allow_transform)
        self.transform_button.setEnabled(False)
        self.transform_button.clicked.connect(
            lambda: self._accept_candidate("transform")
        )

        self.cancel_button = self.buttons.addButton(
            "Cancel",
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        self.cancel_button.setObjectName("navigatorCancelButton")
        self.cancel_button.clicked.connect(self.reject)

        self.buttons._ok_button = self.import_button
        self.buttons._cancel_button = self.cancel_button
        self.buttons.accepted.connect(lambda: self._accept_candidate("load"))
        self.buttons.rejected.connect(self.reject)

        self._set_action_buttons_enabled(False)
        layout.addWidget(self.buttons)

    @property
    def checked_items(self) -> list[dict[str, str]]:
        """The Navigator items Load / Transform Data will import: the ticked ones (Select multiple items) or the selected one.

        Each item is {"kind": "Sheet" | "Table" | "DefinedName" | "SqliteTable", "name", "sheet", "ref"} (sheet and ref only for
        a Table or defined name)."""
        if self._kind not in {"excel", "sqlite"}:
            return []
        root = self.navigator_tree.topLevelItem(0) if self.navigator_tree.topLevelItemCount() > 0 else None
        if root is not None and root.childCount() > 0:
            if self.navigator_select_multiple.isChecked():
                return [
                    self._item_info(root.child(i))
                    for i in range(root.childCount())
                    if root.child(i).checkState(0) == Qt.CheckState.Checked
                ]
            cur = self.navigator_tree.currentItem()
            if cur and cur != root:
                return [self._item_info(cur)]
        if self._kind == "sqlite":
            name = self.table_combo.currentData() if hasattr(self, "table_combo") else None
            return [{"kind": "SqliteTable", "name": str(name)}] if name else []
        curr_sheet = self.sheet_combo.currentText().strip() if hasattr(self, "sheet_combo") else ""
        return [{"kind": "Sheet", "name": curr_sheet}] if curr_sheet else []

    @property
    def checked_sheets(self) -> list[str]:
        return [item["name"] for item in self.checked_items]

    @staticmethod
    def _item_info(item: QTreeWidgetItem) -> dict[str, str]:
        info = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(info, dict):
            return dict(info)
        return {"kind": "Sheet", "name": item.text(0)}

    def options_for_item(self, item: dict[str, str], *, transform: bool = False) -> dict[str, Any]:
        """Parser options that import one Navigator item with the header settings the dialog shows (UX6.4).

        ``transform`` (Transform Data): a worksheet starts from raw rows when the Advanced options say so, as the previewed one does."""
        options = dict(self._base_options)
        if self._kind == "sqlite":
            options["table_name"] = item["name"]
            return options
        for key in ("range_ref", "range_name", "range_kind", "raw_rows"):
            options.pop(key, None)
        if item.get("kind") in {"Table", "DefinedName"}:
            first_row = int("".join(ch for ch in item["ref"].split(":")[0] if ch.isdigit()))
            options.update(
                sheet_name=item["sheet"],
                header_row=first_row,
                range_ref=item["ref"],
                range_name=item["name"],
                range_kind=item["kind"],
            )
        else:
            options.update(
                sheet_name=item["name"],
                header_row=None if self.header_auto_checkbox.isChecked() else self.header_row_spin.value(),
            )
            if transform and self.allow_transform and self.transform_raw_rows_checkbox.isChecked():
                options.update(header_row=None, raw_rows=True)
        return options

    def _set_action_buttons_enabled(self, enabled: bool) -> None:
        if self._kind in {"excel", "sqlite"}:
            has_selection = len(self.checked_items) > 0
            self.import_button.setEnabled(enabled and has_selection)
            self.transform_button.setEnabled(enabled and self.allow_transform and has_selection)
            self.transform_button.setToolTip("")
        else:
            self.import_button.setEnabled(enabled)
            self.transform_button.setEnabled(enabled and self.allow_transform)

    def _initialize_file(self) -> None:
        try:
            self._kind = kind_for_path(self.path)
            options = {**default_options(self._kind), **self.initial_options}
            if (
                self._kind == "excel"
                and not self.source_editing
                and not self.replacing
                and "header_row" not in self.initial_options
            ):
                # Match the observed Power BI direct worksheet-import path for
                # new imports without changing parser or legacy-project defaults.
                options["header_row"] = 1
            if self._kind == "csv" and "encoding" not in self.initial_options:
                # UX4.2 DT-015: a new CSV import starts with the file origin its bytes use (a Windows-1252 file was refused).
                options["encoding"] = detect_csv_encoding(self.path)
            if self._kind == "csv" and "delimiter" not in self.initial_options:
                # UX3.1: a new CSV import starts with the delimiter its first lines use (a semicolon file was one column).
                options["delimiter"] = detect_csv_delimiter(self.path, str(options.get("encoding", "utf-8-sig")))
            if self._kind == "xml" and not self.source_editing and not self.replacing and not self.initial_options:
                options["root_attributes"] = True  # OI-024: new imports only
                options["power_bi_typed"] = True  # UX27.B4 OI-723: new imports only
            if self._kind in {"json", "xml"} and not self.source_editing and not self.replacing and not self.initial_options:
                options["power_bi_numbers"] = True  # OI-724: new imports only
            if self._kind in {"csv", "excel"} and not self.source_editing and not self.replacing and not self.initial_options:
                options["power_bi_cells"] = True  # new imports only: blank lines and cell kinds as Power BI reads them
                options["power_bi_merge"] = True  # OI-317: Merge after Demote gives an Error for a non-text cell
                options["power_bi_dates"] = True  # OI-375: hour 24 and eight digits to Date/Time are Errors
                options["power_bi_typed"] = True  # UX25.B1: cleaning steps read the cells of a typed column as values
                options["power_bi_word_ids"] = True  # UX26.B2 OI-671: ordinary words are not identifier headers
                options["power_bi_numbers"] = True  # OI-570: "1_000", full-width digits and "falſe" stay text
            if self._kind in {"csv", "excel", "xml"} and not self.source_editing and not self.replacing and not self.initial_options:
                options["power_bi_ux28"] = True  # OI-729, OI-625, OI-686: new imports only
            self._base_options = normalize_options(self._kind, options)
        except Exception as exc:
            self._show_error(str(exc) or "This file cannot be imported.")
            self.count_label.setText("No preview is available.")
            return

        if self._kind == "excel" or (self._kind == "sqlite" and not self.source_editing):
            self.setWindowTitle("Navigator")
            self.heading.setVisible(False)
            self.file_label.setVisible(False)
            self.options_group.setVisible(False)
            self.navigator_panel.setVisible(True)
            self.navigator_item_title.setVisible(True)

        source_options_pending = False
        if self._kind == "csv":
            self._build_csv_options()
        elif self._kind == "excel":
            if self.path.suffix.casefold() == ".xls":
                self.format_note.setText(
                    "Legacy .xls import reads saved formula results without recalculating formulas. "
                    "Date-formatted numbers use the workbook's 1900 or 1904 date system."
                )
            source_options_pending = self._build_excel_options()
        elif self._kind == "json":
            self.format_note.setText(
                "JSON import expects a top-level array of records. "
                "A nested object shows as Record and an array as List; expand them in Transform Data."
            )
        elif self._kind == "xml":
            self.format_note.setText(
                "XML import expects one repeated group of records. Attributes become Attribute:<name> columns; "
                "repeated or nested elements show as Table columns; expand them in Transform Data."
            )
        elif self._kind == "parquet":
            self.format_note.setText(
                "Imports flat scalar Parquet columns. Values become text, nulls appear blank, "
                "and source types are not retained. Nested and binary columns are not supported."
            )
        elif self._kind == "sqlite":
            self.format_note.setText(
                "Connects read-only to one or more tables or views in this local SQLite database. "
                "Nulls become blank, values become text, and BLOB columns are not supported."
            )
            source_options_pending = self._build_sqlite_options()
        if not source_options_pending:
            self._refresh_preview()

    def _build_sqlite_options(self) -> bool:
        self.table_combo = QComboBox()
        self.table_combo.setObjectName("navigatorTableCombo")
        self.table_combo.addItem("Reading tables…", None)
        self.table_combo.setEnabled(False)
        self.options_form.addRow("Table or view", self.table_combo)
        self.options_form.setRowVisible(self.table_combo, self.source_editing)
        self._start_background_options_discovery()
        return True

    def _build_csv_options(self) -> None:
        delimiter = self._base_options.get("delimiter", ",")
        self.delimiter_combo = QComboBox()
        self.delimiter_combo.setObjectName("navigatorDelimiterCombo")
        for value, label in _DELIMITERS:
            self.delimiter_combo.addItem(label, value)
        if delimiter not in [value for value, _ in _DELIMITERS]:
            self.delimiter_combo.addItem(f"Custom ({delimiter})", delimiter)
        index = self.delimiter_combo.findData(delimiter)
        self.delimiter_combo.setCurrentIndex(max(0, index))
        self.options_form.addRow("Delimiter", self.delimiter_combo)
        self.delimiter_combo.currentIndexChanged.connect(self._refresh_preview)

        encoding = self._base_options.get("encoding", "utf-8-sig")
        self.encoding_combo = QComboBox()
        self.encoding_combo.setObjectName("navigatorEncodingCombo")
        for value, label in _ENCODINGS:
            self.encoding_combo.addItem(label, value)
        if encoding not in [value for value, _ in _ENCODINGS]:
            self.encoding_combo.addItem(encoding, encoding)
        index = self.encoding_combo.findData(encoding)
        self.encoding_combo.setCurrentIndex(max(0, index))
        self.options_form.addRow("File Origin", self.encoding_combo)
        self.encoding_combo.currentIndexChanged.connect(self._refresh_preview)

        self.header_checkbox = QCheckBox("First row contains column names")
        self.header_checkbox.setObjectName("navigatorHeaderCheckbox")
        self.header_checkbox.setChecked(bool(self._base_options.get("has_header", True)))
        self.options_form.addRow("", self.header_checkbox)
        self.header_checkbox.toggled.connect(self._refresh_preview)

    def _build_excel_options(self) -> bool:
        self.sheet_combo = QComboBox()
        self.sheet_combo.setObjectName("navigatorSheetCombo")
        self.sheet_combo.addItem("Reading worksheets…", None)
        self.sheet_combo.setEnabled(False)
        self.options_form.addRow("Worksheet", self.sheet_combo)
        self.options_form.setRowVisible(self.sheet_combo, False)

        nav_layout = self.navigator_panel.layout()

        self.advanced_options_button = QToolButton(self.navigator_panel)
        self.advanced_options_button.setObjectName("navigatorAdvancedOptionsToggle")
        self.advanced_options_button.setCheckable(True)
        self.advanced_options_button.setChecked(False)
        self.advanced_options_button.setText("▶ Advanced options")
        self.advanced_options_button.setStyleSheet("font-weight: 500; border: none; background: transparent; padding: 2px 0;")
        nav_layout.addWidget(self.advanced_options_button)

        self.advanced_options_container = QWidget(self.navigator_panel)
        adv_layout = QVBoxLayout(self.advanced_options_container)
        adv_layout.setContentsMargins(4, 2, 4, 2)
        adv_layout.setSpacing(6)

        header_row = self._base_options.get("header_row")
        self.header_auto_checkbox = QCheckBox("Detect header row automatically", self.advanced_options_container)
        self.header_auto_checkbox.setObjectName("navigatorHeaderAutoCheckbox")
        self.header_auto_checkbox.setChecked(header_row is None)
        self.header_row_spin = QSpinBox(self.advanced_options_container)
        self.header_row_spin.setObjectName("navigatorHeaderRowSpin")
        max_rows = 65_536 if self.path.suffix.casefold() == ".xls" else 1_048_576
        self.header_row_spin.setRange(1, max_rows)
        self.header_row_spin.setValue(int(header_row) if header_row is not None else 1)
        self.header_row_spin.setEnabled(header_row is not None)

        self.header_row_widget = QWidget(self.advanced_options_container)
        header_row_layout = QHBoxLayout(self.header_row_widget)
        header_row_layout.setContentsMargins(0, 0, 0, 0)
        header_row_layout.addWidget(self.header_auto_checkbox)
        header_row_layout.addWidget(QLabel("Header row"))
        header_row_layout.addWidget(self.header_row_spin)
        header_row_layout.addStretch(1)
        self.header_row_label = QLabel("Column names", self.advanced_options_container)
        adv_layout.addWidget(self.header_row_label)
        adv_layout.addWidget(self.header_row_widget)
        self.header_auto_checkbox.toggled.connect(self.header_row_spin.setDisabled)
        self.header_auto_checkbox.toggled.connect(self._on_excel_header_mode_changed)
        self.header_row_spin.valueChanged.connect(self._refresh_preview)

        self.transform_raw_rows_checkbox = QCheckBox(
            "Start Transform from raw worksheet rows (Promoted Headers and Changed Type steps added)",
            self.advanced_options_container,
        )
        self.transform_raw_rows_checkbox.setObjectName("navigatorTransformRawRowsCheckbox")
        self.transform_raw_rows_checkbox.setChecked(
            self.allow_transform and bool(self.initial_options.get("raw_rows", True))
        )
        self.transform_raw_rows_checkbox.setEnabled(self.allow_transform)
        self.transform_start_label = QLabel("Transform start", self.advanced_options_container)
        adv_layout.addWidget(self.transform_start_label)
        adv_layout.addWidget(self.transform_raw_rows_checkbox)
        self.transform_start_note = QLabel(
            "When selected, Transform re-reads the worksheet's declared row and column extent as raw rows (Column1, Column2, …) and starts with a Promoted Headers step, which makes the first row the column names, and a Changed Type step; delete a step in the editor to change that. The grid above remains the Load preview; Load keeps its current column-name setting.",
            self.advanced_options_container,
        )
        self.transform_start_note.setWordWrap(True)
        self.transform_start_note.setStyleSheet("color: #526477; padding: 0 0 2px 0;")
        adv_layout.addWidget(self.transform_start_note)

        nav_layout.addWidget(self.advanced_options_container)

        def _update_advanced_visibility(checked: bool) -> None:
            self.advanced_options_button.setText(("▼" if checked else "▶") + " Advanced options")
            self.advanced_options_container.setVisible(checked)
            self.header_row_label.setVisible(checked)
            self.header_row_widget.setVisible(checked)
            self.transform_start_label.setVisible(checked and self.allow_transform)
            self.transform_raw_rows_checkbox.setVisible(checked and self.allow_transform)
            self.transform_start_note.setVisible(checked and self.allow_transform)

        self.advanced_options_button.toggled.connect(_update_advanced_visibility)
        _update_advanced_visibility(False)

        self._start_background_options_discovery()
        return True

    def _on_excel_header_mode_changed(self, _automatic: bool) -> None:
        self._refresh_preview()

    def _current_options(self) -> dict[str, Any]:
        options = dict(self._base_options)
        if self._kind == "csv":
            options.update(
                delimiter=self.delimiter_combo.currentData(),
                encoding=self.encoding_combo.currentData(),
                has_header=self.header_checkbox.isChecked(),
            )
        elif self._kind == "excel":
            options.update(
                sheet_name=self.sheet_combo.currentText(),
                header_row=(
                    None
                    if self.header_auto_checkbox.isChecked()
                    else self.header_row_spin.value()
                ),
            )
            options.pop("range_ref", None)
            options.pop("range_name", None)
            options.pop("range_kind", None)
            if self._selected_range is not None:
                # UX6.4 DT-017: a Table or defined name reads its own range; its first row is the header row.
                chosen = self._selected_range
                options.pop("raw_rows", None)
                options.update(
                    sheet_name=chosen["sheet"],
                    header_row=int("".join(ch for ch in chosen["ref"].split(":")[0] if ch.isdigit())),
                    range_ref=chosen["ref"],
                    range_name=chosen["name"],
                    range_kind=chosen["kind"],
                )
        elif self._kind == "sqlite":
            options.update(
                table_name=self.table_combo.currentData(),
            )
        return options

    def _start_background_options_discovery(self) -> None:
        assert self._kind in {"excel", "sqlite"}
        self._next_options_id += 1
        request_id = self._next_options_id
        cancel_event = threading.Event()
        task = _SourceOptionsTask(
            request_id,
            self.path,
            self._kind,
            dict(self._base_options),
            cancel_event,
        )
        task.signals.progress.connect(self._on_options_progress)
        task.signals.completed.connect(self._on_options_completed)
        task.signals.failed.connect(self._on_options_failed)
        task.signals.cancelled.connect(self._on_options_cancelled)
        self._options_tasks[request_id] = task
        self._options_events[request_id] = cancel_event
        self._active_options_id = request_id
        self._source_options_pending = True
        self.options_group.setEnabled(False)
        self._set_preview_busy(True)
        self.count_label.setText("Reading source options before preparing the preview…")
        self._parse_pool.start(task)

    def _release_options_task(self, request_id: int) -> bool:
        self._options_tasks.pop(request_id, None)
        self._options_events.pop(request_id, None)
        return request_id == self._active_options_id

    def _on_options_progress(self, request_id: int, message: str) -> None:
        if request_id == self._active_options_id:
            self.progress_label.setText(message)

    def _on_options_completed(self, request_id: int, result: object) -> None:
        is_current = self._release_options_task(request_id)
        if not is_current:
            return
        self._active_options_id = None
        self._source_options_pending = False
        self._set_preview_busy(False)
        self.options_group.setEnabled(True)
        if self._kind == "excel":
            sheets, recommended_sheet, *rest = result
            self._apply_excel_options(sheets, recommended_sheet, rest[0] if rest else [])
        elif self._kind == "sqlite":
            self._apply_sqlite_options(result)
        self._refresh_preview()

    def _on_options_failed(self, request_id: int, message: str) -> None:
        is_current = self._release_options_task(request_id)
        if not is_current:
            return
        self._active_options_id = None
        self._source_options_pending = False
        self._set_preview_busy(False)
        self.options_group.setEnabled(True)
        self._show_preview_error(message)

    def _on_options_cancelled(self, request_id: int) -> None:
        is_current = self._release_options_task(request_id)
        if not is_current:
            return
        self._active_options_id = None
        self._source_options_pending = False
        self._set_preview_busy(False)
        self._set_action_buttons_enabled(False)

    def _apply_excel_options(
        self,
        sheets: list[str],
        recommended_sheet: str | None,
        ranges: list[dict[str, str]] | None = None,
    ) -> None:
        ranges = list(ranges or [])
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItems(sheets)
        selected_sheet = self._base_options.get("sheet_name")
        if selected_sheet not in sheets:
            selected_sheet = recommended_sheet
        if selected_sheet in sheets:
            self.sheet_combo.setCurrentText(selected_sheet)
        self.sheet_combo.setEnabled(bool(sheets))
        self.sheet_combo.blockSignals(False)
        self.sheet_combo.currentIndexChanged.connect(self._on_sheet_combo_changed)

        # Build Navigator tree
        self.navigator_tree.blockSignals(True)
        self.navigator_tree.clear()
        root_title = f"{self.path.name} [{len(sheets) + len(ranges)}]"
        root_item = QTreeWidgetItem([root_title])
        self.navigator_tree.setColumnCount(2 if ranges else 1)
        if ranges:
            self.navigator_tree.setHeaderLabels(["Name", "Kind"])
        self.navigator_tree.setHeaderHidden(not ranges)
        if ranges:
            header = self.navigator_tree.header()
            # UX7.2 C2: the Name column takes the width its longest name needs (it was a stretch column that cut "SalesTable" to
            # "Sales..." next to the Kind column); Kind takes what is left, and a long name scrolls instead of being cut
            # UX8.2 OI-039: a very long name used to push the Kind column out of the tree ("Kind" read "Kinc"); the Name column is
            # now the width its longest name needs, but never more than what the Kind column leaves, and the name is cut with "..."
            header.setStretchLastSection(False)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            self.navigator_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
            self.navigator_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            if not getattr(self, "_navigator_fit_installed", False):
                self._navigator_fit_installed = True
                self.navigator_tree.viewport().installEventFilter(self)
        root_item.setIcon(0, self.style().standardIcon(QStyle.StandardPixmap.SP_DriveHDIcon))
        self.navigator_tree.addTopLevelItem(root_item)

        file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        multi = self.navigator_select_multiple.isChecked()
        current_child: QTreeWidgetItem | None = None
        current_sheet_name = self.sheet_combo.currentText()

        for sheet in sheets:
            child = QTreeWidgetItem([sheet, "Sheet"] if ranges else [sheet])
            child.setIcon(0, file_icon)
            child.setData(0, Qt.ItemDataRole.UserRole, {"kind": "Sheet", "name": sheet})
            if multi:
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Unchecked)
            root_item.addChild(child)
            if sheet == current_sheet_name:
                current_child = child
        saved_range_name = self._base_options.get("range_name")
        selected_range: dict[str, str] | None = None
        for entry in ranges:
            child = QTreeWidgetItem([entry["name"], entry["kind"]])
            child.setIcon(0, file_icon)
            child.setData(0, Qt.ItemDataRole.UserRole, dict(entry))
            child.setToolTip(0, f"{entry['name']}\n{entry['kind']} · {entry['sheet']}!{entry['ref']}")  # UX8.2: the whole name when it is cut
            if multi:
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Unchecked)
            root_item.addChild(child)
            if saved_range_name and entry["name"] == saved_range_name and entry["kind"] == self._base_options.get("range_kind"):
                current_child = child
                selected_range = dict(entry)
        self._selected_range = selected_range
        if selected_range is not None:
            self.sheet_combo.blockSignals(True)
            self.sheet_combo.setCurrentText(selected_range["sheet"])
            self.sheet_combo.blockSignals(False)

        self.navigator_tree.expandAll()
        if current_child is not None:
            self.navigator_tree.setCurrentItem(current_child)
            self.navigator_item_title.setText(current_child.text(0))
        elif sheets:
            first_child = root_item.child(0)
            self.navigator_tree.setCurrentItem(first_child)
            self.navigator_item_title.setText(first_child.text(0))

        self.navigator_tree.blockSignals(False)
        self._filter_tree_items()
        self._fit_navigator_columns()

    def _fit_navigator_columns(self) -> None:
        """UX8.2 OI-039: the Name column is as wide as its longest name needs, at most what the Kind column leaves of the tree."""
        tree = self.navigator_tree
        if tree.columnCount() < 2 or tree.isHeaderHidden():
            return
        header = tree.header()
        available = tree.viewport().width() - header.sectionSize(1)
        width = max(80, min(tree.sizeHintForColumn(0), available))
        if header.sectionSize(0) != width:
            header.resizeSection(0, width)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if (
            event.type() == QEvent.Type.Resize and hasattr(self, "navigator_tree")
            and watched is self.navigator_tree.viewport()
        ):
            QTimer.singleShot(0, self._fit_navigator_columns)
        return super().eventFilter(watched, event)

    def _on_sheet_combo_changed(self) -> None:
        sheet = self.sheet_combo.currentText()
        if self._kind == "excel":
            self.navigator_item_title.setText(sheet)
            root = self.navigator_tree.topLevelItem(0) if self.navigator_tree.topLevelItemCount() > 0 else None
            self._selected_range = None
            if root is not None:
                for i in range(root.childCount()):
                    child = root.child(i)
                    if child.text(0) == sheet and self._item_info(child).get("kind") == "Sheet":
                        if self.navigator_tree.currentItem() != child:
                            self.navigator_tree.blockSignals(True)
                            self.navigator_tree.setCurrentItem(child)
                            self.navigator_tree.blockSignals(False)
                        break
        self._refresh_preview()

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        root = self.navigator_tree.topLevelItem(0) if self.navigator_tree.topLevelItemCount() > 0 else None
        if item == root or item is None:
            return
        info = self._item_info(item)
        name = info["name"]
        self.navigator_item_title.setText(name)
        if self._kind == "sqlite":
            index = self.table_combo.findData(name)
            if index >= 0 and self.table_combo.currentIndex() != index:
                self.table_combo.setCurrentIndex(index)
            else:
                self._set_action_buttons_enabled(self._preview_candidate is not None)
            return
        if info.get("kind") in {"Table", "DefinedName"}:
            self._selected_range = {key: str(info[key]) for key in ("kind", "name", "sheet", "ref")}
            self.sheet_combo.blockSignals(True)
            self.sheet_combo.setCurrentText(info["sheet"])
            self.sheet_combo.blockSignals(False)
            self._refresh_preview()
            return
        had_range = self._selected_range is not None
        self._selected_range = None
        if self.sheet_combo.currentText() != name:
            self.sheet_combo.setCurrentText(name)
        elif had_range:
            self._refresh_preview()
        else:
            self._set_action_buttons_enabled(self._preview_candidate is not None)

    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        self._set_action_buttons_enabled(self._preview_candidate is not None)

    def _on_navigator_search_changed(self, _text: str) -> None:
        self._filter_tree_items()

    def _on_enable_previews_toggled(self, enabled: bool) -> None:
        self.table.setVisible(enabled)
        self.count_label.setVisible(enabled)

    def _on_show_selected_only_toggled(self, _checked: bool) -> None:
        self._filter_tree_items()

    def _filter_tree_items(self) -> None:
        root = self.navigator_tree.topLevelItem(0) if self.navigator_tree.topLevelItemCount() > 0 else None
        if root is None:
            return
        search_query = self.navigator_search.text().strip().casefold()
        show_selected_only = self._action_show_selected.isChecked()
        multi = self.navigator_select_multiple.isChecked()
        current_child = self.navigator_tree.currentItem()

        for i in range(root.childCount()):
            child = root.child(i)
            name = child.text(0)
            matches_search = not search_query or search_query in name.casefold()
            if show_selected_only:
                if multi:
                    is_selected = child.checkState(0) == Qt.CheckState.Checked
                else:
                    is_selected = (child == current_child)
            else:
                is_selected = True
            child.setHidden(not (matches_search and is_selected))

    def _on_select_multiple_toggled(self, checked: bool) -> None:
        root = self.navigator_tree.topLevelItem(0) if self.navigator_tree.topLevelItemCount() > 0 else None
        if root is None:
            return
        self.navigator_tree.blockSignals(True)
        for i in range(root.childCount()):
            child = root.child(i)
            if checked:
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                child.setData(0, Qt.ItemDataRole.CheckStateRole, None)
                child.setFlags(child.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
        self.navigator_tree.blockSignals(False)
        self._set_action_buttons_enabled(self._preview_candidate is not None)

    def _apply_sqlite_options(self, table_names: list[str]) -> None:
        self.table_combo.blockSignals(True)
        self.table_combo.clear()
        for table_name in table_names:
            self.table_combo.addItem(table_name, table_name)
        saved_name = self._base_options.get("table_name")
        if saved_name in table_names:
            self.table_combo.setCurrentIndex(self.table_combo.findData(saved_name))
        elif saved_name:
            self.table_combo.insertItem(0, f"{saved_name} (not found)", saved_name)
            self.table_combo.setCurrentIndex(0)
            self.format_note.setText(
                f"The saved SQLite table or view {saved_name!r} is missing. "
                "Choose another object to import from this database."
            )
        self.table_combo.setEnabled(bool(table_names))
        self.table_combo.blockSignals(False)
        self.table_combo.currentIndexChanged.connect(self._on_table_combo_changed)

        if self.source_editing:
            return  # editing one saved table keeps the Table or view drop-down
        # UX6.4 DT-016: the tables and views are a Navigator tree with a tick box each (Select multiple items), as for Excel.
        self.navigator_tree.blockSignals(True)
        self.navigator_tree.clear()
        root_item = QTreeWidgetItem([f"{self.path.name} [{self.table_combo.count()}]"])
        root_item.setIcon(0, self.style().standardIcon(QStyle.StandardPixmap.SP_DriveHDIcon))
        self.navigator_tree.addTopLevelItem(root_item)
        file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        multi = self.navigator_select_multiple.isChecked()
        current_child: QTreeWidgetItem | None = None
        for index in range(self.table_combo.count()):
            name = str(self.table_combo.itemData(index) or "")
            if not name:
                continue
            child = QTreeWidgetItem([self.table_combo.itemText(index)])
            child.setIcon(0, file_icon)
            child.setData(0, Qt.ItemDataRole.UserRole, {"kind": "SqliteTable", "name": name})
            if multi:
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Unchecked)
            root_item.addChild(child)
            if index == self.table_combo.currentIndex():
                current_child = child
        self.navigator_tree.expandAll()
        if current_child is not None:
            self.navigator_tree.setCurrentItem(current_child)
            self.navigator_item_title.setText(current_child.text(0))
        self.navigator_tree.blockSignals(False)
        self._filter_tree_items()

    def _on_table_combo_changed(self, *_args: Any) -> None:
        root = self.navigator_tree.topLevelItem(0) if self.navigator_tree.topLevelItemCount() > 0 else None
        name = self.table_combo.currentData()
        if root is not None and name:
            for i in range(root.childCount()):
                child = root.child(i)
                if self._item_info(child).get("name") == name:
                    if self.navigator_tree.currentItem() != child:
                        self.navigator_tree.blockSignals(True)
                        self.navigator_tree.setCurrentItem(child)
                        self.navigator_tree.blockSignals(False)
                    self.navigator_item_title.setText(child.text(0))
                    break
        self._refresh_preview()

    def _refresh_preview(self, *_args: Any) -> None:
        if self._source_options_pending:
            return
        self._pending_accept_action = None
        self._pending_accept_options = None
        self._pending_fallback_candidate = None
        self._cancel_pending_preview()
        self._preview_candidate = None
        model = self.table.model()
        assert isinstance(model, ImportPreviewTableModel)
        model.set_candidate(None)
        self._set_action_buttons_enabled(False)

        if self._large_mode:
            self._start_large_head()
            return

        if self._requires_background_parse():
            self._start_background_preview()
            return

        try:
            candidate = parse_file(
                self.path, options=self._current_options(), import_rules=IMPORT_RULES_CURRENT,
            )
        except Exception as exc:
            if self._can_use_large_mode() and isinstance(exc, ImportLimitError):
                self._enter_large_mode(exc.limit_kind)
                return
            self._show_preview_error(
                str(exc) or "Could not parse this file with the selected options."
            )
            return

        self._show_preview_candidate(candidate)

    def _can_use_large_mode(self) -> bool:
        return self.large_mode_enabled and self._kind in {"csv", "parquet"}

    def _enter_large_mode(self, limit_kind: str) -> None:
        self._large_mode = True
        self._large_limit_kind = limit_kind
        self.allow_transform = False
        self.transform_button.setVisible(False)
        self._start_large_head()

    def _start_large_head(self) -> None:
        self._next_parse_id += 1
        request_id = self._next_parse_id
        cancel_event = threading.Event()
        task = _ImportHeadTask(request_id, self.path, self._current_options(), cancel_event)
        task.signals.progress.connect(self._on_parse_progress)
        task.signals.completed.connect(self._on_parse_completed)
        task.signals.failed.connect(self._on_parse_failed)
        task.signals.cancelled.connect(self._on_parse_cancelled)
        self._parse_tasks[request_id] = task
        self._parse_events[request_id] = cancel_event
        self._active_parse_id = request_id
        self._set_preview_busy(True)
        self.count_label.setText("Preparing the large-file preview…")
        self._parse_pool.start(task)

    def _on_limit_exceeded(self, request_id: int, limit_kind: str) -> None:
        is_current = self._release_parse_task(request_id)
        if not is_current:
            return
        self._active_parse_id = None
        self._set_preview_busy(False)
        self._enter_large_mode(limit_kind)

    def _requires_background_parse(self) -> bool:
        # Excel archives can expand far beyond their compressed size, and SQLite
        # sources can include a WAL or return a large view from a small database.
        if self._kind in {"excel", "sqlite"}:
            return True
        try:
            return self.path.stat().st_size >= ASYNC_PREVIEW_THRESHOLD_BYTES
        except OSError:
            return False

    def _start_background_preview(
        self, options: dict[str, Any] | None = None
    ) -> None:
        self._next_parse_id += 1
        request_id = self._next_parse_id
        cancel_event = threading.Event()
        task = _ImportParseTask(
            request_id,
            self.path,
            dict(options) if options is not None else self._current_options(),
            cancel_event,
            large_mode=self._can_use_large_mode(),
        )
        task.signals.progress.connect(self._on_parse_progress)
        task.signals.completed.connect(self._on_parse_completed)
        task.signals.failed.connect(self._on_parse_failed)
        task.signals.cancelled.connect(self._on_parse_cancelled)
        task.signals.limit_exceeded.connect(self._on_limit_exceeded)
        self._parse_tasks[request_id] = task
        self._parse_events[request_id] = cancel_event
        self._active_parse_id = request_id
        self._set_preview_busy(True)
        self.count_label.setText("Preparing the full-data preview…")
        self._parse_pool.start(task)

    def _cancel_pending_options(self) -> None:
        request_id = self._active_options_id
        if request_id is None:
            return
        cancel_event = self._options_events.get(request_id)
        if cancel_event is not None:
            cancel_event.set()
        self._active_options_id = None
        self._source_options_pending = False

    def _cancel_pending_preview(self) -> None:
        request_id = self._active_parse_id
        if request_id is None:
            return
        cancel_event = self._parse_events.get(request_id)
        if cancel_event is not None:
            cancel_event.set()
        self._active_parse_id = None

    def _release_parse_task(self, request_id: int) -> bool:
        self._parse_tasks.pop(request_id, None)
        self._parse_events.pop(request_id, None)
        return request_id == self._active_parse_id

    def _on_parse_progress(self, request_id: int, message: str) -> None:
        if request_id == self._active_parse_id:
            self.progress_label.setText(message)

    def _on_parse_completed(
        self, request_id: int, candidate: ImportCandidate
    ) -> None:
        is_current = self._release_parse_task(request_id)
        if not is_current:
            return
        self._active_parse_id = None
        self._set_preview_busy(False)
        self._show_preview_candidate(candidate)
        pending_action = self._pending_accept_action
        pending_options = self._pending_accept_options
        self._pending_accept_action = None
        self._pending_accept_options = None
        self._pending_fallback_candidate = None
        if pending_action is not None:
            if pending_options != candidate.options:
                self._show_preview_error(
                    "The Transform preview did not match the selected header settings. Try again."
                )
                return
            self._accepted_candidate = candidate
            self._accepted_action = pending_action
            super().accept()

    def _on_parse_failed(self, request_id: int, message: str) -> None:
        is_current = self._release_parse_task(request_id)
        if not is_current:
            return
        self._active_parse_id = None
        self._set_preview_busy(False)
        pending_action = self._pending_accept_action
        fallback_candidate = self._pending_fallback_candidate
        self._pending_accept_action = None
        self._pending_accept_options = None
        self._pending_fallback_candidate = None
        if pending_action == "transform" and fallback_candidate is not None:
            self._show_preview_candidate(fallback_candidate)
            self._show_error(
                "Transform preview failed: "
                f"{message} The automatic preview is restored; retry Transform or choose Load."
            )
        else:
            self._show_preview_error(message)

    def _on_parse_cancelled(self, request_id: int) -> None:
        is_current = self._release_parse_task(request_id)
        if not is_current:
            return
        self._active_parse_id = None
        self._set_preview_busy(False)
        self._pending_accept_action = None
        self._pending_accept_options = None
        self._pending_fallback_candidate = None
        self.count_label.setText("Preview canceled. Change an option to try again.")
        self._set_action_buttons_enabled(False)

    def _set_preview_busy(self, busy: bool) -> None:
        self.progress_widget.setVisible(busy)
        self.options_group.setEnabled(not busy and not self._source_options_pending)
        if busy:
            self.progress_label.setText(
                "Preparing the Transform preview…"
                if self._pending_accept_action == "transform"
                else "Reading source data…"
            )
            self._set_action_buttons_enabled(False)

    def _show_preview_error(self, message: str) -> None:
        model = self.table.model()
        assert isinstance(model, ImportPreviewTableModel)
        model.set_candidate(None)
        self.notice_label.clear()
        self.notice_label.setVisible(False)
        self.count_label.setText("No preview is available until the file options are valid.")
        self._show_error(message)
        self._set_action_buttons_enabled(False)

    def _show_preview_candidate(self, candidate: ImportCandidate) -> None:
        self._preview_candidate = candidate
        if self.replacement_check is not None:
            is_replacing = self.replacement_check(candidate)
        elif self._kind == "sqlite":
            selected_table = self._current_options().get("table_name")
            is_replacing = bool(
                selected_table and selected_table in self.existing_sqlite_tables
            )
        else:
            is_replacing = self.replacing
        self.replacement_label.setVisible(is_replacing and not self.source_editing)
        model = self.table.model()
        assert isinstance(model, ImportPreviewTableModel)
        model.set_candidate(
            candidate, row_limit=LARGE_HEAD_ROWS if self._large_mode else PREVIEW_ROW_LIMIT
        )
        self.table.resizeColumnsToContents()
        for col in range(model.columnCount()):
            if self.table.columnWidth(col) > 260:
                self.table.setColumnWidth(col, 260)
        self._clear_error()
        if self._large_mode:
            self.count_label.setText(
                f"{len(candidate.headers):,} columns · showing the first "
                f"{len(candidate.rows):,} rows of a large file"
            )
        else:
            visible_rows = min(candidate.row_count, PREVIEW_ROW_LIMIT)
            self.count_label.setText(
                f"{len(candidate.headers):,} columns · {candidate.row_count:,} rows total · "
                f"showing {visible_rows:,} rows"
            )
        notices = [str(notice) for notice in candidate.notices if str(notice).strip()]
        if self._large_mode:
            notices.append(LARGE_MODE_SENTENCE)
        self.notice_label.setText(" ".join(notices))
        self.notice_label.setVisible(bool(notices))
        self._set_action_buttons_enabled(bool(candidate.headers))

    def _show_error(self, message: str) -> None:
        self._last_error = message
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _clear_error(self) -> None:
        self._last_error = ""
        self.error_label.clear()
        self.error_label.setVisible(False)

    def _accept_candidate(self, action: str = "load") -> None:
        if self._preview_candidate is None:
            return
        if action not in {"load", "transform"}:
            return
        if action == "transform" and not self.allow_transform:
            return
        if self._large_mode:
            self.large_request = {
                "path": str(self.path),
                "kind": self._kind,
                "options": normalize_options(self._kind, self._current_options()),
                "limit_kind": self._large_limit_kind,
            }
            self._accepted_candidate = None
            self._accepted_action = "load"
            super().accept()
            return
        if action == "transform" and self._kind == "excel" and self._selected_range is None:
            transform_options = self._current_options()
            transform_options["raw_rows"] = self.transform_raw_rows_checkbox.isChecked()
            if transform_options["raw_rows"]:
                transform_options["header_row"] = None
            else:
                transform_options.pop("raw_rows")
            if self._preview_candidate.options != transform_options:
                self._pending_accept_action = action
                self._pending_accept_options = transform_options
                self._pending_fallback_candidate = self._preview_candidate
                self._preview_candidate = None
                model = self.table.model()
                assert isinstance(model, ImportPreviewTableModel)
                model.set_candidate(None)
                self._start_background_preview(transform_options)
                return
        self._accepted_candidate = self._preview_candidate
        self._accepted_action = action
        super().accept()

    def reject(self) -> None:
        self._cancel_pending_options()
        self._cancel_pending_preview()
        self._pending_accept_action = None
        self._pending_accept_options = None
        self._pending_fallback_candidate = None
        self._accepted_candidate = None
        super().reject()
