"""Texts too long for their place end in "…" instead of in half a letter."""
from tkinter import font as tkfont
from tkinter import ttk

from .. import theme

DOTS = "\u2026"


class TextFit:
    """fit(text, room): the text, cut to so many pixels. It adds up the widths of the letters, which it asks Tk only once
    each, so a screen full of table cells takes next to no time."""

    def __init__(self, widget, font=theme.FONT):
        self._font = tkfont.Font(root=widget, font=font)
        self._wide = {}

    def _width(self, c):
        w = self._wide.get(c)
        if w is None:
            w = self._wide[c] = self._font.measure(c)
        return w

    def __call__(self, text, room):
        used, keep, short = 0, 0, room - self._width(DOTS)
        for i, c in enumerate(text, 1):
            used += self._width(c)
            if used <= short:
                keep = i
            elif used > room:
                return text[:keep].rstrip() + DOTS
        return text


class FitLabel(ttk.Label):
    """A line of text that takes the width it is given, never more. `variable` holds the whole text."""

    def __init__(self, master, variable, font=theme.FONT, **kw):
        super().__init__(master, width=1, **kw)
        self._var, self._fit = variable, TextFit(self, font)
        side = ttk.Style(self).lookup(self.cget("style"), "padding") or "0"
        side = side[0] if isinstance(side, tuple) else str(side).split()[0]
        self._sides = 4 + 2 * self.winfo_pixels(side)  # what the style leaves free at the left and the right
        self._trace = variable.trace_add("write", lambda *_: self._show())
        self.bind("<Configure>", lambda e: self._show())
        self.bind("<Destroy>", lambda e: variable.trace_remove("write", self._trace))

    def _show(self):
        room = self.winfo_width() - self._sides
        text = self._var.get()
        text = self._fit(text, room) if room > 1 else text
        if text != self.cget("text"):
            self.configure(text=text)
