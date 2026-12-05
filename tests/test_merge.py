"""Merge engine tests: plain Python, no Qt, no QGIS.

    python -m unittest discover -s tests

The fixtures in tests/data were written by QGIS 4.4 (tests/make_fixtures.py).
"""

import io
import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QGS_RESOLVER_LANG"] = "en"
os.environ["QGS_RESOLVER_CONFIG"] = tempfile.mkdtemp()

from qgs_resolver import app  # noqa: E402
from qgs_resolver.core import settings, xmlio  # noqa: E402
from qgs_resolver.core.merge import OURS, THEIRS, find_path  # noqa: E402
from qgs_resolver.core.session import MODE_DIFF, Session  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data")


def load(scenario, name):
    return xmlio.read_file(os.path.join(DATA, scenario, name + ".qgs"))


def session(scenario, mine_side=OURS, **overrides):
    values = dict(settings.DEFAULTS)
    values.update(overrides)
    return Session(load(scenario, "base"), load(scenario, "mine"), load(scenario, "cloud"), values,
                   mine_side=mine_side)


def layer(root, name):
    for element in root.find("projectlayers").findall("maplayer"):
        if element.findtext("layername") == name:
            return element
    return None


def themes(root):
    return {preset.get("name"): {layer.get("id") for layer in preset.findall("layer")}
            for preset in root.find("visibility-presets").findall("visibility-preset")}


def fill_color(root, name):
    for option in layer(root, name).find("renderer-v2").iter("Option"):
        if option.get("name") == "color":
            return option.get("value")
    return None


def tree_checked(root, name):
    for node in root.find("layer-tree-group").iter("layer-tree-layer"):
        if node.get("name") == name:
            return node.get("checked")
    return None


def extent(root):
    return root.find("mapcanvas").find("extent").findtext("xmin")


class RoundTrip(unittest.TestCase):
    def test_files_written_by_qgis_are_reproduced_byte_for_byte(self):
        for scenario in ("clean", "conflict", "view"):
            for name in ("base", "mine", "cloud"):
                path = os.path.join(DATA, scenario, name + ".qgs")
                with open(path, "rb") as handle:
                    raw = handle.read()
                self.assertEqual(xmlio.to_bytes(xmlio.parse_bytes(raw)), raw, path)

    def test_qdom_escaping(self):
        text = ('<r>\n  <e x="a&lt;b>c&quot;d\'e&amp;f&#xa;g&#x9;h&#xd;i ]]&gt;">a&lt;b>c"d\'e&amp;f\ng\th&#xd;i ]]&gt;</e>\n'
                "  <empty/>\n  <emptytext></emptytext>\n  <code><![CDATA[if a < b:]]></code>\n</r>\n")
        self.assertEqual(xmlio.to_text(xmlio.parse_text(text)), text)

    def test_parse_error_has_a_position(self):
        with self.assertRaises(xmlio.XmlError) as context:
            xmlio.parse_text("<qgis>\n  <a>\n<<<<<<< HEAD\n</qgis>")
        self.assertEqual(context.exception.line, 3)


class CleanMerge(unittest.TestCase):
    """Mine: renamed a layer, restyled buildings, hid roads. Cloud: new layer, new theme, renamed layout."""

    def test_everything_merges_without_a_question(self):
        s = session("clean")
        result = s.run()
        self.assertEqual(result.unresolved, [])
        root = result.root
        self.assertIsNotNone(layer(root, "Rivers (main)"))      # mine
        self.assertIsNotNone(layer(root, "parks"))              # cloud
        self.assertIn("255,0,0", fill_color(root, "buildings"))  # mine
        self.assertIn("Water", themes(root))                    # cloud
        self.assertEqual(tree_checked(root, "roads"), "Qt::Unchecked")  # mine
        layouts = [element.get("name") for element in root.find("Layouts")]
        self.assertEqual(layouts, ["A4 overview (cloud)"])
        # the new layer is everywhere it must be
        parks_id = layer(root, "parks").findtext("id")
        self.assertIn(parks_id, [item.text for item in root.iter("item")])
        self.assertIn(parks_id, [node.get("id") for node in root.find("layerorder")])

    def test_silent_command_line_merge(self):
        output = os.path.join(tempfile.mkdtemp(), "out.qgs")
        files = [os.path.join(DATA, "clean", name + ".qgs") for name in ("base", "mine", "cloud")]
        code = app.main(["merge"] + files + [output, "--gui", "never"])
        self.assertEqual(code, app.EXIT_OK)
        self.assertIsNotNone(layer(xmlio.read_file(output).root, "parks"))

    def test_merge_driver_writes_current(self):
        folder = tempfile.mkdtemp()
        current = os.path.join(folder, "current")
        with open(current, "wb") as target, open(os.path.join(DATA, "clean", "mine.qgs"), "rb") as source:
            target.write(source.read())
        code = app.main(["driver", os.path.join(DATA, "clean", "base.qgs"), current,
                         os.path.join(DATA, "clean", "cloud.qgs"), "project.qgs", "--gui", "never"])
        self.assertEqual(code, app.EXIT_OK)
        self.assertIsNotNone(layer(xmlio.read_file(current).root, "parks"))


