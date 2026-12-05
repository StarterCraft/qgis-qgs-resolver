"""Consistency of the merged project: references between parts of the file.

A clean three-way merge can still produce a project QGIS would load badly:
a layer removed in the cloud but still referenced by a theme you edited, a
layer moved to two different groups by the two sides, a layer restored by a
conflict choice but missing from the layer tree. This pass fixes these cases
and reports every fix.
"""

import copy
import xml.etree.ElementTree as ET

from .i18n import tr

# (container path from the root, child tag, attribute holding the layer id or None for the text)
_REFERENCES = [
    (("layerorder",), "layer", "id"),
    (("layer-tree-group", "custom-order"), "item", None),
    (("snapping-settings", "individual-layer-settings"), "layer-setting", "id"),
]
_THEME_REFERENCES = ("layer", "checked-legend-nodes", "expanded-legend-nodes")


class Fix:
    __slots__ = ("path", "message")

    def __init__(self, path, message):
        self.path = path          # element path, used to group the fix with its layer tree / theme
        self.message = message


def detach(root):
    """Copy of the root element whose direct children can be replaced safely."""
    new_root = ET.Element(root.tag, dict(root.attrib))
    new_root.text = root.text
    new_root.extend(list(root))
    return new_root


def _own(root, tag):
    """Deep copy the top-level section ``tag`` in place (merged trees share subtrees with the inputs)."""
    for index, child in enumerate(root):
        if child.tag == tag:
            fresh = copy.deepcopy(child)
            root[index] = fresh
            return fresh
    return None


def repair(root, names):
    """Fix the references of ``root`` in place (call on a detached root). Returns [Fix]."""
    fixes = []
    layers = root.find("projectlayers")
    if layers is None:
        return fixes
    ids = {(layer.findtext("id") or "").strip() for layer in layers.findall("maplayer")}
    tree_path = (root.tag, "layer-tree-group#0")

    def name(layer_id):
        return names.get(layer_id, layer_id)

    def dangling(path, layer_id, where):
        fixes.append(Fix(path, tr("Layer «{0}» is referenced but no longer exists: reference removed ({1})")
                         .format(name(layer_id), where)))

    # ---- layer tree: dangling, duplicated and missing layers ---------------- #
    tree = _own(root, "layer-tree-group")
    if tree is not None:
        seen = {}
        for parent in [tree] + list(tree.iter("layer-tree-group"))[1:]:
            for node in list(parent.findall("layer-tree-layer")):
                layer_id = node.get("id", "")
                if layer_id not in ids:
                    parent.remove(node)
                    dangling(tree_path, layer_id, tr("Layer tree"))
                elif layer_id in seen:
                    parent.remove(node)
                    fixes.append(Fix(tree_path, tr("Layer «{0}» was moved on both sides: kept in «{1}»").format(
                        name(layer_id), seen[layer_id])))
                else:
                    seen[layer_id] = parent.get("name") or tr("(root)")
        for layer in layers.findall("maplayer"):
            layer_id = (layer.findtext("id") or "").strip()
            if layer_id and layer_id not in seen:
                node = ET.Element("layer-tree-layer", {
                    "checked": "Qt::Checked", "expanded": "1", "id": layer_id,
                    "name": (layer.findtext("layername") or layer_id).strip(),
                    "providerKey": (layer.findtext("provider") or "").strip(),
                    "source": (layer.findtext("datasource") or "").strip()})
                ET.SubElement(node, "customproperties").append(ET.Element("Option"))
                position = len(tree)
                for index, child in enumerate(tree):
                    if child.tag == "custom-order":
                        position = index
                        break
                tree.insert(position, node)
                fixes.append(Fix(tree_path, tr("Layer «{0}» had no place in the layer tree: added to the root")
                                 .format(name(layer_id))))

    # ---- flat references ---------------------------------------------------- #
    for container_path, child_tag, attr in _REFERENCES:
        container = tree if container_path[0] == "layer-tree-group" else _own(root, container_path[0])
        for tag in container_path[1:]:
            container = container.find(tag) if container is not None else None
        if container is None:
            continue
        for child in list(container.findall(child_tag)):
            layer_id = child.get(attr, "") if attr else (child.text or "").strip()
            if layer_id not in ids:
                container.remove(child)
                dangling((root.tag, container_path[0]), layer_id, container_path[-1])

    # ---- map themes --------------------------------------------------------- #
    presets = _own(root, "visibility-presets")
    if presets is not None:
        for preset in presets.findall("visibility-preset"):
            theme = preset.get("name", "")
            for child in list(preset):
                layer_id = child.get("id")
                if child.tag in _THEME_REFERENCES and layer_id and layer_id not in ids:
                    preset.remove(child)
                    dangling((root.tag, "visibility-presets", "visibility-preset[{}]".format(theme)), layer_id, theme)
    return fixes
