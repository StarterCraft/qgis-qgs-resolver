r"""Builds realistic test projects with the real QGIS API (base / mine / cloud).

    "C:\Program Files\QGIS 4.x\bin\python-qgis.bat" tests\make_fixtures.py

Writes tests\data\<scenario>\{base,mine,cloud}.qgs:
  clean     - mine and cloud changed different things (must merge silently)
  conflict  - both sides changed the same layer style and the same theme
  view      - only the map extent and layer visibility differ (policy decides)
"""
import os
import shutil
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsFillSymbol,  # noqa: E402
                       QgsMapThemeCollection, QgsPrintLayout, QgsProject, QgsRectangle,
                       QgsReferencedRectangle, QgsVectorLayer)

app = QgsApplication([], False, tempfile.mkdtemp())
app.initQgis()

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
GEOJSON = {
    "roads": '{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"name":"A"},'
             '"geometry":{"type":"LineString","coordinates":[[0,0],[10,10]]}}]}',
    "buildings": '{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"h":3},'
                 '"geometry":{"type":"Polygon","coordinates":[[[1,1],[2,1],[2,2],[1,1]]]}}]}',
    "rivers": '{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"q":7},'
              '"geometry":{"type":"LineString","coordinates":[[0,5],[10,5]]}}]}',
}


def theme_record(project, visible):
    record = QgsMapThemeCollection.MapThemeRecord()
    for layer in project.mapLayers().values():
        if layer.name() in visible:
            record.addLayerRecord(QgsMapThemeCollection.MapThemeLayerRecord(layer))
    return record


def build_base(folder):
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    project.setTitle("Fixture")
    root = project.layerTreeRoot()
    group = root.addGroup("Transport")
    for name, text in GEOJSON.items():
        path = os.path.join(folder, name + ".geojson")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        layer = QgsVectorLayer(path, name, "ogr")
        assert layer.isValid(), path
        project.addMapLayer(layer, False)
        (group if name == "roads" else root).addLayer(layer)
    project.mapThemeCollection().insert("Everything", theme_record(project, set(GEOJSON)))
    project.mapThemeCollection().insert("Roads only", theme_record(project, {"roads"}))
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName("A4 overview")
    project.layoutManager().addLayout(layout)
    project.viewSettings().setDefaultViewExtent(
        QgsReferencedRectangle(QgsRectangle(0, 0, 10, 10), project.crs()))
    return project


def layer(project, name):
    return project.mapLayersByName(name)[0]


MAPCANVAS = """  <mapcanvas annotationsVisible="1" name="theMapCanvas">
    <units>degrees</units>
    <extent>
      <xmin>{0}</xmin>
      <ymin>{0}</ymin>
      <xmax>{1}</xmax>
      <ymax>{1}</ymax>
    </extent>
    <rotation>0</rotation>
    <rendermaptile>0</rendermaptile>
    <expressionContextScope/>
  </mapcanvas>
"""


def save(project, path, extent=0):
    """Writes the project like the QGIS desktop does (the API alone writes no <mapcanvas>)."""
    assert project.write(path), path
    attachments = path[:-4] + "_attachments.zip"
    if os.path.exists(attachments):
        os.remove(attachments)
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    text = text.replace("  <snapping-settings", MAPCANVAS.format(extent, extent + 10) + "  <snapping-settings", 1)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def scenario(name, mine_edit, cloud_edit):
    folder = os.path.join(DATA, name)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    project = build_base(folder)
    save(project, os.path.join(folder, "base.qgs"))
    for side, edit in (("mine", mine_edit), ("cloud", cloud_edit)):
        project.clear()
        assert project.read(os.path.join(folder, "base.qgs"))
        extent = edit(project) or 0
        save(project, os.path.join(folder, side + ".qgs"), extent)
    project.clear()
    print("wrote", folder)


def restyle(color):
    def edit(project):
        lyr = layer(project, "buildings")
        lyr.renderer().setSymbol(QgsFillSymbol.createSimple({"color": color}))
    return edit


def mine_clean(project):
    layer(project, "rivers").setName("Rivers (main)")
    restyle("255,0,0")(project)
    root = project.layerTreeRoot()
    root.findLayer(layer(project, "roads").id()).setItemVisibilityChecked(False)


def cloud_clean(project):
    project.mapThemeCollection().insert("Water", theme_record(project, {"rivers"}))
    path = os.path.join(os.path.dirname(project.fileName()), "parks.geojson")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(GEOJSON["buildings"])
    parks = QgsVectorLayer(path, "parks", "ogr")
    project.addMapLayer(parks)
    layout = project.layoutManager().layoutByName("A4 overview")
    layout.setName("A4 overview (cloud)")


def mine_conflict(project):
    restyle("255,0,0")(project)
    project.mapThemeCollection().update("Roads only", theme_record(project, {"roads", "rivers"}))


def cloud_conflict(project):
    restyle("0,0,255")(project)
    project.mapThemeCollection().update("Roads only", theme_record(project, {"roads", "buildings"}))
    project.removeMapLayer(layer(project, "rivers"))


def view_side(extent, hide):
    def edit(project):
        project.viewSettings().setDefaultViewExtent(
            QgsReferencedRectangle(QgsRectangle(0, 0, 10, 10), project.crs()))
        root = project.layerTreeRoot()
        root.findLayer(layer(project, hide).id()).setItemVisibilityChecked(False)
        return extent
    return edit


if __name__ == "__main__":
    scenario("clean", mine_clean, cloud_clean)
    scenario("conflict", mine_conflict, cloud_conflict)
    scenario("view", view_side(1, "roads"), view_side(2, "rivers"))
    app.exitQgis()
    sys.exit(0)
