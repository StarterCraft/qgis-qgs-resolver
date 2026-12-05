"""The resolver window, built like the Theme Manager plugin.

Left: what changed, grouped like a user thinks about a project (layers, map
themes, layouts, project settings), filterable, with "Mine" / "Cloud" check
box columns to take a whole layer / theme / layout from one side.
Right: the changes of the selected item. Conflicts have the same check box
columns; automatic merges show who changed what. Below: the XML of both sides
with the differing lines marked, and "Edit XML…" for anything the window
cannot express.
"""

import difflib
import html
import os
import threading

from ..core import schema, xmlio
from ..core.i18n import tr
from ..core.merge import CLOUD, MINE, OURS, THEIRS, fragment
from ..core.session import MODE_DIFF
from .qt import (QAction, Qt, QtCore, QtGui, QtWidgets, filter_line_edit, load_qgis, plugin_icon, qgis_available,
                 qgis_loaded, restore_window, save_window, theme_icon)
from .xml_editor import CodeEdit, XmlEditorDialog

ROLE = Qt.ItemDataRole.UserRole
CHECKED, UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked
COL_NAME, COL_MINE, COL_CLOUD = 0, 1, 2
CH_NAME, CH_BASE, CH_MINE, CH_CLOUD = 0, 1, 2, 3
SHOW_ALL, SHOW_CONFLICTS, SHOW_UNRESOLVED = range(3)
MAX_VALUE = 120


def short(value):
    if value is None:
        return "—"
    value = value.replace("\n", "⏎ ")
    return value if len(value) <= MAX_VALUE else value[:MAX_VALUE - 1] + "…"