class ConflictMerge(unittest.TestCase):
    """Both restyled buildings and edited the theme "Roads only"; the cloud removed rivers."""

    def test_only_the_real_contradiction_is_left(self):
        result = session("conflict").run()
        self.assertEqual(len(result.unresolved), 1)
        self.assertEqual(result.unresolved[0].name, "value")
        self.assertIn("buildings", result.unresolved[0].entity.id)
        # provisional result: mine
        self.assertIn("255,0,0", fill_color(result.root, "buildings"))

    def test_choice_and_repair(self):
        s = session("conflict")
        conflict = s.run().unresolved[0]
        s.choose(conflict, THEIRS)
        result = s.run()
        self.assertEqual(result.unresolved, [])
        self.assertIn("0,0,255", fill_color(result.root, "buildings"))
        self.assertIsNone(layer(result.root, "rivers"))
        roads_only = themes(result.root)["Roads only"]
        self.assertEqual(len(roads_only), 2)                    # roads + buildings, rivers reference removed
        self.assertTrue(any("rivers" in fix.message for fix in result.fixes))

    def test_policy_other_cloud_resolves_silently(self):
        result = session("conflict", other="cloud").run()
        self.assertEqual(result.unresolved, [])
        self.assertIn("0,0,255", fill_color(result.root, "buildings"))

    def test_take_whole_layer(self):
        s = session("conflict")
        s.run()
        entity = next(e for e in s.result.entities if e.ref.id.startswith("layer:buildings"))
        s.take_entity(entity, THEIRS)
        result = s.run()
        self.assertEqual(result.unresolved, [])
        self.assertIn("0,0,255", fill_color(result.root, "buildings"))

    def test_custom_xml(self):
        s = session("conflict")
        conflict = s.run().unresolved[0]
        path = conflict.path
        element = find_path(s.result.root, path)
        element.set("value", "1,2,3,255")
        s.overrides[path] = xmlio.fragment_to_element(xmlio.element_to_string(element))
        result = s.run()
        self.assertEqual(result.unresolved, [])
        self.assertEqual(fill_color(result.root, "buildings"), "1,2,3,255")


class ViewPolicies(unittest.TestCase):
    """Only the extent (mine 1..11, cloud 2..12) and one check box per side differ."""

    def test_keep_mine(self):
        result = session("view").run()
        self.assertEqual(result.unresolved, [])
        self.assertEqual(extent(result.root), "1")
        self.assertEqual(tree_checked(result.root, "roads"), "Qt::Unchecked")
        self.assertEqual(tree_checked(result.root, "rivers"), "Qt::Checked")

    def test_take_cloud(self):
        result = session("view", extent="cloud", visibility="cloud").run()
        self.assertEqual(extent(result.root), "2")
        self.assertEqual(tree_checked(result.root, "roads"), "Qt::Checked")
        self.assertEqual(tree_checked(result.root, "rivers"), "Qt::Unchecked")

    def test_merge_normally_asks_for_the_extent_only(self):
        result = session("view", extent="merge", visibility="merge").run()
        self.assertTrue(result.unresolved)
        self.assertTrue(all(c.entity.id == "section:mapcanvas" for c in result.unresolved))
        self.assertEqual(tree_checked(result.root, "roads"), "Qt::Unchecked")   # one side each: both applied
        self.assertEqual(tree_checked(result.root, "rivers"), "Qt::Unchecked")

    def test_rebase_swaps_mine_and_cloud(self):
        # during a rebase git's "ours" is the upstream: "mine" must be "theirs"
        result = session("view", mine_side=THEIRS).run()
        self.assertEqual(extent(result.root), "2")


