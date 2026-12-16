"""The sliders of the player bar and the mini player: a thin line, filled up to a round knob.

The theme's own slider is a thick box whose handle hides the place it points at. This one is used like ttk.Scale
(from_, to, variable, command, get, cget("to")); a click beside the knob takes it there, ready to be dragged on."""
import tkinter as tk

HEIGHT, LINE, KNOB = 18, 4, 13  # pixels


def _mix(a, b, part):
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * part + int(b[i:i + 2], 16) * (1 - part)):02x}" for i in (1, 3, 5))


def knob(master, color, back):
    """A disc with smooth edges, which Tk's own ovals do not have on Windows."""
    img = tk.PhotoImage(master=master, width=KNOB, height=KNOB)
    middle, spots = KNOB / 2, (.125, .375, .625, .875)
    for y in range(KNOB):
        for x in range(KNOB):
            part = sum((x + a - middle) ** 2 + (y + b - middle) ** 2 <= middle ** 2 for a in spots for b in spots) / 16
            if part:
                img.put(_mix(color, back, part), (x, y))
    return img


class Slider(tk.Canvas):
    """`palette()` gives the theme's colours; `command(value)` hears of every move made by hand."""

    def __init__(self, master, palette, variable, from_=0, to=100, command=None, length=100):
        super().__init__(master, width=length, height=HEIGHT, highlightthickness=0, borderwidth=0, takefocus=0)
        self._palette, self._var, self._from, self._to, self._command = palette, variable, float(from_), float(to), command
        self._back = self.create_line(0, 0, 0, 0, width=LINE, capstyle="round")
        self._done = self.create_line(0, 0, 0, 0, width=LINE, capstyle="round")
        self._knob = self.create_image(0, HEIGHT // 2)
        self._at = None  # where the knob is drawn, so that a song playing on does not draw the same thing again
        tag = f"Slider{id(self)}"
        self.bindtags((tag, *self.bindtags()))  # it moves first; then comes what the app binds to it
        for event in ("<ButtonPress-1>", "<B1-Motion>"):
            self.bind_class(tag, event, self._to_mouse)
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<<ThemeChanged>>", lambda e: self._colors())
        self._trace = variable.trace_add("write", lambda *_: self._draw())
        self.bind("<Destroy>", lambda e: variable.trace_remove("write", self._trace))
        self._colors()

    def _colors(self):
        p = self._palette()
        self.configure(bg=p["surface"])
        self.itemconfigure(self._back, fill=p["border"])
        self.itemconfigure(self._done, fill=p["accent"])
        self._image = knob(self, p["fg"], p["surface"])
        self.itemconfigure(self._knob, image=self._image)
        self._at = None
        self._draw()

    def _draw(self):
        width, r = self.winfo_width(), KNOB // 2 + 1
        part = (self.get() - self._from) / (self._to - self._from) if self._to > self._from else 0
        x = round(r + (width - 2 * r) * min(1.0, max(0.0, part)))
        if self._at == (x, width):
            return
        self._at, y = (x, width), HEIGHT // 2
        self.coords(self._back, r, y, max(r, width - r), y)
        self.coords(self._done, r, y, x, y)
        self.coords(self._knob, x, y)

    def _to_mouse(self, e):
        r = KNOB // 2 + 1
        part = min(1.0, max(0.0, (e.x - r) / max(1, self.winfo_width() - 2 * r)))
        self._var.set(self._from + part * (self._to - self._from))
        if self._command:
            self._command(self._var.get())

    def get(self):
        return float(self._var.get())

    def cget(self, key):
        return self._to if key == "to" else super().cget(key)

    def configure(self, cnf=None, **kw):
        if "to" in kw:
            self._to = float(kw.pop("to"))
            self._at = None
            self._draw()
            if not kw:
                return None
        return super().configure(cnf, **kw)
