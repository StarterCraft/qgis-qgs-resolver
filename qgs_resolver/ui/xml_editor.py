"""XML editor: fix a file that cannot be parsed, or hand-edit one element of the result.

A plain-text editor with line numbers, XML colouring, search, "Check" and a
jump to the parse error. OK is only possible with well-formed XML.
"""

import re

from ..core import xmlio
from ..core.i18n import tr
from .qt import QAction, QShortcut, Qt, QtCore, QtGui, QtWidgets, fit_to_screen, theme_icon

CONFLICT_MARKER = re.compile(r"^(<{7}|={7}|>{7})( |$)", re.MULTILINE)


class XmlHighlighter(QtGui.QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        dark = QtWidgets.QApplication.palette().color(QtGui.QPalette.ColorRole.Base).lightness() < 128

        def fmt(light, dark_color, bold=False):
            text_format = QtGui.QTextCharFormat()
            text_format.setForeground(QtGui.QColor(dark_color if dark else light))
            if bold:
                text_format.setFontWeight(QtGui.QFont.Weight.Bold)
            return text_format

        self.rules = [
            (re.compile(r"</?[\w:.\-]+|/?>"), fmt("#1f4fa3", "#7fb2ff")),
            (re.compile(r"\s[\w:.\-]+(?==)"), fmt("#a33a1f", "#ffb07f")),
            (re.compile(r'"[^"]*"'), fmt("#2a7a2a", "#9fdc8f")),
            (re.compile(r"<!--.*?-->|<!\[CDATA\[|\]\]>|<!DOCTYPE[^>]*>"), fmt("#808080", "#a0a0a0")),
            (CONFLICT_MARKER, fmt("#c00000", "#ff6060", bold=True)),
        ]

    def highlightBlock(self, text):
        for pattern, text_format in self.rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), text_format)


class _LineNumbers(QtWidgets.QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QtCore.QSize(self.editor.number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_numbers(event)


class CodeEdit(QtWidgets.QPlainTextEdit):
    """QPlainTextEdit with line numbers and marked lines."""

    def __init__(self, parent=None, read_only=False):
        super().__init__(parent)
        font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        self.setFont(font)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.setReadOnly(read_only)
        self.numbers = _LineNumbers(self)
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._update_numbers)
        self._update_margin()
        self.highlighter = XmlHighlighter(self.document())
        self.marks = []

    def number_width(self):
        digits = len(str(max(1, self.blockCount())))
        return 10 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margin(self, *_):
        self.setViewportMargins(self.number_width(), 0, 0, 0)

    def _update_numbers(self, rect, dy):
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        rect = self.contentsRect()
        self.numbers.setGeometry(QtCore.QRect(rect.left(), rect.top(), self.number_width(), rect.height()))

    def paint_numbers(self, event):
        painter = QtGui.QPainter(self.numbers)
        palette = self.palette()
        painter.fillRect(event.rect(), palette.color(QtGui.QPalette.ColorRole.AlternateBase))
        painter.setPen(palette.color(QtGui.QPalette.ColorRole.PlaceholderText))
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        height = self.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible():
                painter.drawText(0, top, self.numbers.width() - 4, height, Qt.AlignmentFlag.AlignRight,
                                 str(block.blockNumber() + 1))
            top += round(self.blockBoundingRect(block).height())
            block = block.next()

    def mark_lines(self, lines, color):
        """Background colour on 0-based ``lines`` (replaces previous marks)."""
        selections = []
        for line in lines:
            block = self.document().findBlockByNumber(line)
            if not block.isValid():
                continue
            selection = QtWidgets.QTextEdit.ExtraSelection()
            selection.format.setBackground(color)
            selection.format.setProperty(QtGui.QTextFormat.Property.FullWidthSelection, True)
            selection.cursor = QtGui.QTextCursor(block)
            selections.append(selection)
        self.setExtraSelections(selections)

    def go_to(self, line, column=1):
        block = self.document().findBlockByNumber(max(0, line - 1))
        cursor = QtGui.QTextCursor(block)
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.Right, QtGui.QTextCursor.MoveMode.MoveAnchor,
                            max(0, min(column - 1, block.length() - 1)))
        self.setTextCursor(cursor)
        self.centerCursor()
        self.setFocus()


