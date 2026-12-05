"""What the merge engine knows about the structure of a QGIS project file.

* how to recognise "the same" element in the three versions (identity keys);
* which containers are ordered (moving a layer in the tree is a change);
* which values are view state (extent, check boxes) handled by the user's policy;
* how the changes are grouped for the user (layer, map theme, layout, ...).

Everything else is handled generically, so unknown parts of the format
(plugins, newer QGIS versions) still merge, just with less friendly labels.
"""

from .i18n import tr

# Identity of a child element, by (parent tag, child tag) or by child tag alone.
# "@attr" = attribute value, "=text" = text of the element, "/child" = text of a child element.
_KEYS_BY_PARENT = {
    ("layerorder", "layer"): "@id",
    ("visibility-preset", "layer"): "@id",
    ("custom-order", "item"): "=text",
    ("projectlayers", "maplayer"): "/id",
    ("individual-layer-settings", "layer-setting"): "@id",
}
_KEYS_BY_TAG = {
    "layer-tree-layer": "@id",
    "layer-tree-group": "@name",
    "visibility-preset": "@name",
    "Layout": "@name",
    "checked-group-node": "@id",
    "expanded-group-node": "@id",
    "expanded-legend-nodes": "@id",
    "checked-legend-nodes": "@id",
    # sets of legend rule keys: QGIS writes them from a QSet, in a different order on every save
    "checked-legend-node": "@id",
    "expanded-legend-node": "@id",
    # where a layer action is offered (Field, Canvas, Feature...): also a QSet
    "actionScope": "@id",
    "relation": "@id",
    "Bookmark": "@id",
    "alias": "@field",
    "default": "@field",
    "constraint": "@field",
    "constraintExpression": "@field",
    "policy": "@field",
    "field": "@name",
    "column": "@name",
    "Option": "@name",
}
# Children of these containers are positional when they have no key:
# symbol layers (<layer> in <symbol>) regenerate their id on every edit.
_NO_KEY_PARENTS = {"symbol"}

# Containers whose child order is meaningful: both sides reordering differently is a conflict.
ORDERED = {"layer-tree-group", "layerorder", "custom-order", "symbol", "symbols", "rules", "categories", "ranges"}

# --------------------------------------------------------------------------- #
#  Categories (policies)
# --------------------------------------------------------------------------- #
VIEW = "view"              # current map extent: policy "extent"
VISIBILITY = "visibility"  # layer tree check boxes / expanded state: policy "visibility"
META = "meta"              # save date, user, QGIS version, regenerated ids: always automatic
ATTACHMENT = "attachment"  # names of attached files (regenerated on save): follow the "auxiliary" policy
OTHER = "other"

_VIEW_SECTIONS = {"mapcanvas", "mapViewDocks", "mapViewDocks3D"}
# QGIS rewrites the default view extent with the current one on save (unless set explicitly)
_VIEW_ELEMENTS = {"DefaultViewExtent"}
# GPS destination follows the active layer (destinationFollowsActiveLayer="1"): UI state
_VIEW_ATTRS = {("ProjectGpsSettings", "destinationLayer"), ("ProjectGpsSettings", "destinationLayerName"),
               ("ProjectGpsSettings", "destinationLayerSource"), ("ProjectGpsSettings", "destinationLayerProvider")}
_META_ROOT_ATTRS = {"saveDateTime", "saveUser", "saveUserFull", "version"}
_ATTACHMENT_ATTRS = {("ProjectStyleSettings", "projectStyleId"), ("ProjectStyleSettings", "iccProfileId")}
# check boxes / expanded state: the layer tree and the legacy <legend> section that mirrors it
_VISIBILITY_ATTRS = {
    ("layer-tree-layer", "checked"), ("layer-tree-layer", "expanded"),
    ("layer-tree-group", "checked"), ("layer-tree-group", "expanded"),
    ("legendlayer", "checked"), ("legendlayer", "open"), ("legendlayer", "showFeatureCount"),
    ("legendgroup", "checked"), ("legendgroup", "open"),
    ("legendlayerfile", "visible"), ("filegroup", "open"),
}
# Attribute values QGIS writes in two ways for the same thing: (tag, attribute) -> {value: canonical}
_EQUIVALENT = {
    ("Option", "type"): {"invalid": None},     # an empty value: type="invalid" or no type at all
}


