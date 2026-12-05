"""Three-way merge of QGIS project XML trees.

The engine works on elements matched by identity (see schema.keyed_children),
not on lines: two people editing different layers, themes or layouts never
conflict, whatever QGIS did to the line order or indentation.

    merger = Merger(base_root, ours_root, theirs_root, policies, choices, overrides)
    result_root = merger.run()
    merger.conflicts, merger.changes

A conflict never stops the merge: it is resolved by the user's choice, then by
the policy of its category, otherwise provisionally with "mine" and reported
as unresolved. The result is therefore always a complete, valid project, and
the window only needs to re-run the merge with more choices.
"""

import xml.etree.ElementTree as ET

from . import schema
from .i18n import tr
from .xmlio import Signatures, element_to_string, norm_text

OURS, THEIRS = "ours", "theirs"
MINE, CLOUD, MERGE, ASK = "mine", "cloud", "merge", "ask"


def other_side(side):
    return THEIRS if side == OURS else OURS


class Conflict:
    """Both sides changed the same thing differently."""

    __slots__ = ("id", "path", "kind", "name", "entity", "category", "values", "elements", "choice", "source")

    def __init__(self, path, kind, name, entity, category, values, elements):
        self.id = "/".join(path) + {"attr": "@", "text": "#text", "order": "~order", "element": ""}[kind] + (
            name if kind == "attr" else "")
        self.path = path
        self.kind = kind            # attr | text | order | element (removed on one side, changed on the other)
        self.name = name
        self.entity = entity        # schema.EntityRef
        self.category = category
        self.values = values        # {"base"/"ours"/"theirs": short text for the window}
        self.elements = elements    # (base, ours, theirs) elements of self.path
        self.choice = None          # OURS / THEIRS
        self.source = None          # "user" | "policy" | None (unresolved, provisionally mine)

    @property
    def resolved(self):
        return self.source is not None


class Change:
    """A change taken automatically from one side (or kept by a policy)."""

    __slots__ = ("path", "side", "action", "kind", "name", "entity", "values", "policy")

    def __init__(self, path, side, action, kind, name, entity, values, policy=False):
        self.path = path
        self.side = side            # OURS / THEIRS: whose change is in the result
        self.action = action        # added | removed | changed
        self.kind = kind            # attr | text | element
        self.name = name
        self.entity = entity
        self.values = values
        self.policy = policy        # True: decided by the extent/visibility policy, the other side was dropped


