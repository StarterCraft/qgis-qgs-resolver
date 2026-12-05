"""Qt access for the plugin (qgis.PyQt) and for the external tool (qgis.PyQt or plain PyQt6/PyQt5).

Inside QGIS and with the generated launcher the QGIS classes are available
(QGIS icons, QgsFilterLineEdit); with a plain PyQt the window falls back to
Qt's own widgets and icons.
"""

import os

try:
    from qgis.PyQt import QtCore, QtGui, QtWidgets
    HAS_QGIS = True
except ImportError:  # external tool without QGIS
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PyQt5 import QtCore, QtGui, QtWidgets
    HAS_QGIS = False

Qt = QtCore.Qt
QAction = getattr(QtGui, "QAction", None) or QtWidgets.QAction
QShortcut = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut
PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_FALLBACK = {
    "mIconWarning.svg": "SP_MessageBoxWarning",
    "mIconSuccess.svg": "SP_DialogApplyButton",
    "mActionOptions.svg": "SP_FileDialogDetailedView",
    "mActionArrowUp.svg": "SP_ArrowUp",
    "mActionArrowDown.svg": "SP_ArrowDown",
    "mActionFileSave.svg": "SP_DialogSaveButton",
    "mActionToggleEditing.svg": "SP_FileDialogContentsView",
    "mIconInfo.svg": "SP_MessageBoxInformation",
    "mActionExpandTree.svg": "SP_ArrowDown",
    "mActionCollapseTree.svg": "SP_ArrowRight",
    "mActionFileOpen.svg": "SP_DialogOpenButton",
}


def theme_icon(name):
    """A QGIS theme icon, or a close Qt standard icon outside QGIS."""
    if HAS_QGIS:
        try:
            from qgis.core import QgsApplication
            if QtCore.QFile.exists(QgsApplication.iconPath(name)):
                return QgsApplication.getThemeIcon("/" + name)
        except Exception:  # noqa: BLE001 - QGIS without resources: use Qt icons
            pass
    app = QtWidgets.QApplication.instance()
    standard = _FALLBACK.get(name)
    if app is not None and standard:
        pixmap = getattr(QtWidgets.QStyle.StandardPixmap, standard, None)
        if pixmap is not None:
            return app.style().standardIcon(pixmap)
    return QtGui.QIcon()


def plugin_icon():
    return QtGui.QIcon(os.path.join(PLUGIN_DIR, "icon.svg"))


def filter_line_edit(parent, placeholder):
    """QgsFilterLineEdit (search icon, clear button) when available."""
    if HAS_QGIS:
        try:
            from qgis.gui import QgsFilterLineEdit
            edit = QgsFilterLineEdit(parent)
            edit.setShowSearchIcon(True)
            edit.setPlaceholderText(placeholder)
            return edit
        except Exception:  # noqa: BLE001
            pass
    edit = QtWidgets.QLineEdit(parent)
    edit.setClearButtonEnabled(True)
    edit.setPlaceholderText(placeholder)
    return edit


def _window_store():
    from ..core.settings import config_dir
    return QtCore.QSettings(os.path.join(config_dir(), "windows.ini"), QtCore.QSettings.Format.IniFormat)


def _screen_rect(widget):
    """Available geometry of the screen the window opens on (its parent's, else the cursor's)."""
    parent = widget.parentWidget()
    screen = parent.screen() if parent is not None and parent.isVisible() else None
    if screen is None:
        screen = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or QtGui.QGuiApplication.primaryScreen()
    return screen.availableGeometry()


def fit_to_screen(widget, width, height):
    """Preferred size, but never larger than 90 % of the screen (Windows scaling makes 1250 px huge)."""
    area = _screen_rect(widget)
    width = min(width, int(area.width() * 0.9))
    height = min(height, int(area.height() * 0.9))
    widget.resize(width, height)
    widget.move(area.left() + (area.width() - width) // 2, area.top() + (area.height() - height) // 2)


def restore_window(widget, name, width, height):
    """Size and place of ``name`` from the last run, clamped to the screen; else ``fit_to_screen``."""
    fit_to_screen(widget, width, height)
    try:
        data = _window_store().value(name + "/geometry")
    except Exception:  # noqa: BLE001 - a broken ini file must not stop the window
        data = None
    if not data or not widget.restoreGeometry(data):
        return
    area = _screen_rect(widget)
    frame = widget.frameGeometry()
    if not area.intersects(frame) or frame.width() > area.width() or frame.height() > area.height():
        fit_to_screen(widget, width, height)       # saved on a screen that is gone or smaller


def save_window(widget, name):
    try:
        store = _window_store()
        store.setValue(name + "/geometry", widget.saveGeometry())
        store.sync()
    except Exception:  # noqa: BLE001
        pass


def application(argv):
    """The QApplication of the external tool (QgsApplication when QGIS is there, for its icons)."""
    app = QtWidgets.QApplication.instance()
    if app is not None:
        return app
    if HAS_QGIS:
        try:
            from qgis.core import QgsApplication
            prefix = os.environ.get("QGIS_PREFIX_PATH")
            if prefix:
                QgsApplication.setPrefixPath(prefix, True)
            app = QgsApplication(argv, True)
        except Exception:  # noqa: BLE001
            app = None
    if app is None:
        app = QtWidgets.QApplication(argv)
    _install_qt_translation(app)
    return app


def _install_qt_translation(app):
    """Translated standard buttons (Cancel, Yes...) outside QGIS, which does it itself."""
    from ..core.i18n import language
    if language() == "en":
        return
    translator = QtCore.QTranslator(app)
    library_info = QtCore.QLibraryInfo
    location = getattr(library_info, "path", None)
    try:
        folder = location(library_info.LibraryPath.TranslationsPath) if location else \
            library_info.location(library_info.TranslationsPath)
    except AttributeError:
        return
    if translator.load("qtbase_" + language(), folder):
        app.installTranslator(translator)
        app._qgs_resolver_translator = translator


def gui_available():
    import sys
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) \
            and not os.environ.get("QT_QPA_PLATFORM"):
        return False
    return True
