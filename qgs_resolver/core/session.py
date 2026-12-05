"""One merge (or diff) of three project versions: inputs, the user's decisions, the result.

Used the same way by the command line (silent mode) and by the window.
"""

from . import schema, xmlio
from .merge import CLOUD, MERGE, MINE, OURS, THEIRS, Change, Merger, find_path, other_side
from .repair import detach, repair

MODE_MERGE = "merge"
MODE_DIFF = "diff"


class Entity:
    """A group of changes the user thinks of as one thing: a layer, a map theme, a layout..."""

    def __init__(self, ref, label):
        self.ref = ref
        self.label = label
        self.changes = []
        self.conflicts = []
        self.fixes = []

    @property
    def unresolved(self):
        return [conflict for conflict in self.conflicts if not conflict.resolved]

    def sides(self):
        """Sides that changed this entity (OURS / THEIRS)."""
        sides = {change.side for change in self.changes if not change.policy}
        if self.conflicts:
            sides |= {OURS, THEIRS}
        return sides

    def kept_sides(self):
        """Sides kept by a rule (extent / visibility settings, regenerated ids)."""
        return {change.side for change in self.changes if change.policy}


class Result:
    def __init__(self, root, conflicts, changes, fixes, entities):
        self.root = root
        self.conflicts = conflicts
        self.changes = changes
        self.fixes = fixes
        self.entities = entities      # [Entity], sorted for display

    @property
    def unresolved(self):
        return [conflict for conflict in self.conflicts if not conflict.resolved]


