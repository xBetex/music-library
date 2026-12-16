"""A line of help next to a button the mouse rests on."""
import tkinter as tk

AFTER = 500  # ms


def tooltip(widget, text, app):
    """Show `text` (or what it returns, if it is a function) when the mouse rests on `widget`. `app`: the App, for its
    colours."""
    state = {"after": None, "win": None}

    def show():
        state["after"] = None
        said = text() if callable(text) else text
        if not said:
            return
        state["win"] = win = tk.Toplevel(widget)
        win.overrideredirect(True)
        win.attributes("-topmost", True)  # the mini player may be on top too
        p = app.p
        tk.Label(win, text=said, justify="left", wraplength=420, bg=p["surface2"], fg=p["fg"], padx=8, pady=3, highlightthickness=1,
                 highlightbackground=p["border"]).pack()
        win.update_idletasks()
        x = min(widget.winfo_rootx(), widget.winfo_screenwidth() - win.winfo_reqwidth() - 4) \
            if 0 <= widget.winfo_rootx() < widget.winfo_screenwidth() else widget.winfo_rootx()
        win.geometry(f"+{x}+{widget.winfo_rooty() - win.winfo_reqheight() - 4}")

    def enter(_event):
        hide()
        state["after"] = widget.after(AFTER, show)

    def hide(_event=None):
        if state["after"] is not None:
            widget.after_cancel(state["after"])
        if state["win"] is not None:
            state["win"].destroy()
        state.update(after=None, win=None)

    widget.bind("<Enter>", enter, add="+")
    for event in ("<Leave>", "<ButtonPress>", "<Destroy>"):
        widget.bind(event, hide, add="+")