class Structure(unittest.TestCase):
    BASE = """<qgis version="4.4.0">
  <layer-tree-group>
    <layer-tree-group name="A" checked="Qt::Checked" expanded="1">
      <layer-tree-layer id="l1" name="one" checked="Qt::Checked" expanded="1"/>
    </layer-tree-group>
    <layer-tree-group name="B" checked="Qt::Checked" expanded="1"/>
    <layer-tree-group name="C" checked="Qt::Checked" expanded="1"/>
    <layer-tree-layer id="l2" name="two" checked="Qt::Checked" expanded="1"/>
    <layer-tree-layer id="l3" name="three" checked="Qt::Checked" expanded="1"/>
  </layer-tree-group>
  <projectlayers>
    <maplayer><id>l1</id><layername>one</layername></maplayer>
    <maplayer><id>l2</id><layername>two</layername></maplayer>
    <maplayer><id>l3</id><layername>three</layername></maplayer>
  </projectlayers>
</qgis>
"""

    def run_merge(self, mine, cloud, base=BASE):
        values = dict(settings.DEFAULTS)
        s = Session(xmlio.parse_text(base) if base else None, xmlio.parse_text(mine), xmlio.parse_text(cloud), values)
        return s.run()

    def move(self, group):
        text = self.BASE.replace('      <layer-tree-layer id="l1" name="one" checked="Qt::Checked" expanded="1"/>\n', "")
        return text.replace('<layer-tree-group name="{}" checked="Qt::Checked" expanded="1"/>'.format(group),
                            '<layer-tree-group name="{}" checked="Qt::Checked" expanded="1">'
                            '<layer-tree-layer id="l1" name="one" checked="Qt::Checked" expanded="1"/>'
                            '</layer-tree-group>'.format(group))

    def test_layer_moved_to_two_groups_is_kept_once(self):
        result = self.run_merge(self.move("B"), self.move("C"))
        nodes = [node for node in result.root.iter("layer-tree-layer") if node.get("id") == "l1"]
        self.assertEqual(len(nodes), 1)
        self.assertTrue(result.fixes)

    def test_both_reordered_differently_is_an_order_conflict(self):
        swap_23 = self.BASE.replace('id="l2" name="two"', 'id="tmp"').replace('id="l3" name="three"', 'id="l2" name="two"') \
            .replace('id="tmp"', 'id="l3" name="three"')
        group_last = self.BASE.replace('    <layer-tree-group name="C" checked="Qt::Checked" expanded="1"/>\n', "") \
            .replace('  </layer-tree-group>\n  <projectlayers>',
                     '    <layer-tree-group name="C" checked="Qt::Checked" expanded="1"/>\n  </layer-tree-group>\n'
                     '  <projectlayers>')
        result = self.run_merge(swap_23, group_last)
        self.assertEqual([c.kind for c in result.unresolved], ["order"])

    def test_layer_tree_reorder_on_one_side_is_taken(self):
        swap_23 = self.BASE.replace('id="l2" name="two"', 'id="tmp"').replace('id="l3" name="three"', 'id="l2" name="two"') \
            .replace('id="tmp"', 'id="l3" name="three"')
        result = self.run_merge(self.BASE, swap_23)
        ids = [node.get("id") for node in result.root.find("layer-tree-group").findall("layer-tree-layer")]
        self.assertEqual(ids, ["l3", "l2"])
        self.assertEqual(result.unresolved, [])

    def test_no_common_ancestor(self):
        result = self.run_merge(self.BASE, self.BASE.replace('name="two"', 'name="deux"'), base=None)
        self.assertEqual(len(result.unresolved), 1)

    def test_removed_layer_restored_by_choice_gets_a_tree_node(self):
        modified = self.BASE.replace("<layername>three</layername>", "<layername>three!</layername>")
        removed = self.BASE.replace('    <layer-tree-layer id="l3" name="three" checked="Qt::Checked" expanded="1"/>\n',
                                    "").replace("    <maplayer><id>l3</id><layername>three</layername></maplayer>\n", "")
        values = dict(settings.DEFAULTS)
        s = Session(xmlio.parse_text(self.BASE), xmlio.parse_text(removed), xmlio.parse_text(modified), values)
        conflict = s.run().unresolved[0]
        self.assertEqual(conflict.kind, "element")
        s.choose(conflict, THEIRS)                 # keep the layer the cloud modified
        result = s.run()
        self.assertIn("l3", [node.get("id") for node in result.root.iter("layer-tree-layer")])


class Qgz(unittest.TestCase):
    @staticmethod
    def pack(scenario, name, aux):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            with open(os.path.join(DATA, scenario, name + ".qgs"), "rb") as handle:
                archive.writestr("project.qgs", handle.read())
            archive.writestr("project.qgd", aux)
        return buffer.getvalue()

    def test_qgz_merge_keeps_the_archive(self):
        folder = tempfile.mkdtemp()
        paths = []
        for name in ("base", "mine", "cloud"):
            path = os.path.join(folder, name + ".qgz")
            with open(path, "wb") as handle:
                handle.write(self.pack("clean", name, name.encode()))
            paths.append(path)
        output = os.path.join(folder, "out.qgz")
        self.assertEqual(app.main(["merge"] + paths + [output, "--gui", "never"]), app.EXIT_OK)
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(sorted(archive.namelist()), ["project.qgd", "project.qgs"])
            self.assertEqual(archive.read("project.qgd"), b"mine")
            merged = xmlio.parse_text(archive.read("project.qgs").decode("utf-8"))
        self.assertIsNotNone(layer(merged.root, "parks"))


class Diff(unittest.TestCase):
    def test_diff_lists_cloud_changes(self):
        left, right = load("clean", "base"), load("clean", "cloud")
        s = Session(left, left, right, dict(settings.DEFAULTS), mode=MODE_DIFF)
        result = s.run()
        self.assertEqual(result.conflicts, [])
        labels = {entity.label for entity in result.entities}
        self.assertIn("parks", labels)
        self.assertIn("Water", labels)


if __name__ == "__main__":
    unittest.main()