class Merger:

    def __init__(self, base, ours, theirs, policies=None, choices=None, overrides=None, mine_side=OURS):
        self.base, self.ours, self.theirs = base, ours, theirs
        self.policies = dict(policies or {})
        self.choices = choices or {}        # conflict id -> OURS / THEIRS
        self.overrides = overrides or {}    # path tuple -> OURS / THEIRS / Element (custom XML)
        self.mine_side = mine_side          # OURS normally, THEIRS during a rebase
        self.sig = Signatures()
        self.conflicts = []
        self.changes = []
        self.layer_names = {}
        for root in (theirs, base, ours):
            self.layer_names.update(schema.layer_names(root))

    # ------------------------------------------------------------------ #
    def run(self):
        root_path = (self.ours.tag,)
        if self.sig(self.ours) == self.sig(self.theirs):
            return self.ours
        return self.merge_element(root_path, self.base, self.ours, self.theirs)

    # ------------------------------------------------------------------ #
    #  Policies
    # ------------------------------------------------------------------ #
    def _side_of(self, policy):
        if policy == MINE:
            return self.mine_side
        if policy == CLOUD:
            return other_side(self.mine_side)
        return None

    def forced_side(self, category):
        """Side imposed by the extent / visibility policy, or None (normal merge)."""
        if category == schema.VIEW:
            return self._side_of(self.policies.get("extent", MERGE))
        if category == schema.VISIBILITY:
            return self._side_of(self.policies.get("visibility", MERGE))
        return None

    def _resolve(self, conflict):
        choice = self.choices.get(conflict.id)
        if choice in (OURS, THEIRS):
            conflict.choice, conflict.source = choice, "user"
        elif conflict.category == schema.META:
            conflict.choice, conflict.source = self.mine_side, "policy"
        elif conflict.category == schema.ATTACHMENT:
            side = self._side_of(self.policies.get("auxiliary", MINE)) or self.mine_side
            conflict.choice, conflict.source = side, "policy"
        else:
            side = self._side_of(self.policies.get("other", ASK))
            if side is not None:
                conflict.choice, conflict.source = side, "policy"
            else:
                conflict.choice, conflict.source = self.mine_side, None
        self.conflicts.append(conflict)
        return conflict.choice

    def conflict(self, path, kind, name, category, values, elements):
        return self._resolve(Conflict(path, kind, name, schema.entity_of(path), category, values, elements))

    def change(self, path, side, action, kind, name="", values=None, policy=False):
        self.changes.append(Change(path, side, action, kind, name, schema.entity_of(path), values or {}, policy))

    # ------------------------------------------------------------------ #
    #  Elements
    # ------------------------------------------------------------------ #
    def merge_element(self, path, b, o, t):
        tag = o.tag
        result = ET.Element(tag)
        self._merge_attrs(path, tag, b, o, t, result)
        self._merge_text(path, b, o, t, result)
        self._merge_children(path, b, o, t, result)
        if len(result) and not (result.text or "").strip():
            result.text = None
        return result

    def _merge_attrs(self, path, tag, b, o, t, result):
        names = list(o.attrib)
        names += [name for name in t.attrib if name not in o.attrib]
        names += [name for name in (b.attrib if b is not None else ()) if name not in o.attrib and name not in t.attrib]
        for name in names:
            bv = b.get(name) if b is not None else None
            ov, tv = o.get(name), t.get(name)
            category = schema.attr_category(path, tag, name)
            forced = self.forced_side(category)
            values = {"base": bv, "ours": ov, "theirs": tv}
            # compared as QGIS means them: type="invalid" and no type are the same empty Option
            nb, no, nt = (schema.attr_value(tag, name, value) for value in (bv, ov, tv))
            if no == nt:
                value = ov
            elif forced is not None:
                value, dropped = (ov, tv) if forced == OURS else (tv, ov)
                self.change(path, forced, _action(bv, value), "attr", name, values,
                            policy=schema.attr_value(tag, name, dropped) != nb)
            elif b is not None and no == nb:
                value = tv
                self.change(path, THEIRS, _action(bv, tv), "attr", name, values)
            elif b is not None and nt == nb:
                value = ov
                self.change(path, OURS, _action(bv, ov), "attr", name, values)
            else:
                side = self.conflict(path, "attr", name, category, values, (b, o, t))
                value = ov if side == OURS else tv
            if value is not None:
                result.set(name, value)

    def _merge_text(self, path, b, o, t, result):
        bv, ov, tv = norm_text(b), norm_text(o), norm_text(t)
        values = {"base": bv, "ours": ov, "theirs": tv}
        if ov == tv:
            result.text = o.text
        elif b is not None and ov == bv:
            result.text = t.text
            self.change(path, THEIRS, "changed", "text", "", values)
        elif b is not None and tv == bv:
            result.text = o.text
            self.change(path, OURS, "changed", "text", "", values)
        else:
            category = schema.element_category(path) or schema.OTHER
            side = self.conflict(path, "text", "", category, values, (b, o, t))
            result.text = o.text if side == OURS else t.text

    def _merge_children(self, path, b, o, t, result):
        lb, lo, lt = schema.keyed_children(b), schema.keyed_children(o), schema.keyed_children(t)
        db, do, dt = dict(lb), dict(lo), dict(lt)
        order = self._merge_order(path, o.tag, [k for k, _ in lb], [k for k, _ in lo], [k for k, _ in lt], (b, o, t))
        for key in order:
            child = self._decide_child(path + (key,), db.get(key), do.get(key), dt.get(key))
            if child is not None:
                result.append(child)

    def _decide_child(self, path, b, o, t):
        override = self.overrides.get(path)
        if override is not None:
            if override == OURS:
                return o
            if override == THEIRS:
                return t
            return override                       # custom XML typed by the user
        forced = self.forced_side(schema.element_category(path))
        if forced is not None:
            chosen, dropped = (o, t) if forced == OURS else (t, o)
            if self.sig(chosen) != self.sig(dropped):
                self.change(path, forced, "changed", "element", policy=True)
            return chosen
        so, st, sb = self.sig(o), self.sig(t), self.sig(b)
        if o is not None and t is not None:
            if so == st:
                return o
            return self.merge_element(path, b, o, t)
        if o is None and t is None:
            return None
        if b is None:                              # added on one side
            side = OURS if o is not None else THEIRS
            self.change(path, side, "added", "element")
            return o if o is not None else t
        if o is None:                              # removed in ours
            if st == sb:
                self.change(path, OURS, "removed", "element")
                return None
            side = self.conflict(path, "element", "", schema.OTHER,
                                 {"base": "", "ours": tr("removed"), "theirs": tr("changed")}, (b, o, t))
            return None if side == OURS else t
        if so == sb:                               # removed in theirs
            self.change(path, THEIRS, "removed", "element")
            return None
        side = self.conflict(path, "element", "", schema.OTHER,
                             {"base": "", "ours": tr("changed"), "theirs": tr("removed")}, (b, o, t))
        return o if side == OURS else None

    def _merge_order(self, path, tag, kb, ko, kt, elements):
        sb, so, st = set(kb), set(ko), set(kt)
        common = sb & so & st
        ob = [k for k in kb if k in common]
        oo = [k for k in ko if k in common]
        ot = [k for k in kt if k in common]
        if oo == ob:
            primary, secondary = kt, ko
        elif ot == ob or oo == ot:
            primary, secondary = ko, kt
        elif tag in schema.ORDERED:
            values = {"base": self._order_text(ob), "ours": self._order_text(oo), "theirs": self._order_text(ot)}
            side = self.conflict(path, "order", tag, schema.OTHER, values, elements)
            primary, secondary = (ko, kt) if side == OURS else (kt, ko)
        else:
            primary, secondary = ko, kt
        result = list(primary)
        position = {key: index for index, key in enumerate(result)}
        for index, key in enumerate(secondary):
            if key in position:
                continue
            insert_at = 0
            for previous in reversed(secondary[:index]):
                if previous in position:
                    insert_at = result.index(previous) + 1
                    break
            result.insert(insert_at, key)
            position = {k: i for i, k in enumerate(result)}
        return result

    def _order_text(self, keys):
        names = []
        for key in keys:
            ident = schema.step_ident(key)
            names.append(self.layer_names.get(ident, ident or key))
        text = ", ".join(names)
        return text if len(text) < 200 else text[:197] + "…"


def _action(before, after):
    if before is None:
        return "added"
    if after is None:
        return "removed"
    return "changed"


def find_path(root, path):
    """The element at ``path`` (as produced by the merger) in ``root``, or None."""
    if root is None or not path or root.tag != path[0]:
        return None
    element = root
    for step in path[1:]:
        element = dict(schema.keyed_children(element)).get(step)
        if element is None:
            return None
    return element


def fragment(element, cdata_tags=()):
    return element_to_string(element, 0, "\n", cdata_tags) if element is not None else ""
