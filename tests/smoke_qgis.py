r"""Smoke test inside QGIS: merged projects load, the windows work, the plugin loads.

    "C:\Program Files\QGIS 4.x\bin\python-qgis.bat" tests\smoke_qgis.py [screenshot folder]

Set QT_QPA_FONTDIR=C:/Windows/Fonts for readable text in the screenshots.
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QGS_RESOLVER_CONFIG"] = tempfile.mkdtemp()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None

from qgis.core import QgsApplication, QgsProject  # noqa: E402

app = QgsApplication([], True, tempfile.mkdtemp())
app.initQgis()

from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal  # noqa: E402
from qgis.PyQt.QtWidgets import QMainWindow  # noqa: E402
from qgis.gui import QgsMessageBar  # noqa: E402

from qgs_resolver.core import settings, xmlio  # noqa: E402
from qgs_resolver.core.merge import THEIRS  # noqa: E402
from qgs_resolver.core.session import MODE_DIFF, Session  # noqa: E402
from qgs_resolver.ui.main_window import COL_CLOUD, CH_CLOUD, ResolverDialog  # noqa: E402
from qgs_resolver.ui.settings_dialog import SettingsDialog  # noqa: E402
from qgs_resolver.ui.xml_editor import XmlEditorDialog  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data")
failures = []


def check(condition, message):
    print(("ok   " if condition else "FAIL ") + message)
    if not condition:
        failures.append(message)


def shot(widget, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        widget.grab().save(os.path.join(SHOTS, name + ".png"))


def make_session(scenario, mode="merge", **overrides):
    values = dict(settings.DEFAULTS)
    values.update(overrides)
    docs = [xmlio.read_file(os.path.join(DATA, scenario, name + ".qgs")) for name in ("base", "mine", "cloud")]
    names = {"base": "base.qgs", "ours": "mine.qgs", "theirs": "cloud.qgs", "output": "project.qgs"}
    if mode == MODE_DIFF:
        return Session(docs[0], docs[0], docs[2], values, mode=mode, names=names)
    return Session(*docs, values, names=names)


def open_dialog(session, **options):
    """The window opens at once; the merge runs in the background: wait for the content."""
    import time
    dialog = ResolverDialog(session, **options)
    dialog.show()
    deadline = time.time() + 60
    while dialog._loading is not None and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return dialog


# ---- 1. merged projects load in QGIS ------------------------------------------ #
for scenario in ("clean", "conflict", "view"):
    session = make_session(scenario)
    result = session.run()
    for conflict in result.unresolved:
        session.choose(conflict, THEIRS)
    out = os.path.join(DATA, scenario, "merged.qgs")      # next to the .geojson files
    session.write(out)
    project = QgsProject.instance()
    project.clear()
    ok = project.read(out)
    layers = sorted(layer.name() for layer in project.mapLayers().values())
    valid = all(layer.isValid() for layer in project.mapLayers().values())
    check(ok and valid, "{}: merged project loads, layers {}".format(scenario, layers))
    tree = sorted(node.name() for node in project.layerTreeRoot().findLayers())
    check(tree == layers, "{}: every layer is in the layer tree".format(scenario))
    themes = sorted(project.mapThemeCollection().mapThemes())
    print("     themes:", themes)
    if scenario == "clean":
        check("parks" in layers and "Rivers (main)" in layers and "Water" in themes, "clean: both sides present")
    if scenario == "conflict":
        check("rivers" not in layers, "conflict: layer removed in the cloud is gone")
        record = project.mapThemeCollection().mapThemeState("Roads only")
        check(len(record.layerRecords()) == 2, "conflict: theme repaired")
    project.clear()
    os.remove(out)

# ---- 2. the window --------------------------------------------------------- #
session = make_session("conflict")
dialog = open_dialog(session)
check(len(session.result.unresolved) == 1, "window: one conflict to decide")
current = dialog.entity_tree.selectedItems()
check(bool(current) and "buildings" in current[0].text(0), "window: opens on the layer to decide")
shot(dialog, "1-merge-conflict")

# decide with the check box of the conflict row
row = None
for index in range(dialog.change_tree.topLevelItemCount()):
    item = dialog.change_tree.topLevelItem(index)
    data = item.data(0, Qt.ItemDataRole.UserRole)
    if data and data[0] == "conflict" and not data[1].resolved:
        row = item
check(row is not None, "window: conflict row present")
row.setCheckState(CH_CLOUD, Qt.CheckState.Checked)
app.processEvents()
QTimer.singleShot(0, lambda: None)
app.processEvents()
check(not session.result.unresolved, "window: Cloud check box resolves the conflict")
dialog.change_tree.setCurrentItem(dialog.change_tree.topLevelItem(0))
app.processEvents()
shot(dialog, "2-merge-decided")

# whole-entity check box in the left tree
session.choices.clear()
dialog.refresh()
for item in dialog._iter_entity_items():
    if "buildings" in item.text(0):
        item.setCheckState(COL_CLOUD, Qt.CheckState.Checked)
app.processEvents()
app.processEvents()
check(not session.result.unresolved, "window: taking the whole layer from the cloud resolves it")
dialog.close()

# view scenario: kept by policy
view = open_dialog(make_session("view"))
view.show_mode.setCurrentIndex(0)
for item in view._iter_entity_items():
    if item.data(0, Qt.ItemDataRole.UserRole) == "section:layer-tree-group":
        view.entity_tree.setCurrentItem(item)
app.processEvents()
shot(view, "3-view-policies")
view.close()

# diff
diff = open_dialog(make_session("clean", MODE_DIFF))
check(diff.entity_tree.topLevelItemCount() >= 3, "diff window lists the groups")
shot(diff, "4-diff")
diff.close()

# deferred: the window shows progress first, then reads the versions in the background
def raw(scenario, name):
    with open(os.path.join(DATA, scenario, name + ".qgs"), "rb") as handle:
        return handle.read()


deferred = Session.deferred({"base": raw("clean", "base"), "ours": raw("clean", "mine"),
                             "theirs": raw("clean", "cloud")}, dict(settings.DEFAULTS))
waiting = ResolverDialog(deferred)
waiting.show()
app.processEvents()
check(waiting._loading is not None and waiting._loading.isVisible(), "deferred: the window shows progress first")
waiting.close()
deferred = Session.deferred({"base": raw("clean", "base"), "ours": raw("clean", "mine"),
                             "theirs": raw("clean", "cloud")}, dict(settings.DEFAULTS))
loaded = open_dialog(deferred)
check(loaded._loading is None and deferred.result is not None and loaded.entity_tree.topLevelItemCount() >= 2,
      "deferred: content shown once read")
loaded.close()

# compare with the last commit when only the line endings differ: say there are no differences
same_text = raw("clean", "base").replace(b"\r\n", b"\n")
same = Session.deferred({"base": same_text, "ours": same_text, "theirs": same_text.replace(b"\n", b"\r\n")},
                        dict(settings.DEFAULTS), mode=MODE_DIFF,
                        names={"ours": "1efde36 «Merge a/b» (someone, 05.12.2026 22:52)", "theirs": "C:/x/project.qgs",
                               "same": "No differences at all"})
same_window = open_dialog(same)
check(same_window.same_label.isVisible() and not same_window.splitter.isVisible()
      and "No differences at all" in same_window.same_label.text()
      and "Merge a/b" in same_window.same_label.text() and "C:/x" not in same_window.same_label.text(),
      "diff: identical versions say so instead of showing empty lists")
shot(same_window, "4-same")
same_window.close()
check(not diff.same_label.isVisible(), "diff: the no-difference note is hidden when there are differences")
broken = raw("clean", "mine").replace(b"</qgis>", b"")
fixed = []


def fixer(data, name, parent, error):
    fixed.append(name)
    return xmlio.parse_bytes(raw("clean", "mine"))


repaired = open_dialog(Session.deferred({"base": raw("clean", "base"), "ours": broken,
                                         "theirs": raw("clean", "cloud")}, dict(settings.DEFAULTS)), fixer=fixer)
check(len(fixed) == 1 and repaired.session.result is not None,
      "deferred: a broken version goes to the fixer ({})".format(fixed))
repaired.close()
clean = open_dialog(Session.deferred({"base": raw("clean", "base"), "ours": raw("clean", "mine"),
                                      "theirs": raw("clean", "cloud")}, dict(settings.DEFAULTS)),
                    accept_when_clean=True)
app.processEvents()
check(clean.result() == 1, "deferred: nothing to decide closes the mergetool window by itself")

# ---- the look of QGIS for the external tool ---------------------------------- #
from qgs_resolver.ui import qt as qt_module  # noqa: E402

app.setStyleSheet("QLabel { color: #ff0000; }")
check(qt_module.export_qgis_theme(), "theme: QGIS look saved")
app.setStyleSheet("")
qt_module.apply_appearance(app)
check(app.styleSheet() == "QLabel { color: #ff0000; }", "theme: saved look applied to the tool")
sheet_dir = tempfile.mkdtemp()
with open(os.path.join(sheet_dir, "my.qss"), "w", encoding="utf-8") as handle:
    handle.write('QCheckBox::indicator { image: url(icons/box.svg); } QLabel { background: url(":/x.svg"); }')
os.environ[qt_module.STYLESHEET_ENV] = os.path.join(sheet_dir, "my.qss")
qt_module.apply_appearance(app)
del os.environ[qt_module.STYLESHEET_ENV]
expected = 'url("{}/icons/box.svg")'.format(sheet_dir.replace("\\", "/"))
check(expected in app.styleSheet() and 'url(":/x.svg")' in app.styleSheet(),
      "theme: --stylesheet with relative images ({})".format(app.styleSheet()[:90]))
app.setStyleSheet("")

# ---- 3. dialogs ---------------------------------------------------------------- #
settings_dialog = SettingsDialog(dict(settings.DEFAULTS))
settings_dialog.show()
app.processEvents()
shot(settings_dialog, "5-settings")
settings_dialog.close()

broken = open(os.path.join(DATA, "conflict", "mine.qgs"), encoding="utf-8").read().replace(
    "  <relations/>", "<<<<<<< HEAD\n  <relations/>\n=======\n  <relations></relations>\n>>>>>>> origin/main", 1)
try:
    xmlio.parse_text(broken)
    error = None
except xmlio.XmlError as parse_error:
    error = parse_error
check(error is not None and error.line > 0, "broken XML reports line {}".format(error.line if error else "?"))
editor = XmlEditorDialog("Cannot read mine.qgs", broken, error=error, hint="This version of the project is not valid XML.")
editor.show()
app.processEvents()
app.processEvents()
shot(editor, "6-xml-editor")
editor.close()

# ---- 4. the plugin loads ------------------------------------------------------- #


class FakeIface(QObject):
    projectRead = pyqtSignal()
    initializationCompleted = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.window = QMainWindow()
        self.bar = QgsMessageBar(self.window)
        self.menus = []

    def mainWindow(self):
        return self.window

    def messageBar(self):
        return self.bar

    def addPluginToMenu(self, menu, action):
        self.menus.append(action.text())

    def removePluginMenu(self, menu, action):
        self.menus.remove(action.text())

    def addToolBarIcon(self, action):
        pass

    def removeToolBarIcon(self, action):
        pass


import qgs_resolver  # noqa: E402

iface = FakeIface()
plugin = qgs_resolver.classFactory(iface)
plugin.initGui()
check(len(iface.menus) == 3, "plugin: menu actions {}".format(iface.menus))
iface.projectRead.emit()
plugin.unload()
check(not iface.menus, "plugin: unload removes the menu")

app.exitQgis()
print("\n{} failure(s)".format(len(failures)))
sys.exit(1 if failures else 0)
