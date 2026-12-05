"""Qt access for the plugin (qgis.PyQt) and for the external tool (plain PyQt6/PyQt5).

Inside QGIS the plugin uses qgis.PyQt and the QGIS classes. The external tool
started by git uses the same PyQt directly: ``import qgis`` alone takes about
4 s, so the window opens first and QGIS (for its icons) is loaded in the
background by ``load_qgis``. Without QGIS the window falls back to Qt's own
widgets and icons.
"""

import importlib.util
import json
import os
import re
import sys


def _qgis_pyqt():
    """"PyQt6" / "PyQt5": the PyQt QGIS is built with, found without importing QGIS (slow)."""
    try:
        spec = importlib.util.find_spec("qgis")
    except (ImportError, ValueError):
        spec = None
    for folder in (spec.submodule_search_locations or []) if spec else []:
        try:
            with open(os.path.join(folder, "PyQt", "QtCore.py"), encoding="utf-8") as handle:
                return "PyQt5" if "PyQt5" in handle.read() else "PyQt6"
        except OSError:
            continue
    return None


if "qgis" in sys.modules:                       # the plugin, inside QGIS
    from qgis.PyQt import QtCore, QtGui, QtWidgets
elif _qgis_pyqt() == "PyQt5":
    from PyQt5 import QtCore, QtGui, QtWidgets
else:
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PyQt5 import QtCore, QtGui, QtWidgets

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


def inside_qgis():
    """True in the QGIS application itself (the plugin), not in the external tool."""
    if "qgis.core" not in sys.modules:
        return False
    from qgis.core import QgsApplication
    return isinstance(QtWidgets.QApplication.instance(), QgsApplication)


def qgis_loaded():
    return "qgis.core" in sys.modules


def qgis_available():
    return qgis_loaded() or _qgis_pyqt() is not None


def load_qgis():
    """Import QGIS (its library registers the icons). Slow: call it from a background thread."""
    try:
        import qgis.core  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 - no QGIS: Qt icons
        return False


def theme_icon(name):
    """A QGIS theme icon (the active icon theme inside QGIS), or a close Qt standard icon."""
    if qgis_loaded():
        try:
            from qgis.core import QgsApplication
            if inside_qgis():
                if QtCore.QFile.exists(QgsApplication.iconPath(name)):
                    return QgsApplication.getThemeIcon("/" + name)
            else:
                path = ":/images/themes/default/" + name
                if QtCore.QFile.exists(path):
                    return QtGui.QIcon(path)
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
    """QgsFilterLineEdit (search icon, clear button) inside QGIS."""
    if inside_qgis():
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
    """The QApplication of the external tool, dressed like QGIS (see ``apply_appearance``)."""
    app = QtWidgets.QApplication.instance()
    if app is not None:
        return app
    app = QtWidgets.QApplication(argv)
    apply_appearance(app)
    _install_qt_translation(app)
    return app


# --------------------------------------------------------------------------- #
#  The look of QGIS in the external tool
#
#  Git starts the tool as a separate program: it cannot see the interface theme
#  of the running QGIS. The plugin saves it (style, colour scheme, palette,
#  font, stylesheet) in the settings folder, and the tool applies it.
# --------------------------------------------------------------------------- #
THEME_FILE = "qgis-theme.json"
STYLESHEET_ENV = "QGS_RESOLVER_STYLESHEET"      # set by --stylesheet: a .qss file to use instead
_GROUPS = ("Active", "Inactive", "Disabled")
_ROLES = ("Window", "WindowText", "Base", "AlternateBase", "ToolTipBase", "ToolTipText", "PlaceholderText", "Text",
          "Button", "ButtonText", "BrightText", "Light", "Midlight", "Dark", "Mid", "Shadow", "Highlight",
          "HighlightedText", "Link", "LinkVisited", "Accent")


def _enum(owner, scope, name):
    """``owner.scope.name`` (PyQt6) or ``owner.name`` (PyQt5); None when this Qt does not have it."""
    container = getattr(owner, scope, owner)
    return getattr(container, name, None)


def _theme_path():
    from ..core.settings import config_dir
    return os.path.join(config_dir(), THEME_FILE)


def _color_scheme_name(app):
    hints = app.styleHints()
    scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else None
    return getattr(scheme, "name", None) if scheme is not None else None


def export_qgis_theme():
    """Save the current look of QGIS for the external tool. Called by the plugin, inside QGIS."""
    app = QtWidgets.QApplication.instance()
    if app is None:
        return False
    palette = app.palette()
    colors = {}
    for group_name in _GROUPS:
        group = _enum(QtGui.QPalette, "ColorGroup", group_name)
        for role_name in _ROLES:
            role = _enum(QtGui.QPalette, "ColorRole", role_name)
            if group is not None and role is not None:
                colors.setdefault(group_name, {})[role_name] = palette.color(group, role).name(
                    _enum(QtGui.QColor, "NameFormat", "HexArgb"))
    theme = ""
    try:
        from qgis.core import QgsApplication
        theme = QgsApplication.themeName()
    except Exception:  # noqa: BLE001
        pass
    data = {"theme": theme, "style": app.style().name(), "color_scheme": _color_scheme_name(app),
            "font": app.font().toString(), "palette": colors, "stylesheet": app.styleSheet()}
    text = json.dumps(data, ensure_ascii=False, indent=1)
    path = _theme_path()
    try:
        with open(path, encoding="utf-8") as handle:
            if handle.read() == text:
                return True
    except OSError:
        pass
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
    except OSError:
        return False
    return True


_URL = re.compile(r"""url\(\s*(['"]?)([^'")]+)\1\s*\)""")


def _absolute_urls(sheet, folder):
    """Relative url(...) of a stylesheet file point to its folder, not to the current one."""
    def fix(match):
        target = match.group(2).strip()
        if target.startswith((":", "/", "\\")) or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target):
            return match.group(0)            # resource, absolute path, drive letter or scheme
        return 'url("{}")'.format(os.path.join(folder, target).replace("\\", "/"))
    return _URL.sub(fix, sheet)


def apply_appearance(app):
    """``--stylesheet`` file if given; else the saved QGIS theme (unless switched off in the settings)."""
    sheet_file = os.environ.get(STYLESHEET_ENV)
    if sheet_file:
        try:
            with open(sheet_file, encoding="utf-8") as handle:
                sheet = handle.read()
        except OSError:
            return
        app.setStyleSheet(_absolute_urls(sheet, os.path.dirname(os.path.abspath(sheet_file))))
        return
    from ..core.settings import load
    if load().get("appearance") != "qgis":
        return
    try:
        with open(_theme_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return
    style = data.get("style")
    if style:
        app.setStyle(style)
    scheme = _enum(QtCore.Qt, "ColorScheme", data.get("color_scheme") or "")
    hints = app.styleHints()
    if scheme is not None and hasattr(hints, "setColorScheme"):
        hints.setColorScheme(scheme)
    # the palette goes in before the stylesheet: Qt bakes it into widgets when it polishes them
    palette = app.palette()
    for group_name, roles in (data.get("palette") or {}).items():
        group = _enum(QtGui.QPalette, "ColorGroup", group_name)
        for role_name, value in roles.items():
            role = _enum(QtGui.QPalette, "ColorRole", role_name)
            if group is not None and role is not None:
                palette.setColor(group, role, QtGui.QColor(value))
    app.setPalette(palette)
    font = QtGui.QFont()
    if data.get("font") and font.fromString(data["font"]):
        app.setFont(font)
    if data.get("stylesheet"):
        app.setStyleSheet(data["stylesheet"])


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