def attr_value(tag, name, value):
    """``value`` as compared by the merge (the file keeps what QGIS wrote)."""
    canonical = _EQUIVALENT.get((tag, name))
    return canonical.get(value, value) if canonical and value is not None else value
_VISIBILITY_STEPS = {"Option[expandedLegendNodes]"}   # expanded legend items of a layer tree node


def step_tag(step):
    """Tag of a path step ("maplayer[roads_1]" -> "maplayer")."""
    for sep in ("[", "#"):
        index = step.find(sep)
        if index >= 0:
            step = step[:index]
    return step


def step_ident(step):
    start, end = step.find("["), step.rfind("]")
    return step[start + 1:end] if start >= 0 and end > start else ""


def child_ident(parent_tag, child):
    """Identity of ``child`` among its siblings, or None (positional)."""
    if parent_tag in _NO_KEY_PARENTS:
        return None
    rule = _KEYS_BY_PARENT.get((parent_tag, child.tag)) or _KEYS_BY_TAG.get(child.tag)
    if rule is None:
        value = child.get("name")
        return value or None
    kind, name = rule[0], rule[1:]
    if kind == "@":
        return child.get(name) or None
    if kind == "=":
        return (child.text or "").strip() or None
    if kind == "/":
        node = child.find(name)
        return (node.text or "").strip() if node is not None and node.text else None
    return None


def keyed_children(element):
    """[(key, child)] for the children of ``element`` (None -> [])."""
    if element is None:
        return []
    result, seen, positions = [], {}, {}
    for child in element:
        ident = child_ident(element.tag, child)
        if ident is None:
            index = positions.get(child.tag, 0)
            positions[child.tag] = index + 1
            key = "{}#{}".format(child.tag, index)
        else:
            key = "{}[{}]".format(child.tag, ident)
            count = seen.get(key, 0)
            seen[key] = count + 1
            if count:
                key = "{}#{}".format(key, count)
        result.append((key, child))
    return result


def element_category(path):
    if len(path) >= 2 and step_tag(path[1]) in _VIEW_SECTIONS:
        return VIEW
    if path and step_tag(path[-1]) in _VIEW_ELEMENTS:
        return VIEW
    if any(step in _VISIBILITY_STEPS for step in path[2:]):
        return VISIBILITY
    return None


def attr_category(path, tag, name):
    if len(path) == 1 and name in _META_ROOT_ATTRS:
        return META
    if (tag, name) in _VISIBILITY_ATTRS:
        return VISIBILITY
    if (tag, name) in _VIEW_ATTRS:
        return VIEW
    inherited = element_category(path)
    if inherited is not None:
        return inherited
    if tag == "layer" and name == "id" and len(path) >= 2 and step_tag(path[-2]) == "symbol":
        return META
    if (tag, name) in _ATTACHMENT_ATTRS:
        return ATTACHMENT
    return OTHER


# --------------------------------------------------------------------------- #
#  Entities: how changes are grouped in the window
# --------------------------------------------------------------------------- #
GROUP_LAYERS = "layers"
GROUP_THEMES = "themes"
GROUP_LAYOUTS = "layouts"
GROUP_PROJECT = "project"

_SECTION_LABELS = {
    "layer-tree-group": "Layer tree",
    "layerorder": "Layer tree",
    "mapcanvas": "Map view (extent)",
    "mapViewDocks": "Map view (extent)",
    "mapViewDocks3D": "Map view (extent)",
    "properties": "Project properties",
    "projectCrs": "Project CRS",
    "verticalCrs": "Project vertical CRS",
    "title": "Project title",
    "homePath": "Project home",
    "projectMetadata": "Project metadata",
    "relations": "Relations",
    "polymorphicRelations": "Relations",
    "snapping-settings": "Snapping",
    "Bookmarks": "Spatial bookmarks",
    "Annotations": "Annotations",
    "main-annotation-layer": "Annotations",
    "transformContext": "Datum transformations",
    "ProjectViewSettings": "View settings (scales, default extent)",
    "ProjectStyleSettings": "Style settings",
    "ProjectTimeSettings": "Temporal settings",
    "ProjectDisplaySettings": "Display settings",
    "ProjectGpsSettings": "GPS settings",
    "ElevationProperties": "Elevation",
    "elevation-shading-renderer": "Elevation",
    "ElevationProfiles": "Elevation",
    "labelEngineSettings": "Labeling",
    "dataDefinedServerProperties": "Server properties",
}
_SECTION_ENTITY = {"layerorder": "layer-tree-group", "mapViewDocks": "mapcanvas", "mapViewDocks3D": "mapcanvas",
                   "polymorphicRelations": "relations", "main-annotation-layer": "Annotations",
                   "elevation-shading-renderer": "ElevationProperties", "ElevationProfiles": "ElevationProperties"}


