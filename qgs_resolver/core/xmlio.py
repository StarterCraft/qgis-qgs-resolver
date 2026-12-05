"""Reading and writing QGIS project XML the way QGIS itself writes it.

Pure Python (no Qt), so the git merge driver starts fast.

* The parser keeps what ElementTree loses: the prolog (``<!DOCTYPE qgis ...>``),
  the difference between ``<a/>`` and ``<a></a>`` (``text`` is ``None`` or ``""``)
  and the tags written as CDATA.
* The writer copies QDom's output (``QDomDocument::save(stream, 2)``): two spaces
  per level, the same escaping rules, the newline style of the input. A file that
  went through parse -> write unchanged is byte for byte identical, so merged
  files produce small git diffs.
* ``.qgz`` archives are opened transparently: the ``.qgs`` inside is merged, the
  other members (auxiliary storage ``.qgd``, attachments) are carried over.
"""

import hashlib
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.parsers import expat

ZIP_MAGIC = b"PK\x03\x04"
BOM = "﻿"


class XmlError(Exception):
    """The XML cannot be parsed: message, 1-based line and column, and the text."""

    def __init__(self, message, line=0, column=0, text="", source=""):
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column
        self.text = text
        self.source = source

    def __str__(self):
        where = " (line {}, column {})".format(self.line, self.column) if self.line else ""
        return "{}{}{}".format(self.source + ": " if self.source else "", self.message, where)


class Document:
    """A parsed project: prolog + root element (+ the rest of the .qgz archive)."""

    def __init__(self, root, prolog="", newline="\n", archive=None, qgs_name=None, cdata_tags=None):
        self.root = root
        self.prolog = prolog
        self.newline = newline
        self.archive = archive or {}            # .qgz members except the project XML: name -> bytes
        self.qgs_name = qgs_name                # name of the .qgs member inside the .qgz
        self.cdata_tags = set(cdata_tags or ())  # tags QGIS writes as <![CDATA[...]]>

    @property
    def is_qgz(self):
        return self.qgs_name is not None

    def derive(self, root):
        """A new document with another root and the same file framing."""
        return Document(root, self.prolog, self.newline, dict(self.archive), self.qgs_name, self.cdata_tags)


# --------------------------------------------------------------------------- #
#  Parsing
# --------------------------------------------------------------------------- #
_CHUNK = 1 << 20


def parse_text(text, source="", progress=None):
    """Parse project XML text into a Document. Raises XmlError.

    ``progress(fraction)`` is called while parsing (big projects take seconds).
    """
    if text.startswith(BOM):
        text = text[1:]
    if not text.strip():
        raise XmlError("The file is empty", source=source, text=text)
    newline = "\r\n" if "\r\n" in text[:4096] else "\n"
    match = re.search(r"<(?![?!])", text)
    prolog = text[:match.start()] if match else ""

    raw = text.encode("utf-8")
    parser = expat.ParserCreate("utf-8")
    parser.buffer_text = True
    stack, root_holder, texts, cdata_tags = [], [], [], set()

    def start(tag, attrs):
        element = ET.Element(tag, attrs)
        if stack:
            stack[-1].append(element)
        else:
            root_holder.append(element)
        stack.append(element)
        texts.append([])

    def end(_tag):
        element = stack.pop()
        content = "".join(texts.pop())
        if len(element):
            element.text = content if content.strip() else None
        elif content:
            element.text = content
        elif raw.startswith(b"</", parser.CurrentByteIndex):
            element.text = ""        # <a></a>, not <a/>
        else:
            element.text = None

    def data(chunk):
        if texts:
            texts[-1].append(chunk)

    def cdata():
        if stack:
            cdata_tags.add(stack[-1].tag)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data
    parser.StartCdataSectionHandler = cdata
    try:
        if progress is None:
            parser.Parse(raw, True)
        else:
            for offset in range(0, len(raw), _CHUNK):
                parser.Parse(raw[offset:offset + _CHUNK], offset + _CHUNK >= len(raw))
                progress(min(1.0, (offset + _CHUNK) / len(raw)))
    except expat.ExpatError as error:
        message = expat.ErrorString(error.code)
        raise XmlError(message[:1].upper() + message[1:], error.lineno, error.offset + 1, text, source) from None
    if not root_holder:
        raise XmlError("No root element", text=text, source=source)
    return Document(root_holder[0], prolog, newline, cdata_tags=cdata_tags)


def parse_bytes(data, source="", progress=None):
    """Parse a .qgs or a .qgz (detected by content: git temp files have no extension)."""
    if data.startswith(ZIP_MAGIC):
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as error:
            raise XmlError("Broken .qgz archive: {}".format(error), source=source) from None
        names = [name for name in archive.namelist() if name.lower().endswith(".qgs")]
        if not names:
            raise XmlError("The .qgz archive contains no .qgs project", source=source)
        members = {name: archive.read(name) for name in archive.namelist() if name != names[0]}
        document = parse_text(decode(archive.read(names[0])), source, progress)
        document.archive = members
        document.qgs_name = names[0]
        return document
    return parse_text(decode(data), source, progress)