class XmlEditorDialog(QtWidgets.QDialog):
    """Edit XML text until it is well-formed. ``fragment``: one element instead of a whole project."""

    def __init__(self, title, text, parent=None, error=None, hint="", fragment=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMinMaxButtonsHint)
        self.setSizeGripEnabled(True)
        fit_to_screen(self, 1000, 700)
        self.fragment = fragment
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        toolbar = QtWidgets.QToolBar(self)
        toolbar.setIconSize(QtCore.QSize(20, 20))
        check = QAction(theme_icon("mIconSuccess.svg"), tr("Check XML"), self)
        check.triggered.connect(self.check)
        toolbar.addAction(check)
        self.goto_error = QAction(theme_icon("mIconWarning.svg"), tr("Go to the error"), self)
        self.goto_error.triggered.connect(self._go_to_error)
        toolbar.addAction(self.goto_error)
        markers = QAction(tr("Next conflict marker"), self)
        markers.triggered.connect(self._next_marker)
        toolbar.addAction(markers)
        for action in (check, self.goto_error):
            toolbar.widgetForAction(action).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        spacer = QtWidgets.QWidget(self)
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        self.find_edit = QtWidgets.QLineEdit(self)
        self.find_edit.setPlaceholderText(tr("Find… (Enter: next)"))
        self.find_edit.setClearButtonEnabled(True)
        self.find_edit.setMaximumWidth(260)
        self.find_edit.returnPressed.connect(self._find_next)
        toolbar.addWidget(self.find_edit)
        layout.addWidget(toolbar)
        QShortcut(QtGui.QKeySequence.StandardKey.Find, self, self.find_edit.setFocus)

        if hint:
            label = QtWidgets.QLabel(hint, self)
            label.setWordWrap(True)
            layout.addWidget(label)
        self.editor = CodeEdit(self)
        self.editor.setPlainText(text)
        layout.addWidget(self.editor, 1)
        self.status = QtWidgets.QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.error = None
        if error is not None:
            self._show_error(error)
            QtCore.QTimer.singleShot(0, self._go_to_error)
        else:
            self.goto_error.setEnabled(False)

    def text(self):
        return self.editor.toPlainText()

    def check(self):
        try:
            if self.fragment:
                xmlio.fragment_to_element(self.text())
            else:
                xmlio.parse_text(self.text())
        except xmlio.XmlError as error:
            self._show_error(error)
            return False
        self.error = None
        self.goto_error.setEnabled(False)
        self.editor.mark_lines([], QtGui.QColor())
        self.status.setText("✔ " + tr("The XML is well-formed."))
        return True

    def _show_error(self, error):
        self.error = error
        self.goto_error.setEnabled(bool(error.line))
        text = "⚠ " + tr("XML error: {0}").format(error.message)
        if error.line:
            text += " — " + tr("line {0}, column {1}").format(error.line, error.column)
        if CONFLICT_MARKER.search(self.text()):
            text += "\n" + tr("The text contains git conflict markers (<<<<<<<, =======, >>>>>>>): "
                              "keep one of the two versions between them and delete the markers.")
        self.status.setText(text)
        if error.line:
            self.editor.mark_lines([error.line - 1], QtGui.QColor(255, 80, 80, 90))

    def _go_to_error(self):
        if self.error is not None and self.error.line:
            self.editor.go_to(self.error.line, self.error.column)

    def _next_marker(self):
        text = self.text()
        position = self.editor.textCursor().position() + 1
        match = CONFLICT_MARKER.search(text, position) or CONFLICT_MARKER.search(text)
        if match:
            line = text.count("\n", 0, match.start()) + 1
            self.editor.go_to(line)

    def _find_next(self):
        needle = self.find_edit.text()
        if needle and not self.editor.find(needle):
            self.editor.moveCursor(QtGui.QTextCursor.MoveOperation.Start)
            self.editor.find(needle)

    def accept(self):
        if self.check():
            super().accept()
