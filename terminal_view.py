"""Qt terminal presentation. Only the remote PTY echoes input."""

import sys
from collections import deque

import pyte
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QTextEdit,
)


class Screen(pyte.Screen):
    def __init__(self, write):
        self.write_process_input = write
        self.scrolled = deque(maxlen=2000)
        self.saved = None
        super().__init__(80, 24)

    def report_device_attributes(self, *args, **kwargs):
        # tmux's DA probe can expire before a radio reply arrives. Late
        # replies are interpreted as shell keystrokes, so leave it unanswered.
        pass

    def index(self):
        if self.saved is None and not self.margins and self.cursor.y == self.lines - 1:
            self.scrolled.append(self.buffer[0])
        super().index()

    def set_mode(self, *modes, **kwargs):
        if kwargs.get("private") and 1049 in modes and self.saved is None:
            self.saved = (self.buffer, self.cursor, self.columns, self.lines)
            self.buffer = pyte.Screen(self.columns, self.lines).buffer
            self.cursor = pyte.Screen(self.columns, self.lines).cursor
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes, **kwargs):
        if kwargs.get("private") and 1049 in modes and self.saved is not None:
            size = self.lines, self.columns
            self.buffer, self.cursor, self.columns, self.lines = self.saved
            self.saved = None
            self.resize(*size)
        super().reset_mode(*modes, **kwargs)


PALETTE = dict(
    zip(
        ["black", "red", "green", "brown", "blue", "magenta", "cyan", "white", "brightblack", "brightred", "brightgreen", "brightbrown", "brightblue", "brightmagenta", "brightcyan", "brightwhite"],
        ["354458", "ff828c", "67e0aa", "e6c374", "82b6ff", "c39bf3", "65d7e4", "dce6f1", "8192a7", "ffaab0", "a1f2cb", "f3d899", "b4d3ff", "e7baff", "98eff7", "ffffff"],
    )
)


def color(value, default):
    return QColor("#" + (default if value == "default" else PALETTE.get(value, value)))


def style(cell):
    fmt = QTextCharFormat()
    fg, bg = color(cell.fg, "dce6f1"), color(cell.bg, "101923")
    if cell.reverse:
        fg, bg = bg, fg
    fmt.setForeground(fg)
    fmt.setBackground(bg)
    fmt.setFontWeight(700 if cell.bold else 400)
    fmt.setFontUnderline(cell.underscore)
    fmt.setFontItalic(cell.italics)
    fmt.setFontStrikeOut(cell.strikethrough)
    return fmt


K = Qt.Key
KEYS = {
    K.Key_Return: "\r",
    K.Key_Enter: "\r",
    K.Key_Backspace: "\x7f",
    K.Key_Tab: "\t",
    K.Key_Backtab: "\x1b[Z",
    K.Key_Escape: "\x1b",
    K.Key_Delete: "\x1b[3~",
    K.Key_PageUp: "\x1b[5~",
    K.Key_PageDown: "\x1b[6~",
    K.Key_Insert: "\x1b[2~",
}
ARROWS = {
    K.Key_Up: "A",
    K.Key_Down: "B",
    K.Key_Right: "C",
    K.Key_Left: "D",
    K.Key_Home: "H",
    K.Key_End: "F",
}
for i, seq in enumerate(
    ["OP", "OQ", "OR", "OS", "[15~", "[17~", "[18~", "[19~", "[20~", "[21~", "[23~", "[24~"]
):
    KEYS[K.Key_F1 + i] = "\x1b" + seq