class ResolverDialog(QtWidgets.QDialog):

    def __init__(self, session, parent=None, title=None, fixer=None, accept_when_clean=False):
        """``session`` may still have to be read (``Session.deferred``): the window opens at once
        with a progress bar and reads it in the background. ``fixer(data, name, parent)`` gets a
        version that is not XML and returns a Document (or None: cancel). ``accept_when_clean``:
        close with "accepted" right away when nothing needs a decision (mergetool, silent mode)."""
        super().__init__(parent)
        self.session = session
        self.diff = session.mode == MODE_DIFF
        self._updating = False
        self._entities = {}
        self._selected_path = None
        self._fixer = fixer
        self._accept_when_clean = accept_when_clean
        self._closed = False
        self._loading = None
        self.setWindowTitle(title or (tr("QGS Resolver — compare projects") if self.diff
                                      else tr("QGS Resolver — merge projects")))
        self.setWindowIcon(plugin_icon())
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMinMaxButtonsHint)
        self.setSizeGripEnabled(True)
        self._rerun = QtCore.QTimer(self)
        self._rerun.setSingleShot(True)
        self._rerun.setInterval(0)
        self._rerun.timeout.connect(self.refresh)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        restore_window(self, self._window_name(), 1250, 820)
        if self.session.result is None or (not qgis_loaded() and qgis_available()):
            self._start_loading()
        else:
            self._show_content()

    # ================================================================== #
    #  Loading: the window first, the content when it is read
    # ================================================================== #
    def _version_label(self, key):
        mine_name, cloud_name = self.side_names()
        if key == "base":
            return mine_name if self.diff else tr("Base")      # compare: the base is the left file
        mine_key = "ours" if self.session.mine_side == OURS else "theirs"
        return mine_name if key == mine_key else cloud_name

    def _start_loading(self):
        if self._loading is None:
            page = QtWidgets.QWidget(self)
            column = QtWidgets.QVBoxLayout(page)
            column.addStretch(1)
            self._loading_label = QtWidgets.QLabel(page)
            self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(self._loading_label)
            row = QtWidgets.QHBoxLayout()
            row.addStretch(1)
            self._loading_bar = QtWidgets.QProgressBar(page)
            self._loading_bar.setMinimumWidth(360)
            self._loading_bar.setTextVisible(False)
            row.addWidget(self._loading_bar, 2)
            row.addStretch(1)
            column.addLayout(row)
            column.addStretch(2)
            self.layout().addWidget(page)
            self._loading = page
            self._poll = QtCore.QTimer(self)
            self._poll.setInterval(40)
            self._poll.timeout.connect(self._check_loading)
        steps = (["qgis"] if not qgis_loaded() and qgis_available() else []) + self.session.pending() + ["merge"]
        state = {"steps": steps, "step": 0, "fraction": 0.0, "done": False, "error": None}
        self._state = state

        def progress(key, fraction):
            state["step"] = steps.index(key)
            state["fraction"] = fraction

        def work():
            try:
                if "qgis" in steps:
                    progress("qgis", None)
                    load_qgis()          # the icons; ~4 s, so in the background too
                if self.session.result is None or self.session.pending():
                    self.session.load(progress)
            except Exception as error:  # noqa: BLE001 - reported in the window
                state["error"] = error
            state["done"] = True

        self._check_loading()
        threading.Thread(target=work, daemon=True).start()
        self._poll.start()

    def _check_loading(self):
        state = self._state
        if self._closed:
            self._poll.stop()
            return
        key = state["steps"][state["step"]]
        if key == "qgis":
            text = tr("Loading QGIS components…")
        elif key == "merge":
            text = tr("Comparing the versions…") if self.diff else tr("Merging the versions…")
        else:
            text = tr("Reading «{0}»…").format(self._version_label(key))
        self._loading_label.setText(text)
        if state["fraction"] is None:
            self._loading_bar.setRange(0, 0)            # busy: no measurable progress
        else:
            self._loading_bar.setRange(0, 1000)
            reading = [step for step in state["steps"] if step not in ("qgis", "merge")]
            done = reading.index(key) + state["fraction"] if key in reading else 0
            self._loading_bar.setValue(int(1000 * done / max(1, len(reading))))
        if not state["done"]:
            return
        self._poll.stop()
        error = state["error"]
        if error is None:
            self._show_content()
            return
        if isinstance(error, xmlio.XmlError) and getattr(error, "key", None) and self._fixer is not None:
            document = self._fixer(error.data, self._version_label(error.key), self, error)
            if document is None:
                self.reject()
                return
            self.session.set_document(error.key, document, error.data)
            self._start_loading()
            return
        QtWidgets.QMessageBox.critical(self, self.windowTitle(), str(error))
        self.reject()

    def _show_content(self):
        if self._loading is not None:
            self._loading.hide()
            self._loading.deleteLater()
            self._loading = None
        content = QtWidgets.QWidget(self)
        self._build_ui(content)
        self.layout().addWidget(content)
        if self.session.result is None:
            self.session.run()
        self.refresh(rerun=False)
        self._select_first(unresolved=True)
        if self._accept_when_clean and not self.session.result.unresolved:
            QtCore.QTimer.singleShot(0, self.accept)

    # ================================================================== #
    #  UI
    # ================================================================== #
    def side_names(self):
        if self.diff:
            return (self.session.names.get("ours_label") or tr("Left"),
                    self.session.names.get("theirs_label") or tr("Right"))
        return tr("Mine"), tr("Cloud")

    def _build_ui(self, container):
        mine_name, cloud_name = self.side_names()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        # ---- toolbar ---------------------------------------------------- #
        self.toolbar = QtWidgets.QToolBar(self)
        self.toolbar.setIconSize(QtCore.QSize(20, 20))
        if not self.diff:
            self.act_mine_all = self._action("mActionArrowLeft.svg", tr("Keep mine in every conflict"),
                                             lambda: self.take_all(MINE))
            self.act_cloud_all = self._action("mActionArrowRight.svg", tr("Take the cloud in every conflict"),
                                              lambda: self.take_all(CLOUD))
            self.act_reset = self._action("mActionUndo.svg", tr("Forget my choices"), self.reset_choices)
            self.toolbar.addSeparator()
            self.act_prev = self._action("mActionArrowUp.svg", tr("Previous conflict to decide"),
                                         lambda: self.go_unresolved(-1), "Shift+F8")
            self.act_next = self._action("mActionArrowDown.svg", tr("Next conflict to decide"),
                                         lambda: self.go_unresolved(1), "F8")
            self.toolbar.addSeparator()
            self.act_edit = self._action("mActionToggleEditing.svg", tr("Edit the XML of the selected element…"),
                                         self.edit_element)
            self.act_result = self._action("mActionFileSave.svg", tr("Show / edit the whole result XML…"),
                                           self.edit_result)
        spacer = QtWidgets.QWidget(self)
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)
        self.act_settings = self._action("mActionOptions.svg", tr("Settings…"), self.open_settings)
        self.toolbar.widgetForAction(self.act_settings).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        layout.addWidget(self.toolbar)

        self.banner = QtWidgets.QLabel(self)
        self.banner.setWordWrap(True)
        self.banner.setTextFormat(Qt.TextFormat.RichText)
        # long paths have no break points: never let them set the window's minimum width
        self.banner.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        layout.addWidget(self.banner)

        # ---- left: entities --------------------------------------------- #
        left = QtWidgets.QWidget(self)
        left.setMinimumWidth(280)
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        self.filter = filter_line_edit(left, tr("Filter…"))
        self.filter.textChanged.connect(self._apply_filter)
        row.addWidget(self.filter, 1)
        self.show_mode = QtWidgets.QComboBox(left)
        self.show_mode.addItem(tr("All changes"), SHOW_ALL)
        self.show_mode.addItem(tr("Conflicts"), SHOW_CONFLICTS)
        if not self.diff:
            self.show_mode.addItem(tr("To decide"), SHOW_UNRESOLVED)
        self.show_mode.currentIndexChanged.connect(self._apply_filter)
        row.addWidget(self.show_mode)
        left_layout.addLayout(row)

        self.entity_tree = QtWidgets.QTreeWidget(left)
        self.entity_tree.setColumnCount(3)
        self.entity_tree.setHeaderLabels([tr("Changed"), mine_name, cloud_name])
        self.entity_tree.headerItem().setToolTip(COL_MINE, tr("Changed on this side. Check to take the whole item from it."))
        self.entity_tree.headerItem().setToolTip(COL_CLOUD, tr("Changed on this side. Check to take the whole item from it."))
        self.entity_tree.setUniformRowHeights(True)
        header = self.entity_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(COL_NAME, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for column in (COL_MINE, COL_CLOUD):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.entity_tree.itemSelectionChanged.connect(self._on_entity_selected)
        self.entity_tree.itemChanged.connect(self._on_entity_checked)
        left_layout.addWidget(self.entity_tree, 1)
        hint = QtWidgets.QLabel(tr("● changed on that side   ○ kept by your settings   ⚠ to decide   ✔ decided")
                                if not self.diff else tr("● changed"), left)
        hint.setWordWrap(True)
        hint.setEnabled(False)
        left_layout.addWidget(hint)

        # ---- right: changes + XML -------------------------------------- #
        right = QtWidgets.QSplitter(Qt.Orientation.Vertical, self)
        self.change_tree = QtWidgets.QTreeWidget(right)
        self.change_tree.setColumnCount(4)
        self.change_tree.setHeaderLabels([tr("Change"), tr("Base"), mine_name, cloud_name])
        self.change_tree.setRootIsDecorated(False)
        self.change_tree.setUniformRowHeights(True)
        self.change_tree.setAlternatingRowColors(True)
        change_header = self.change_tree.header()
        change_header.setStretchLastSection(False)
        change_header.setSectionResizeMode(CH_NAME, QtWidgets.QHeaderView.ResizeMode.Interactive)
        change_header.resizeSection(CH_NAME, 300)
        change_header.resizeSection(CH_BASE, 150)
        for column in (CH_MINE, CH_CLOUD):
            change_header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.Stretch)
        if self.diff:
            self.change_tree.setColumnHidden(CH_BASE, True)
        self.change_tree.itemChanged.connect(self._on_change_checked)
        self.change_tree.currentItemChanged.connect(self._on_change_selected)
        self.change_tree.itemDoubleClicked.connect(lambda *_: self.edit_element())
        right.addWidget(self.change_tree)

        xml_box = QtWidgets.QWidget(right)
        xml_layout = QtWidgets.QVBoxLayout(xml_box)
        xml_layout.setContentsMargins(0, 0, 0, 0)
        xml_row = QtWidgets.QHBoxLayout()
        self.xml_title = QtWidgets.QLabel(xml_box)
        xml_row.addWidget(self.xml_title, 1)
        self.show_base = QtWidgets.QCheckBox(tr("Show base"), xml_box)
        self.show_base.setVisible(not self.diff)
        self.show_base.toggled.connect(self._show_xml)
        xml_row.addWidget(self.show_base)
        xml_layout.addLayout(xml_row)
        panes = QtWidgets.QSplitter(Qt.Orientation.Horizontal, xml_box)
        self.xml_panes = {}
        for key, label in (("base", tr("Base")), ("mine", mine_name), ("cloud", cloud_name)):
            box = QtWidgets.QWidget(panes)
            box_layout = QtWidgets.QVBoxLayout(box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            caption = QtWidgets.QLabel("<b>{}</b>".format(label), box)
            box_layout.addWidget(caption)
            edit = CodeEdit(box, read_only=True)
            box_layout.addWidget(edit)
            panes.addWidget(box)
            self.xml_panes[key] = (box, edit)
        self.xml_panes["base"][0].setVisible(False)
        xml_layout.addWidget(panes, 1)
        right.addWidget(xml_box)
        right.setStretchFactor(0, 2)
        right.setStretchFactor(1, 3)

        self.splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)

        # shown instead of the lists when the two versions are the same
        self.same_label = QtWidgets.QLabel(self)
        self.same_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.same_label.setWordWrap(True)
        self.same_label.setTextFormat(Qt.TextFormat.RichText)
        self.same_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Expanding)
        self.same_label.setVisible(False)
        layout.addWidget(self.same_label, 1)

        self.status = QtWidgets.QLabel(self)
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        layout.addWidget(self.status)

        # ---- bottom ---------------------------------------------------- #
        bottom = QtWidgets.QHBoxLayout()
        if not self.diff:
            self.silent_box = QtWidgets.QCheckBox(tr("Next time, do not show this window when nothing needs a decision"),
                                                  self)
            self.silent_box.setChecked(bool(self.session.settings.get("silent", True)))
            bottom.addWidget(self.silent_box)
        bottom.addStretch(1)
        if self.diff:
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close, self)
        else:
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save
                                                 | QtWidgets.QDialogButtonBox.StandardButton.Cancel, self)
            buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setText(tr("Save the result"))
            buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)

    def _action(self, icon, text, slot, shortcut=None):
        action = QAction(theme_icon(icon), text, self)
        action.setToolTip(text + (" ({})".format(shortcut) if shortcut else ""))
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)
        self.toolbar.addAction(action)
        return action

    # ================================================================== #
    #  Filling
    # ================================================================== #
    def refresh(self, rerun=True):
        """Re-run the merge with the current choices and redraw, keeping the selection."""
        selected = self._selected_entity_id()
        if rerun or self.session.result is None:
            self.session.run()
        result = self.session.result
        self._updating = True
        self.entity_tree.clear()
        self._entities = {}
        groups = {}
        for entity in result.entities:
            if entity.ref.kind == "file" and not entity.conflicts:
                continue        # save date, author, QGIS version: merged automatically, nothing to look at
            group = groups.get(entity.ref.group)
            if group is None:
                group = QtWidgets.QTreeWidgetItem(self.entity_tree, [schema.group_label(entity.ref.group)])
                font = group.font(COL_NAME)
                font.setBold(True)
                group.setFont(COL_NAME, font)
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                group.setExpanded(True)
                groups[entity.ref.group] = group
            item = QtWidgets.QTreeWidgetItem(group, [entity.label])
            item.setData(COL_NAME, ROLE, entity.ref.id)
            item.setToolTip(COL_NAME, entity.label)
            self._fill_entity_item(item, entity)
            self._entities[entity.ref.id] = entity
        for group in groups.values():
            group.setText(COL_NAME, "{} ({})".format(group.text(COL_NAME), group.childCount()))
        self._updating = False
        self._show_same(not self._entities)
        self._apply_filter()
        if selected and not self._select_entity(selected):
            self._select_first()
        elif not selected:
            self._show_changes()
        self._update_status()

    def _fill_entity_item(self, item, entity):
        sides = entity.sides()
        kept = entity.kept_sides()
        mine_side, cloud_side = self.session.mine_side, self.session.cloud_side
        override = self.session.entity_override(entity)
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        can_take = not self.diff and entity.ref.prefix is not None and (entity.conflicts or len(sides) > 1)
        if can_take:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        item.setFlags(flags)
        for column, side in ((COL_MINE, mine_side), (COL_CLOUD, cloud_side)):
            item.setText(column, "●" if side in sides else "○" if side in kept else "")
            item.setTextAlignment(column, Qt.AlignmentFlag.AlignCenter)
            if can_take:
                item.setCheckState(column, CHECKED if override == side else UNCHECKED)
                item.setToolTip(column, tr("Take the whole item from this side"))
        if override is not None and override not in (OURS, THEIRS):
            item.setIcon(COL_NAME, theme_icon("mActionToggleEditing.svg"))
            item.setToolTip(COL_NAME, tr("Replaced by XML edited by hand"))
        elif entity.unresolved and override is None:
            item.setIcon(COL_NAME, theme_icon("mIconWarning.svg"))
            font = item.font(COL_NAME)
            font.setBold(True)
            item.setFont(COL_NAME, font)
        elif entity.conflicts or override is not None:
            item.setIcon(COL_NAME, theme_icon("mIconSuccess.svg"))
        elif entity.fixes:
            item.setIcon(COL_NAME, theme_icon("mIconInfo.svg"))

    def _apply_filter(self):
        text = self.filter.text().casefold()
        mode = self.show_mode.currentData()
        for index in range(self.entity_tree.topLevelItemCount()):
            group = self.entity_tree.topLevelItem(index)
            visible_children = 0
            for child_index in range(group.childCount()):
                item = group.child(child_index)
                entity = self._entities.get(item.data(COL_NAME, ROLE))
                visible = entity is not None and (not text or text in entity.label.casefold())
                if visible and mode == SHOW_CONFLICTS:
                    visible = bool(entity.conflicts)
                elif visible and mode == SHOW_UNRESOLVED:
                    visible = bool(entity.unresolved) and self.session.entity_override(entity) is None
                item.setHidden(not visible)
                visible_children += visible
            group.setHidden(visible_children == 0)

    def _update_status(self):
        result = self.session.result
        unresolved = len(result.unresolved)
        automatic = sum(1 for change in result.changes if not change.policy)
        kept = sum(1 for change in result.changes if change.policy)
        if self.diff:
            changes = sum(len(entity.changes) for entity in self._entities.values())
            text = tr("{0} item(s) differ, {1} change(s).").format(len(self._entities), changes)
        else:
            parts = [tr("{0} change(s) merged automatically").format(automatic)]
            if kept:
                parts.append(tr("{0} kept by your extent / visibility settings").format(kept))
            if result.conflicts:
                parts.append(tr("{0} conflict(s), {1} to decide").format(len(result.conflicts), unresolved))
            if result.fixes:
                parts.append(tr("{0} reference(s) repaired").format(len(result.fixes)))
            text = " · ".join(parts)
            if unresolved:
                text = "⚠ " + text + ". " + tr("Undecided conflicts keep your version.")
            else:
                text = "✔ " + text + "."
            if self.session.final_text is not None:
                text += " " + tr("The result XML was edited by hand: choices made now are not applied to it.")
        self.status.setText(text)
        self._update_banner()

    def _show_same(self, same):
        """Say so plainly when there is nothing to show, instead of two empty lists."""
        self.splitter.setVisible(not same)
        self.same_label.setVisible(same)
        if not same:
            return
        names = self.session.names
        if self.diff:
            title = names.get("same") or tr("No differences: both versions of the project are the same.")
            left, right = self.side_names()
            details = "{}: {}<br>{}: {}".format(left, html.escape(self._short(names.get("ours", ""))),
                                               right, html.escape(self._short(names.get("theirs", ""))))
        else:
            title = tr("Nothing to merge: both versions of the project are the same.")
            details = ""
        note = tr("Line endings, formatting, attribute order and the save date and author are not counted.")
        self.same_label.setText("<p style='font-size:large'><b>{}</b></p><p>{}</p><p><i>{}</i></p>".format(
            html.escape(title), details, html.escape(note)))

    @staticmethod
    def _short(name):
        """File name of a path (git hands over long temporary paths); other labels unchanged."""
        name = name or ""
        return os.path.basename(name) if os.path.isabs(name) else name

    def _update_banner(self):
        names = self.session.names
        if self.diff:
            mine_name, cloud_name = self.side_names()
            left, right = names.get("ours", ""), names.get("theirs", "")
            self.banner.setText("<b>{}</b>: {} &nbsp;⇄&nbsp; <b>{}</b>: {}".format(
                mine_name, html.escape(self._short(left)), cloud_name, html.escape(self._short(right))))
            self.banner.setToolTip("{}: {}\n{}: {}".format(mine_name, left, cloud_name, right))
            return
        mine = names.get("ours") if self.session.mine_side == OURS else names.get("theirs")
        cloud = names.get("theirs") if self.session.mine_side == OURS else names.get("ours")
        output = names.get("output", "")
        text = "<b>{}</b>: {} &nbsp;⇄&nbsp; <b>{}</b>: {} &nbsp;→&nbsp; <b>{}</b>: {}".format(
            tr("Mine"), html.escape(self._short(mine)), tr("Cloud"), html.escape(self._short(cloud)),
            tr("Result"), html.escape(self._short(output)))
        self.banner.setToolTip("{}: {}\n{}: {}\n{}: {}".format(tr("Mine"), mine or "", tr("Cloud"), cloud or "",
                                                              tr("Result"), output))
        if self.session.mine_side == THEIRS:
            text += "<br><i>{}</i>".format(tr("Rebase in progress: your commits are replayed on top of the cloud; "
                                               "«Mine» is your commit, «Cloud» is the upstream branch."))
        if self.session.base is None:
            text += "<br><i>{}</i>".format(tr("No common version: every difference is shown as a conflict."))
        self.banner.setText(text)

    # ================================================================== #
    #  Selection
    # ================================================================== #
    def _selected_entity_id(self):
        items = self.entity_tree.selectedItems()
        return items[0].data(COL_NAME, ROLE) if items else None

    def _selected_entity(self):
        return self._entities.get(self._selected_entity_id())

    def _iter_entity_items(self):
        for index in range(self.entity_tree.topLevelItemCount()):
            group = self.entity_tree.topLevelItem(index)
            for child_index in range(group.childCount()):
                yield group.child(child_index)

    def _select_entity(self, entity_id):
        for item in self._iter_entity_items():
            if item.data(COL_NAME, ROLE) == entity_id:
                self.entity_tree.setCurrentItem(item)
                item.setSelected(True)
                self.entity_tree.scrollToItem(item)
                return True
        return False

    def _select_first(self, unresolved=False):
        for item in self._iter_entity_items():
            entity = self._entities.get(item.data(COL_NAME, ROLE))
            if item.isHidden() or entity is None:
                continue
            if not unresolved or entity.unresolved:
                self._select_entity(entity.ref.id)
                return
        if unresolved:
            self._select_first(False)

    def go_unresolved(self, step):
        ids = [item.data(COL_NAME, ROLE) for item in self._iter_entity_items()
               if self._entities[item.data(COL_NAME, ROLE)].unresolved
               and self.session.entity_override(self._entities[item.data(COL_NAME, ROLE)]) is None]
        if not ids:
            self.status.setText("✔ " + tr("Nothing left to decide."))
            return
        current = self._selected_entity_id()
        index = ids.index(current) + step if current in ids else (0 if step > 0 else -1)
        self._select_entity(ids[index % len(ids)])

    def _on_entity_selected(self):
        self._show_changes()

    # ================================================================== #
    #  Changes of the selected entity
    # ================================================================== #
    def _location(self, entity, path):
        prefix = len(entity.ref.prefix) if entity.ref.prefix is not None else min(2, len(path))
        return schema.describe_path(path, prefix, self.session.result.layer_names)

    def _show_changes(self):
        entity = self._selected_entity()
        self._updating = True
        self.change_tree.clear()
        if entity is None:
            self._updating = False
            self._show_xml()
            return
        mine_side = self.session.mine_side

        def values_row(values, base_text=None):
            mine_value = values.get("ours" if mine_side == OURS else "theirs")
            cloud_value = values.get("theirs" if mine_side == OURS else "ours")
            return [base_text if base_text is not None else short(values.get("base")), short(mine_value),
                    short(cloud_value)]

        for conflict in entity.conflicts:
            what = {"attr": self._attr_label(conflict.path, conflict.name), "text": tr("text"),
                    "order": tr("order of {0}").format(conflict.name), "element": tr("whole element")}[conflict.kind]
            location = self._location(entity, conflict.path)
            item = QtWidgets.QTreeWidgetItem(self.change_tree, [self._join(location, what)]
                                             + values_row(conflict.values))
            item.setToolTip(CH_NAME, self._join(location, what))
            item.setData(CH_NAME, ROLE, ("conflict", conflict))
            item.setIcon(CH_NAME, theme_icon("mIconSuccess.svg" if conflict.resolved else "mIconWarning.svg"))
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if not self.diff:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            item.setFlags(flags)
            if not self.diff:
                for column, side in ((CH_MINE, self.session.mine_side), (CH_CLOUD, self.session.cloud_side)):
                    item.setCheckState(column, CHECKED if conflict.resolved and conflict.choice == side else UNCHECKED)
            if not conflict.resolved:
                font = item.font(CH_NAME)
                font.setBold(True)
                item.setFont(CH_NAME, font)
            elif conflict.source == "policy":
                item.setToolTip(CH_NAME, tr("Decided by your settings"))
            for column in (CH_BASE, CH_MINE, CH_CLOUD):
                item.setToolTip(column, item.text(column))
        for change in entity.changes:
            location = self._location(entity, change.path)
            if change.kind == "attr":
                what = self._attr_label(change.path, change.name)
            elif change.kind == "text":
                what = tr("text")
            else:
                what = {"added": tr("added"), "removed": tr("removed"), "changed": tr("changed")}[change.action]
            label = self._join(location, what)
            if change.kind == "element":
                cells = ["", "", ""]
                changed_column = 1 if change.side == mine_side else 2
                cells[changed_column] = what
                if change.action == "removed":
                    cells[3 - changed_column] = tr("unchanged")
            else:
                cells = values_row(change.values)
            item = QtWidgets.QTreeWidgetItem(self.change_tree, [label] + cells)
            item.setToolTip(CH_NAME, label)
            item.setData(CH_NAME, ROLE, ("change", change))
            winner = CH_MINE if change.side == mine_side else CH_CLOUD
            font = item.font(winner)
            font.setBold(True)
            item.setFont(winner, font)
            if change.policy:
                loser = CH_CLOUD if winner == CH_MINE else CH_MINE
                font = item.font(loser)
                font.setStrikeOut(True)
                item.setFont(loser, font)
                item.setToolTip(CH_NAME, tr("Kept by your extent / visibility settings"))
            for column in (CH_BASE, CH_MINE, CH_CLOUD):
                if not item.toolTip(column):
                    item.setToolTip(column, item.text(column))
        for fix in entity.fixes:
            item = QtWidgets.QTreeWidgetItem(self.change_tree, [fix.message])
            item.setIcon(CH_NAME, theme_icon("mIconInfo.svg"))
            item.setData(CH_NAME, ROLE, ("fix", fix))
            item.setFirstColumnSpanned(True)
        self._updating = False
        first = self.change_tree.topLevelItem(0)
        if first is not None:
            self.change_tree.setCurrentItem(first)
        else:
            self._show_xml()

    @staticmethod
    def _attr_label(path, name):
        """QGIS stores most settings as <Option name="color" value="..."/>: the value is the setting itself."""
        if name == "value" and schema.step_tag(path[-1]) == "Option":
            return ""
        return tr("attribute {0}").format(name)

    @staticmethod
    def _join(location, what):
        """Deepest steps first matter most: keep the last three steps of a long location."""
        steps = location.split(" ▸ ") if location else []
        if len(steps) > 3:
            steps = ["…"] + steps[-3:]
        return " ▸ ".join(steps + ([what] if what else []))

    def _current_path(self, context=True):
        """Element path whose XML is shown for the current row (``context``: the parent of a leaf)."""
        entity = self._selected_entity()
        item = self.change_tree.currentItem()
        data = item.data(CH_NAME, ROLE) if item is not None else None
        if data and data[0] in ("conflict", "change"):
            path = data[1].path
            if context and data[1].kind in ("attr", "text") and len(path) > 2:
                _base, ours, theirs = self.session.elements(path)
                if not len(ours if ours is not None else theirs if theirs is not None else ()):
                    path = path[:-1]          # a leaf like <Option name="color"/>: show its neighbours too
            return path
        if entity is not None:
            return entity.ref.prefix or (entity.changes[0].path if entity.changes else None)
        return None

    def _on_change_selected(self, *_):
        self._show_xml()

    def _show_xml(self, *_):
        path = self._current_path()
        self.xml_panes["base"][0].setVisible(self.show_base.isChecked() and not self.diff)
        if path is None:
            for _box, edit in self.xml_panes.values():
                edit.setPlainText("")
            self.xml_title.setText("")
            return
        base, ours, theirs = self.session.elements(path)
        mine, cloud = (ours, theirs) if self.session.mine_side == OURS else (theirs, ours)
        cdata = self.session.ours.cdata_tags
        if len(path) <= 1:      # the project root: its attributes, not the whole file
            base, mine, cloud = (None if node is None else node.makeelement(node.tag, dict(node.attrib))
                                 for node in (base, mine, cloud))
        texts = {key: self._capped(fragment(node, cdata))
                 for key, node in (("base", base), ("mine", mine), ("cloud", cloud))}
        for key, (_box, edit) in self.xml_panes.items():
            edit.setPlainText(texts[key] or "<!-- {} -->".format(tr("absent on this side")))
        self.xml_title.setText(schema.describe_path(path, 1, self.session.result.layer_names))
        self.xml_title.setToolTip("/".join(path))
        mine_lines, cloud_lines = texts["mine"].splitlines(), texts["cloud"].splitlines()
        matcher = difflib.SequenceMatcher(None, mine_lines, cloud_lines, autojunk=False)
        marked_mine, marked_cloud = [], []
        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op != "equal":
                marked_mine += range(i1, i2)
                marked_cloud += range(j1, j2)
        color = QtGui.QColor(255, 200, 0, 70)
        self.xml_panes["mine"][1].mark_lines(marked_mine, color)
        self.xml_panes["cloud"][1].mark_lines(marked_cloud, color)
        for key, marked in (("mine", marked_mine), ("cloud", marked_cloud)):
            if marked:
                self._scroll_to(self.xml_panes[key][1], marked[0])

    MAX_XML_LINES = 5000

    @classmethod
    def _capped(cls, text):
        """A huge element (a whole section of a big project) would freeze the window: show its start."""
        lines = text.split("\n", cls.MAX_XML_LINES)
        if len(lines) <= cls.MAX_XML_LINES:
            return text
        return "\n".join(lines[:cls.MAX_XML_LINES]) + "\n<!-- {} -->".format(
            tr("… the rest is not shown: the element is too large."))

    @staticmethod
    def _scroll_to(edit, line):
        block = edit.document().findBlockByNumber(line)
        edit.setTextCursor(QtGui.QTextCursor(block))
        edit.centerCursor()

    # ================================================================== #
    #  Decisions
    # ================================================================== #
    def _exclusive(self, item, column, other_column):
        """Mine / Cloud check boxes behave like radio buttons (both unchecked = automatic)."""
        if item.checkState(column) == CHECKED:
            self._updating = True
            item.setCheckState(other_column, UNCHECKED)
            self._updating = False
            return True
        return False

    def _on_entity_checked(self, item, column):
        if self._updating or column not in (COL_MINE, COL_CLOUD):
            return
        entity = self._entities.get(item.data(COL_NAME, ROLE))
        if entity is None:
            return
        other = COL_CLOUD if column == COL_MINE else COL_MINE
        side = self.session.mine_side if column == COL_MINE else self.session.cloud_side
        if self._exclusive(item, column, other):
            self.session.take_entity(entity, side)
        elif item.checkState(other) != CHECKED:
            self.session.take_entity(entity, None)
        self._rerun.start()

    def _on_change_checked(self, item, column):
        if self._updating or column not in (CH_MINE, CH_CLOUD):
            return
        data = item.data(CH_NAME, ROLE)
        if not data or data[0] != "conflict":
            return
        conflict = data[1]
        other = CH_CLOUD if column == CH_MINE else CH_MINE
        side = self.session.mine_side if column == CH_MINE else self.session.cloud_side
        if self._exclusive(item, column, other):
            self.session.choose(conflict, side)
        elif item.checkState(other) != CHECKED:
            self.session.choose(conflict, None)
        self._rerun.start()

    def take_all(self, who):
        self.session.take_all(self.session.side_of(who))
        self.refresh()

    def reset_choices(self):
        self.session.choices.clear()
        self.session.overrides.clear()
        self.session.final_text = None
        self.refresh()

    def edit_element(self):
        """Hand-edit the XML of the selected element; the edited XML replaces it in the result."""
        if self.diff:
            return
        path = self._current_path()          # the element shown in the XML panes
        if path is None or len(path) < 2:
            QtWidgets.QMessageBox.information(self, self.windowTitle(),
                                              tr("Select a change of a layer, theme, layout or section first."))
            return
        from ..core.merge import find_path
        current = find_path(self.session.result.root, path)
        base, ours, theirs = self.session.elements(path)
        source = current if current is not None else (ours if ours is not None else theirs)
        dialog = XmlEditorDialog(tr("Edit XML: {0}").format(schema.describe_path(path, 1,
                                                                                  self.session.result.layer_names)),
                                 fragment(source, self.session.ours.cdata_tags), self,
                                 hint=tr("This element as it is in the result now. Your text replaces it in the "
                                         "result; the other changes are still merged."), fragment=True)
        if dialog.exec():
            self.session.overrides[path] = xmlio.fragment_to_element(dialog.text())
            self.refresh()

    def edit_result(self):
        text = self.session.result_text()
        dialog = XmlEditorDialog(tr("Result XML"), text, self,
                                 hint=tr("The whole merged project. Edit it only for what the window cannot do: "
                                         "the edited text is saved as is."))
        if dialog.exec() and dialog.text() != text:
            self.session.final_text = dialog.text()
            self._update_status()

    def open_settings(self):
        from .settings_dialog import SettingsDialog
        dialog = SettingsDialog(self.session.settings, self)
        if dialog.exec():
            self.session.settings.update(dialog.values())
            if not self.diff:
                self.silent_box.setChecked(bool(self.session.settings.get("silent", True)))
            self.refresh()

    # ================================================================== #
    #  Finish
    # ================================================================== #
    def _window_name(self):
        return "compare" if self.diff else "merge"

    def done(self, code):
        self._closed = True
        save_window(self, self._window_name())
        super().done(code)

    def save(self):
        unresolved = len(self.session.result.unresolved)
        if unresolved and self.session.final_text is None:
            answer = QtWidgets.QMessageBox.question(
                self, self.windowTitle(),
                tr("{0} conflict(s) are not decided: your version will be kept for them. Save anyway?").format(
                    unresolved))
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        if self.session.settings.get("silent") != self.silent_box.isChecked():
            from ..core import settings as settings_store
            self.session.settings["silent"] = self.silent_box.isChecked()
            stored = settings_store.load()
            stored["silent"] = self.silent_box.isChecked()
            settings_store.save(stored)
        self.accept()