class EntityRef:
    """Where a change belongs: an id, a group, the element path that can be taken as a whole."""

    __slots__ = ("id", "group", "kind", "ident", "prefix")

    def __init__(self, entity_id, group, kind, ident, prefix):
        self.id = entity_id
        self.group = group
        self.kind = kind
        self.ident = ident
        self.prefix = prefix      # path of the element taken whole by "take mine/cloud" (None: no such element)


def entity_of(path):
    if len(path) <= 1:
        return EntityRef("project", GROUP_PROJECT, "file", "", None)
    section = step_tag(path[1])
    if section == "projectlayers" and len(path) >= 3:
        ident = step_ident(path[2])
        return EntityRef("layer:" + ident, GROUP_LAYERS, "layer", ident, path[:3])
    if section == "visibility-presets" and len(path) >= 3:
        ident = step_ident(path[2])
        return EntityRef("theme:" + ident, GROUP_THEMES, "theme", ident, path[:3])
    if section == "Layouts" and len(path) >= 3:
        ident = step_ident(path[2])
        return EntityRef("layout:" + ident, GROUP_LAYOUTS, "layout", ident, path[:3])
    if section == "properties" and len(path) >= 3:
        ident = step_tag(path[2])
        return EntityRef("properties:" + ident, GROUP_PROJECT, "properties", ident, path[:3])
    section = _SECTION_ENTITY.get(section, section)
    prefix = path[:2] if section == step_tag(path[1]) else None
    return EntityRef("section:" + section, GROUP_PROJECT, "section", section, prefix)


def group_label(group):
    return {GROUP_LAYERS: tr("Layers"), GROUP_THEMES: tr("Map themes"),
            GROUP_LAYOUTS: tr("Layouts"), GROUP_PROJECT: tr("Project")}[group]


def entity_label(ref, layer_names=None):
    if ref.kind == "file":
        return tr("Project file (save date, author, QGIS version)")
    if ref.kind == "layer":
        return (layer_names or {}).get(ref.ident) or ref.ident
    if ref.kind in ("theme", "layout"):
        return ref.ident
    if ref.kind == "properties":
        return "{} ▸ {}".format(tr("Project properties"), ref.ident)
    label = _SECTION_LABELS.get(ref.ident)
    return tr(label) if label else ref.ident


_IDENT_ONLY = {"Option", "layer-tree-group", "field", "alias", "column", "default", "constraint",
               "constraintExpression", "visibility-preset", "Layout"}


def describe_step(step, names=None):
    """"layer-tree-layer[roads_12]" -> "roads", "Option[color]" -> "color", "layer#1" -> "layer 2"."""
    tag, ident = step_tag(step), step_ident(step)
    if ident:
        if names and ident in names:
            return names[ident]
        return ident if tag in _IDENT_ONLY else "{} {}".format(tag, ident)
    if "#" in step:
        index = step.rsplit("#", 1)[1]
        if index.isdigit() and int(index):
            return "{} {}".format(tag, int(index) + 1)
    return tag


def describe_path(path, prefix_len, names=None):
    """Readable location inside an entity: "renderer-v2 ▸ symbols ▸ symbol 0 ▸ color"."""
    return " ▸ ".join(describe_step(step, names) for step in path[prefix_len:])


def layer_names(root):
    """{layer id: layer name} of a project root element."""
    names = {}
    if root is None:
        return names
    layers = root.find("projectlayers")
    if layers is None:
        return names
    for layer in layers.findall("maplayer"):
        layer_id = (layer.findtext("id") or "").strip()
        if layer_id:
            names[layer_id] = (layer.findtext("layername") or layer_id).strip()
    return names