class Session:

    def __init__(self, base, ours, theirs, settings, mode=MODE_MERGE, mine_side=OURS, names=None):
        self.base, self.ours, self.theirs = base, ours, theirs      # xmlio.Document (base may be None)
        self.settings = settings
        self.mode = mode
        self.mine_side = mine_side
        self.names = names or {}           # "base"/"ours"/"theirs"/"output" -> file name for the window
        self.choices = {}                  # conflict id -> OURS / THEIRS
        self.overrides = {}                # element path -> OURS / THEIRS / Element
        self.final_text = None             # whole result XML edited by hand
        self.result = None
        self.sources = {}                  # versions still to read (see ``deferred``)

    @classmethod
    def deferred(cls, sources, settings, mode=MODE_MERGE, mine_side=OURS, names=None):
        """A session whose versions are read later, by ``load`` (the window opens first).

        ``sources`` maps "base" / "ours" / "theirs" to bytes or to a function returning
        bytes (reading from git); an empty base means "no common version".
        """
        session = cls(None, None, None, settings, mode, mine_side, names)
        session.sources = dict(sources)
        return session

    def pending(self):
        return [key for key in ("base", "ours", "theirs") if key in self.sources]

    def load(self, progress=None):
        """Read the pending versions and merge them. Returns the result.

        ``progress(key, fraction)``: reading version ``key`` ("base"...), then
        ``progress("merge", None)``. A version that is not XML raises
        ``xmlio.XmlError`` with ``key`` and ``data`` set: fix it, give it to
        ``set_document`` and call ``load`` again (versions already read are kept).
        """
        parsed = {}             # the same bytes twice (compare: base = left) are parsed once
        for key in self.pending():
            source = self.sources[key]
            if progress:
                progress(key, 0.0)
            data = source() if callable(source) else (source or b"")
            self.sources[key] = data            # read from git once, even if it is not valid XML
            if key == "base" and not data:
                document = None
            elif data in parsed:
                document = parsed[data]
            else:
                report = (lambda fraction, key=key: progress(key, fraction)) if progress else None
                try:
                    document = xmlio.parse_bytes(data, self.names.get(key, key), report)
                except xmlio.XmlError as error:
                    error.key, error.data = key, data
                    raise
                parsed[data] = document
            self.set_document(key, document)
        if progress:
            progress("merge", None)
        return self.run()

    def set_document(self, key, document, data=None):
        """``document`` for version ``key``; also for the pending versions with the same ``data``."""
        setattr(self, key, document)
        self.sources.pop(key, None)
        if data is not None:
            for other in self.pending():
                if self.sources[other] is data or (not callable(self.sources[other]) and self.sources[other] == data):
                    setattr(self, other, document)
                    del self.sources[other]

    @property
    def cloud_side(self):
        return other_side(self.mine_side)

    def policies(self):
        if self.mode == MODE_DIFF:
            return {"extent": MERGE, "visibility": MERGE, "other": "ask"}
        return {key: self.settings.get(key) for key in ("extent", "visibility", "other", "auxiliary")}

    # ------------------------------------------------------------------ #
    def run(self):
        base_root = self.base.root if self.base is not None else None
        merger = Merger(base_root, self.ours.root, self.theirs.root, self.policies(),
                        self.choices, self.overrides, self.mine_side)
        root = detach(merger.run())
        fixes = []
        if self.mode == MODE_MERGE and self.settings.get("repair", True):
            fixes = repair(root, merger.layer_names)
        entities = {}

        def entity(ref):
            item = entities.get(ref.id)
            if item is None:
                item = entities[ref.id] = Entity(ref, schema.entity_label(ref, merger.layer_names))
            return item

        conflicts = []
        for conflict in merger.conflicts:
            if conflict.category in (schema.META, schema.ATTACHMENT):
                # regenerated ids, save date...: decided by rule, shown as a kept change, not as a conflict
                merger.changes.append(Change(conflict.path, conflict.choice, "changed", conflict.kind, conflict.name,
                                             conflict.entity, conflict.values, policy=True))
            else:
                conflicts.append(conflict)
                entity(conflict.entity).conflicts.append(conflict)
        for change in merger.changes:
            entity(change.entity).changes.append(change)
        for fix in fixes:
            entity(schema.entity_of(fix.path)).fixes.append(fix)
        order = [schema.GROUP_LAYERS, schema.GROUP_THEMES, schema.GROUP_LAYOUTS, schema.GROUP_PROJECT]
        ordered = sorted(entities.values(), key=lambda e: (order.index(e.ref.group), e.label.casefold()))
        self.result = Result(root, conflicts, merger.changes, fixes, ordered)
        self.result.layer_names = merger.layer_names
        return self.result

    # ------------------------------------------------------------------ #
    def elements(self, path):
        """(base, ours, theirs) elements at ``path``."""
        return tuple(find_path(doc.root, path) if doc is not None else None
                     for doc in (self.base, self.ours, self.theirs))

    def take_entity(self, entity, side):
        """Take a whole layer / theme / layout from one side (None: back to the merge)."""
        if entity.ref.prefix is None:
            for conflict in entity.conflicts:
                self.choose(conflict, side)
            return
        if side is None:
            self.overrides.pop(entity.ref.prefix, None)
        else:
            self.overrides[entity.ref.prefix] = side

    def entity_override(self, entity):
        return self.overrides.get(entity.ref.prefix) if entity.ref.prefix is not None else None

    def choose(self, conflict, side):
        if side is None:
            self.choices.pop(conflict.id, None)
        else:
            self.choices[conflict.id] = side

    def take_all(self, side):
        """Every conflict resolved with one side (the automatic merges stay)."""
        for conflict in self.result.conflicts if self.result else []:
            self.choices[conflict.id] = side

    def side_of(self, who):
        """MINE / CLOUD -> OURS / THEIRS."""
        return self.mine_side if who == MINE else self.cloud_side if who == CLOUD else who

    # ------------------------------------------------------------------ #
    def document(self):
        if self.result is None:
            self.run()
        document = self.ours.derive(self.result.root)
        for doc in (self.base, self.theirs):
            if doc is not None:
                document.cdata_tags |= doc.cdata_tags
        if self.ours.is_qgz or self.theirs.is_qgz:
            side = self.side_of(self.settings.get("auxiliary", MINE))
            source = self.ours if side == OURS else self.theirs
            if not source.is_qgz:
                source = self.ours if self.ours.is_qgz else self.theirs
            document.archive = dict(source.archive)
            document.qgs_name = document.qgs_name or source.qgs_name
        return document

    def result_text(self):
        if self.final_text is not None:
            return self.final_text
        return xmlio.to_text(self.document())

    def result_bytes(self):
        document = self.document()
        if self.final_text is not None:
            edited = xmlio.parse_text(self.final_text, "result")      # validated before writing
            edited.archive, edited.qgs_name = document.archive, document.qgs_name
            return xmlio.to_bytes(edited) if document.is_qgz else self.final_text.encode("utf-8")
        return xmlio.to_bytes(document)

    def write(self, path):
        data = self.result_bytes()
        with open(path, "wb") as handle:
            handle.write(data)