class TerminalView(QPlainTextEdit):
    inputBytes = Signal(bytes)
    resized = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Jetson terminal")
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setMaximumBlockCount(2300)
        self.setStyleSheet(
            "QPlainTextEdit { background:#101923; color:#dce6f1; border:0; padding:8px; selection-background-color:#315578; }"
        )
        self.screen = Screen(self.send)
        self.parser = pyte.ByteStream(self.screen)
        self.set_size(12)
        self.live_lines = 0

    def set_size(self, points):
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(max(8, min(22, points)))
        self.setFont(font)
        self.update_size()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "screen"):
            self.update_size()

    def update_size(self):
        fm = self.fontMetrics()
        cols = max(
            20,
            min(320, int((self.viewport().width() - 10) * 100 / fm.horizontalAdvance("M" * 100))),
        )
        lines = max(4, min(150, (self.viewport().height() - 10) // fm.lineSpacing()))
        if (cols, lines) != self.dimensions():
            self.screen.resize(lines, cols)
            self.resized.emit(cols, lines)

    def dimensions(self):
        return self.screen.columns, self.screen.lines

    def send(self, text):
        if text:
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
            self.inputBytes.emit(text.encode())

    def feed(self, data):
        self.parser.feed(data)
        self.render_screen()

    def render_screen(self):
        screen = self.screen
        bar = self.verticalScrollBar()
        old = bar.value()
        bottom = old >= bar.maximum() - 1
        selection = self.textCursor()
        sel = selection.anchor(), selection.position()
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self.live_lines:
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            if self.live_lines > 1:
                cursor.movePosition(
                    QTextCursor.MoveOperation.PreviousBlock,
                    QTextCursor.MoveMode.MoveAnchor,
                    self.live_lines - 1,
                )
            cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        cursor.beginEditBlock()

        def line(row):
            start = 0
            for x in range(1, screen.columns + 1):
                if x == screen.columns or row[x][1:] != row[start][1:]:
                    cursor.insertText(
                        "".join(row[i].data for i in range(start, x)), style(row[start])
                    )
                    start = x

        while screen.scrolled:
            line(screen.scrolled.popleft())
            cursor.insertBlock()
        marks = []
        for y in range(screen.lines):
            if y:
                cursor.insertBlock()
            start = cursor.position()
            row = screen.buffer[y]
            line(row)
            if y == screen.cursor.y and not screen.cursor.hidden:
                mark = QTextEdit.ExtraSelection()
                mark.cursor = QTextCursor(cursor)
                offset = (
                    len(
                        "".join(
                            row[i].data for i in range(min(screen.columns - 1, screen.cursor.x))
                        ).encode("utf-16-le")
                    )
                    // 2
                )
                mark.cursor.setPosition(start + offset)
                mark.cursor.movePosition(
                    QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor
                )
                mark.format.setBackground(QColor("#63dec5"))
                mark.format.setForeground(QColor("#101923"))
                marks.append(mark)
        cursor.endEditBlock()
        self.live_lines = screen.lines
        self.setExtraSelections(marks)
        if sel[0] != sel[1] and max(sel) < self.document().characterCount():
            selection.setPosition(sel[0])
            selection.setPosition(sel[1], QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(selection)
        bar.setValue(bar.maximum() if bottom else old)

    def paste_text(self):
        text = QApplication.clipboard().text().replace("\r\n", "\n").replace("\r", "\n")
        if not text:
            return
        if len(text.encode()) > 4096 or any(ord(c) < 32 and c not in "\n\t" for c in text):
            QMessageBox.warning(
                self, "Paste", "Paste up to 4 KiB of plain text without control codes."
            )
            return
        if (
            "\n" in text
            and QMessageBox.question(
                self,
                "Paste multiple lines",
                "Pasting multiple lines may execute commands. Continue?",
                defaultButton=QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if 2004 << 5 in self.screen.mode:
            text = "\x1b[200~" + text + "\x1b[201~"
        self.send(text)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("Copy", self.copy).setEnabled(self.textCursor().hasSelection())
        menu.addAction("Paste", self.paste_text)
        menu.addAction("Select all", self.selectAll)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def event(self, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (K.Key_Tab, K.Key_Backtab):
            self.keyPressEvent(event)
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        key, mods = event.key(), event.modifiers()
        mac = sys.platform == "darwin"
        shortcut = Qt.ControlModifier if mac else Qt.ControlModifier | Qt.ShiftModifier
        if mods == shortcut and key in (K.Key_C, K.Key_V):
            self.copy() if key == K.Key_C else self.paste_text()
            return
        if mac and mods & Qt.ControlModifier:
            super().keyPressEvent(event)
            return
        if key in ARROWS:
            text = ("\x1bO" if 32 in self.screen.mode else "\x1b[") + ARROWS[key]
        elif mods & (Qt.MetaModifier if mac else Qt.ControlModifier) and 64 <= key <= 95:
            text = chr(key - 64)
        else:
            text = KEYS.get(key, event.text())
        if text and mods & Qt.AltModifier and not mac:
            text = "\x1b" + text
        self.send(text)
