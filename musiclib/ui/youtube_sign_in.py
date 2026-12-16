"""The YouTube sign-in window: whose sign-in downloads may use when YouTube refuses them without one (youtube_login.py)."""
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from .. import updates
from .. import youtube_login as yt

LOOK_EVERY = 1500  # ms between looks at whether you have signed in, while the window is open


class YouTubeSignIn:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    _sign_in_window = None

    def youtube_sign_in(self, again=None, songs=0):
        """Download > YouTube sign-in. After a download that YouTube refused, `again` downloads those `songs` again."""
        if self._sign_in_window is not None:
            self._sign_in_window["win"].destroy()
        holder = self.grab_current()  # a window that keeps the clicks to itself: they have to come here for a while
        win = self._toplevel("YouTube sign-in", "640x480", (False, False))
        chosen = yt.choice(self.lib)
        way = tk.StringVar(value="file" if chosen.startswith("file:") else chosen or "firefox")
        file = tk.StringVar(value=chosen[5:] if chosen.startswith("file:") else "")
        said = {"firefox": tk.StringVar(), "file": tk.StringVar()}
        state = dict(win=win, way=way, file=file, said=said, waiting=False, stamp=None, ready=False)

        ttk.Label(win, text="YouTube sometimes refuses a download until somebody signs in, to see that you are not a bot or "
                  "to check your age. musiclib can then use your own YouTube sign-in. It only does that once YouTube has "
                  "refused a song without one.", wraplength=610).pack(anchor="w", padx=14, pady=(12, 8))

        def option(value, text):
            ttk.Radiobutton(win, text=text, value=value, variable=way, command=save).pack(anchor="w", padx=14, pady=(8, 0))
            if value in said:
                row = ttk.Frame(win)
                row.pack(fill="x", padx=(38, 14), pady=(2, 0))
                state[value] = ttk.Button(row, style="Side.TButton", command=firefox if value == "firefox" else choose)
                state[value].pack(side="left")
                ttk.Label(row, textvariable=said[value], wraplength=370).pack(side="left", padx=10)

        def save():
            """Keep the choice, and see whether it has a sign-in."""
            if way.get() == "file" and not file.get():
                return choose()
            self.lib.set_setting(yt.SETTING, {"file": f"file:{file.get()}", "never": yt.NEVER}.get(way.get()))
            state["stamp"] = None
            look()

        def firefox():
            if yt.firefox_program() is None:
                webbrowser.open(yt.GET_FIREFOX)
                return
            try:
                yt.open_firefox()
            except OSError as exc:
                return messagebox.showerror("YouTube sign-in", f"Firefox did not open:\n{exc}", parent=win)
            state["waiting"] = True
            way.set("firefox")
            save()

        def choose():
            path = filedialog.askopenfilename(title="cookies.txt file", parent=win, filetypes=[
                ("Cookies", "*.txt"), ("All files", "*.*")])
            if path:
                file.set(path)
                way.set("file")
                save()
            elif not file.get() and way.get() == "file":
                way.set({"never": "never"}.get(yt.choice(self.lib), "firefox"))

        def look():
            stamp = (yt.stamp(), way.get(), file.get(), state["waiting"])
            if stamp == state["stamp"]:
                return
            state["stamp"] = stamp
            there = yt.firefox_program() is not None
            has = yt.ready(("firefox", None))
            state["firefox"].configure(text="Get Firefox..." if not there and not has else
                                       "Open YouTube in Firefox" if has else "Sign in with Firefox...",
                                       style="Side.TButton" if has or way.get() != "firefox" else "Accent.TButton")
            said["firefox"].set(
                "\u2713 Signed in to YouTube." + (" Nothing else to do." if updates.deno() else "") if has else
                "Firefox is not on this computer." if not there else
                "Waiting for you to sign in, in the Firefox window that opened..." if state["waiting"] else
                "Not signed in to YouTube yet.")
            state["file"].configure(text="Choose the file...")
            in_file = bool(file.get()) and yt.ready((None, file.get()))
            said["file"].set("" if not file.get() else f"\u2713 It has a YouTube sign-in: {file.get()}" if in_file else
                             f"No YouTube sign-in that is still good in {file.get()}")
            state["ready"] = {"firefox": has, "file": in_file}.get(way.get(), False)
            if state["ready"] and not updates.deno():
                helper.pack(fill="x", padx=14, pady=(12, 0), before=small)
            else:
                helper.pack_forget()
            win.geometry(f"640x{win.winfo_reqheight()}")
            if again:
                state["again"].configure(state="normal" if state["ready"] else "disabled")

        def keep_looking():
            look()
            win.after(LOOK_EVERY, keep_looking)

        def try_again():
            win.destroy()
            again()

        def closed(event):
            if event.widget is win:
                self._sign_in_window = None
                if holder is not None and holder.winfo_exists():
                    holder.grab_set()

        option("firefox", "Use the one in Firefox")
        option("file", "Use a cookies.txt file, exported from another browser")
        option("never", "Never use a sign-in")
        helper = ttk.Frame(win)  # shown once there is a sign-in and no Deno
        ttk.Button(helper, text="Get Deno...", style="Accent.TButton", command=lambda: self.get_deno(
            lambda: state.update(stamp=None), win)).pack(side="left")
        ttk.Label(helper, wraplength=470, text="One more thing: downloading with a sign-in needs a helper program, Deno.").pack(
            side="left", padx=10)
        small = ttk.Label(win, style="Dim.TLabel", wraplength=610, text="You sign in on YouTube's own page: musiclib does not see your "
                  "password, and keeps no copy of the sign-in. It has to be Firefox because Chrome and Edge lock theirs on "
                  "Windows, so that no other program can use it.\n\nFor hundreds of downloads, a second Google account is "
                  "safer: YouTube may limit one that downloads a lot.")
        small.pack(anchor="w", padx=14, pady=(14, 6))
        bar = ttk.Frame(win)
        bar.pack(side="bottom", fill="x", padx=14, pady=(6, 12))
        if again:
            state["again"] = ttk.Button(bar, text=f"Try the {songs} songs again" if songs != 1 else "Try the song again",
                                        style="Accent.TButton", command=try_again)
            state["again"].pack(side="left")
        ttk.Button(bar, text="Close", width=9, command=win.destroy).pack(side="right")
        state.update(save=save, open=firefox, choose=choose, look=look, helper=helper)
        self._sign_in_window = state
        win.bind("<Destroy>", closed)
        win.bind("<Escape>", lambda e: win.destroy())
        keep_looking()
        win.update_idletasks()
        win.geometry(f"640x{win.winfo_reqheight()}")
        if holder is not None:
            win.transient(holder)
            win.grab_set()

    def _offer_sign_in(self, title, why):
        """Something other than a download was refused: say it, with the way out."""
        if messagebox.askyesno(title, f"{why}.\n\nmusiclib can use your own YouTube sign-in for this. Set that up now?"):
            self.youtube_sign_in()
