"""Settings: default decisions (extent, visibility, other conflicts), silent mode, Git integration."""

from ..core import gitutil
from ..core import settings as settings_store
from ..core.i18n import tr
from .qt import Qt, QtWidgets, plugin_icon


class SettingsDialog(QtWidgets.QDialog):

    def __init__(self, current=None, parent=None, repo=None):
        super().__init__(parent)
        self.repo = repo
        self.setWindowTitle(tr("QGS Resolver — settings"))
        self.setWindowIcon(plugin_icon())
        self.setMinimumWidth(620)
        values = dict(settings_store.DEFAULTS)
        values.update(current or settings_store.load())
        layout = QtWidgets.QVBoxLayout(self)

        # ---- default decisions ----------------------------------------- #
        decisions = QtWidgets.QGroupBox(tr("When both sides changed it"), self)
        form = QtWidgets.QFormLayout(decisions)
        self.extent = self._combo(values["extent"], [
            ("mine", tr("Keep my extent")), ("cloud", tr("Take the extent from the cloud")),
            ("merge", tr("Merge normally (ask on conflict)"))])
        form.addRow(tr("Map extent:"), self.extent)
        self.visibility = self._combo(values["visibility"], [
            ("mine", tr("Keep my check boxes")), ("cloud", tr("Take them from the cloud")),
            ("merge", tr("Merge normally (ask on conflict)"))])
        form.addRow(tr("Layer visibility and expanded groups:"), self.visibility)
        self.other = self._combo(values["other"], [
            ("ask", tr("Ask me")), ("mine", tr("Keep mine")), ("cloud", tr("Take the cloud version"))])
        form.addRow(tr("Any other conflict:"), self.other)
        self.auxiliary = self._combo(values["auxiliary"], [("mine", tr("Mine")), ("cloud", tr("Cloud"))])
        self.auxiliary.setToolTip(tr("Binary files saved with the project: git cannot merge them, so the whole file "
                                     "is taken from one side."))
        form.addRow(tr("Attachments (.qgz data, _attachments.zip):"), self.auxiliary)
        note = QtWidgets.QLabel(tr("Extent and check boxes are personal view state: with «Keep mine» your map does "
                                   "not jump after a pull. Layers, styles, themes and layouts are always merged."),
                                decisions)
        note.setWordWrap(True)
        note.setEnabled(False)
        form.addRow(note)
        layout.addWidget(decisions)

        # ---- behaviour -------------------------------------------------- #
        behaviour = QtWidgets.QGroupBox(tr("Behaviour"), self)
        box = QtWidgets.QVBoxLayout(behaviour)
        self.silent = QtWidgets.QCheckBox(tr("Resolve silently when nothing needs a decision"), behaviour)
        self.silent.setChecked(values["silent"])
        self.silent.setToolTip(tr("No contradictions left after applying the settings above: the result is "
                                  "written without showing the window."))
        box.addWidget(self.silent)
        self.driver_gui = QtWidgets.QCheckBox(tr("During git pull / merge, open the window when a decision is needed "
                                                 "(otherwise the file is left as a conflict)"), behaviour)
        self.driver_gui.setChecked(values["driver_gui"])
        box.addWidget(self.driver_gui)
        self.repair = QtWidgets.QCheckBox(tr("Repair references to removed layers after merging"), behaviour)
        self.repair.setChecked(values["repair"])
        box.addWidget(self.repair)
        self.appearance = QtWidgets.QCheckBox(tr("Windows opened by git look like QGIS (its interface theme)"),
                                              behaviour)
        self.appearance.setChecked(values["appearance"] == "qgis")
        self.appearance.setToolTip(tr("QGIS saves its theme (colours, style, font) each time the plugin starts. "
                                      "Off: the system look. A stylesheet can also be given with --stylesheet."))
        box.addWidget(self.appearance)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel(tr("Language:"), behaviour))
        self.language = self._combo(values["language"], [("auto", tr("Like QGIS / the system")),
                                                         ("en", "English"), ("ru", "Русский")])
        row.addWidget(self.language)
        row.addStretch(1)
        box.addLayout(row)
        layout.addWidget(behaviour)

        # ---- git integration -------------------------------------------- #
        git_box = QtWidgets.QGroupBox(tr("Git integration"), self)
        git_layout = QtWidgets.QVBoxLayout(git_box)
        self.git_state = QtWidgets.QLabel(git_box)
        self.git_state.setWordWrap(True)
        git_layout.addWidget(self.git_state)
        buttons = QtWidgets.QHBoxLayout()
        self.install_global = QtWidgets.QPushButton(tr("Install for all my repositories"), git_box)
        self.install_global.clicked.connect(lambda: self._install(None))
        buttons.addWidget(self.install_global)
        self.install_repo = QtWidgets.QPushButton(tr("Install for one repository…"), git_box)
        self.install_repo.clicked.connect(self._choose_repo)
        buttons.addWidget(self.install_repo)
        buttons.addStretch(1)
        git_layout.addLayout(buttons)
        self.default_tool = QtWidgets.QCheckBox(tr("Also make it the default git mergetool / difftool"), git_box)
        git_layout.addWidget(self.default_tool)
        self.report = QtWidgets.QPlainTextEdit(git_box)
        self.report.setReadOnly(True)
        self.report.setMaximumHeight(110)
        self.report.setVisible(False)
        git_layout.addWidget(self.report)
        layout.addWidget(git_box)
        self._update_git_state()

        dialog_buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
            | QtWidgets.QDialogButtonBox.StandardButton.RestoreDefaults, self)
        dialog_buttons.accepted.connect(self.accept)
        dialog_buttons.rejected.connect(self.reject)
        dialog_buttons.button(QtWidgets.QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._defaults)
        layout.addWidget(dialog_buttons)

    def _combo(self, value, items):
        combo = QtWidgets.QComboBox(self)
        for data, label in items:
            combo.addItem(label, data)
        index = combo.findData(value)
        combo.setCurrentIndex(max(0, index))
        return combo

    def _defaults(self):
        defaults = settings_store.DEFAULTS
        for name in ("extent", "visibility", "other", "auxiliary", "language"):
            combo = getattr(self, name)
            combo.setCurrentIndex(max(0, combo.findData(defaults[name])))
        self.silent.setChecked(defaults["silent"])
        self.driver_gui.setChecked(defaults["driver_gui"])
        self.repair.setChecked(defaults["repair"])
        self.appearance.setChecked(defaults["appearance"] == "qgis")

    def values(self):
        return {
            "extent": self.extent.currentData(), "visibility": self.visibility.currentData(),
            "other": self.other.currentData(), "auxiliary": self.auxiliary.currentData(),
            "language": self.language.currentData(), "silent": self.silent.isChecked(),
            "driver_gui": self.driver_gui.isChecked(), "repair": self.repair.isChecked(),
            "appearance": "qgis" if self.appearance.isChecked() else "system",
        }

    def accept(self):
        stored = settings_store.load()
        stored.update(self.values())
        settings_store.save(stored)
        super().accept()

    # ------------------------------------------------------------------ #
    def _update_git_state(self):
        try:
            gitutil.run_git(["--version"])
        except gitutil.GitError:
            self.git_state.setText(tr("git was not found in PATH."))
            self.install_global.setEnabled(False)
            self.install_repo.setEnabled(False)
            return
        if gitutil.installed(self.repo):
            self.git_state.setText("✔ " + tr("The merge driver is installed: QGIS projects are merged automatically "
                                             "during pull / merge / rebase."))
        else:
            self.git_state.setText(tr("Not installed yet. The merge driver lets git merge *.qgs / *.qgz itself, in any "
                                      "Git client; it also registers the «qgs» mergetool and difftool."))

    def _choose_repo(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Repository folder"), self.repo or "")
        if folder:
            root = gitutil.repo_root(folder)
            if root is None:
                QtWidgets.QMessageBox.warning(self, self.windowTitle(), tr("This folder is not in a git repository."))
                return
            self._install(root)

    def _install(self, repo):
        QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            lines = gitutil.install(repo, self.default_tool.isChecked())
        except gitutil.GitError as error:
            lines = ["⚠ " + str(error)]
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.report.setPlainText("\n".join(lines))
        self.report.setVisible(True)
        self.repo = repo or self.repo
        self._update_git_state()
