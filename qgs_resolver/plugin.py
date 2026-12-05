"""QGIS side: menu actions, a message when an opened project has a git conflict, reload after resolving."""

import os

from qgis.core import Qgis, QgsProject
from qgis.PyQt.QtWidgets import QMessageBox, QPushButton

from . import app
from .core import gitutil
from .core.i18n import tr
from .ui.qt import QAction, QtCore, QtWidgets, export_qgis_theme, plugin_icon, theme_icon

MENU = "&QGS Resolver"


def _message_level(name):
    enum = getattr(Qgis, "MessageLevel", None)
    return getattr(enum, name) if enum is not None and hasattr(enum, name) else getattr(Qgis, name)


def _in_git_tree(path):
    """Cheap check (no git process) that ``path`` is inside a working tree."""
    folder = os.path.dirname(os.path.abspath(path))
    while True:
        if os.path.exists(os.path.join(folder, ".git")):
            return True
        parent = os.path.dirname(folder)
        if parent == folder:
            return False
        folder = parent


class ResolverPlugin:

    def __init__(self, iface):
        self.iface = iface
        self.actions = []
        self.toolbar_action = None

    def initGui(self):
        main = self.iface.mainWindow()
        self.toolbar_action = QAction(plugin_icon(), tr("Resolve a project conflict…"), main)
        self.toolbar_action.setToolTip(tr("QGS Resolver: merge the versions of a QGIS project kept in git"))
        self.toolbar_action.triggered.connect(self.resolve)
        compare = QAction(theme_icon("mActionCompareProjects.svg"), tr("Compare the project with its last commit…"),
                          main)
        compare.triggered.connect(self.compare)
        settings = QAction(theme_icon("mActionOptions.svg"), tr("Settings and Git integration…"), main)
        settings.triggered.connect(self.settings)
        self.actions = [self.toolbar_action, compare, settings]
        for action in self.actions:
            self.iface.addPluginToMenu(MENU, action)
        self.iface.addToolBarIcon(self.toolbar_action)
        self.iface.projectRead.connect(self._check_opened_project)
        # the theme is applied while QGIS starts (other plugins too): save it once everything is loaded
        self.iface.initializationCompleted.connect(self._export_theme)
        QtCore.QTimer.singleShot(0, self._export_theme)        # plugin enabled / reloaded in a running QGIS

    def unload(self):
        for signal, slot in ((self.iface.projectRead, self._check_opened_project),
                             (self.iface.initializationCompleted, self._export_theme)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        for action in self.actions:
            self.iface.removePluginMenu(MENU, action)
        if self.toolbar_action is not None:
            self.iface.removeToolBarIcon(self.toolbar_action)
        self.actions = []

    # ------------------------------------------------------------------ #
    @staticmethod
    def _export_theme():
        """Save the interface theme for the windows git opens (a separate program)."""
        try:
            export_qgis_theme()
        except Exception:  # noqa: BLE001 - never disturb QGIS for the look of another program
            pass

    def _project_path(self, conflicted_only=False):
        path = QgsProject.instance().fileName()
        if path and os.path.exists(path) and _in_git_tree(path):
            repo = gitutil.repo_root(path)
            if repo and (not conflicted_only or gitutil.is_conflicted(repo, path)):
                return path
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(self.iface.mainWindow(), tr("QGIS project"),
                                                              os.path.dirname(path or ""),
                                                              tr("QGIS projects (*.qgs *.qgz)"))
        return path or None

    def resolve(self):
        self._export_theme()
        path = self._project_path(conflicted_only=True)
        if not path:
            return
        settings = app.load_settings()
        try:
            code = app.resolve_in_repo(path, settings, self.iface.mainWindow())
        except gitutil.GitError as error:      # e.g. Git LFS could not download a version
            QMessageBox.warning(self.iface.mainWindow(), "QGS Resolver", str(error))
            return
        if code is None:
            QMessageBox.information(self.iface.mainWindow(), "QGS Resolver",
                                    tr("{0} has no git conflict.").format(path))
            return
        if code == app.EXIT_OK:
            self.iface.messageBar().pushMessage("QGS Resolver", tr("Conflict resolved and marked as resolved in git."),
                                                _message_level("Success"), 5)
            self._offer_reload(path)

    def compare(self):
        self._export_theme()
        path = self._project_path()
        if not path:
            return
        if QgsProject.instance().fileName() == path and QgsProject.instance().isDirty():
            self.iface.messageBar().pushMessage("QGS Resolver", tr("Unsaved changes are not compared: save the project "
                                                                   "first to include them."), _message_level("Info"), 6)
        try:
            code = app.compare_with_head(path, app.load_settings(), self.iface.mainWindow())
        except gitutil.GitError as error:
            QMessageBox.warning(self.iface.mainWindow(), "QGS Resolver", str(error))
            return
        if code is None:
            QMessageBox.information(self.iface.mainWindow(), "QGS Resolver",
                                    tr("{0} is not committed in a git repository.").format(path))

    def settings(self):
        from .ui.settings_dialog import SettingsDialog
        path = QgsProject.instance().fileName()
        repo = gitutil.repo_root(path) if path and _in_git_tree(path) else None
        SettingsDialog(None, self.iface.mainWindow(), repo).exec()

    # ------------------------------------------------------------------ #
    def _offer_reload(self, path):
        project = QgsProject.instance()
        if os.path.normcase(os.path.abspath(project.fileName() or "")) != os.path.normcase(os.path.abspath(path)):
            return
        answer = QMessageBox.question(self.iface.mainWindow(), "QGS Resolver",
                                      tr("The open project was merged on disk. Reload it now?"))
        if answer == QMessageBox.StandardButton.Yes:
            self.iface.addProject(path)

    def _check_opened_project(self):
        self._export_theme()        # a theme switched at runtime is picked up here too
        path = QgsProject.instance().fileName()
        if not path or not _in_git_tree(path):
            return
        repo = gitutil.repo_root(path)
        if not repo or not gitutil.is_conflicted(repo, path):
            return
        bar = self.iface.messageBar()
        widget = bar.createMessage("QGS Resolver", tr("This project has an unresolved git conflict: you are looking at "
                                                      "your version only."))
        button = QPushButton(tr("Resolve…"), widget)

        def run():
            bar.popWidget(widget)
            self.resolve()

        button.clicked.connect(run)
        widget.layout().addWidget(button)
        bar.pushWidget(widget, _message_level("Warning"), 0)