def decode(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def read_file(path):
    with open(path, "rb") as handle:
        return parse_bytes(handle.read(), path)


def project_text(data):
    """The project XML of raw file bytes (.qgs or .qgz) as text, unparsed (for the XML editor)."""
    if data.startswith(ZIP_MAGIC):
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            return ""
        names = [name for name in archive.namelist() if name.lower().endswith(".qgs")]
        return decode(archive.read(names[0])) if names else ""
    return decode(data)


def replace_project_text(data, text):
    """File bytes with the project XML replaced by ``text`` (keeps the other .qgz members)."""
    if not data.startswith(ZIP_MAGIC):
        return text.encode("utf-8")
    source = zipfile.ZipFile(io.BytesIO(data))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            content = text.encode("utf-8") if name.lower().endswith(".qgs") else source.read(name)
            target.writestr(name, content)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
#  Writing (QDom style)
# --------------------------------------------------------------------------- #
_ATTR_ESCAPES = {"&": "&amp;", "<": "&lt;", '"': "&quot;", "\n": "&#xa;", "\r": "&#xd;", "\t": "&#x9;"}
_TEXT_ESCAPES = {"&": "&amp;", "<": "&lt;", "\r": "&#xd;"}
_ATTR_RE = re.compile('[&<"\n\r\t]')
_TEXT_RE = re.compile("[&<\r]")


def escape_attr(value):
    value = _ATTR_RE.sub(lambda m: _ATTR_ESCAPES[m.group()], value)
    return value.replace("]]>", "]]&gt;")


def escape_text(value):
    value = _TEXT_RE.sub(lambda m: _TEXT_ESCAPES[m.group()], value)
    return value.replace("]]>", "]]&gt;")


def element_to_string(element, level=0, newline="\n", cdata_tags=()):
    out = []
    _write(element, level, out, newline, cdata_tags)
    return "".join(out)


def _write(element, level, out, newline, cdata_tags):
    indent = "  " * level
    attrs = "".join(' {}="{}"'.format(name, escape_attr(value)) for name, value in element.attrib.items())
    if len(element):
        out.append("{}<{}{}>".format(indent, element.tag, attrs))
        if element.text and element.text.strip():
            out.append(escape_text(element.text))
        out.append(newline)
        for child in element:
            _write(child, level + 1, out, newline, cdata_tags)
        out.append("{}</{}>{}".format(indent, element.tag, newline))
    elif element.text is None:
        out.append("{}<{}{}/>{}".format(indent, element.tag, attrs, newline))
    else:
        text = element.text
        if element.tag in cdata_tags and "]]>" not in text:
            text = "<![CDATA[" + text + "]]>"
        else:
            text = escape_text(text)
        out.append("{}<{}{}>{}</{}>{}".format(indent, element.tag, attrs, text, element.tag, newline))


def to_text(document):
    return document.prolog + element_to_string(document.root, 0, document.newline, document.cdata_tags)


def to_bytes(document):
    data = to_text(document).encode("utf-8")
    if not document.is_qgz:
        return data
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(document.qgs_name, data)
        for name, content in document.archive.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def write_file(document, path):
    with open(path, "wb") as handle:
        handle.write(to_bytes(document))


def fragment_to_element(text):
    """Parse an XML fragment typed by the user (one element). Raises XmlError."""
    return parse_text(text.strip(), "fragment").root


# --------------------------------------------------------------------------- #
#  Comparison
# --------------------------------------------------------------------------- #
class Signatures:
    """Memoised content hashes of subtrees: equal hash <=> equal XML (attribute order ignored)."""

    def __init__(self):
        self._cache = {}

    def __call__(self, element):
        if element is None:
            return None
        cached = self._cache.get(id(element))
        if cached is not None and cached[0] is element:
            return cached[1]
        digest = hashlib.sha1()
        digest.update(element.tag.encode("utf-8"))
        for name in sorted(element.attrib):
            digest.update(b"\x01" + name.encode("utf-8") + b"\x02" + element.attrib[name].encode("utf-8"))
        digest.update(b"\x03" + norm_text(element).encode("utf-8"))
        for child in element:
            digest.update(b"\x04" + self(child))
        value = digest.digest()
        self._cache[id(element)] = (element, value)
        return value


def norm_text(element):
    """Text content where <a/>, <a></a> and indentation whitespace are the same."""
    if element is None:
        return None
    text = element.text or ""
    if len(element) and not text.strip():
        return ""
    return text
