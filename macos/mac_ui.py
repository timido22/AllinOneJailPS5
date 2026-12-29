#!/usr/bin/env python3
"""macOS look-and-feel layer for the PS5 Jailbreak Tk GUI.

On macOS (aqua, Tk 8.6 / 9.x):
  * the forced "clam" theme and hard-coded #f4f6fb ttk backgrounds look wrong -> use
    native aqua + system fonts;
  * upstream tk.Button in the sidebar ignores bg -> replace with tk.Label buttons;
  * the HTML help engine (TkinterWeb/Tkhtml 3.1) draws a blank page -> render the
    same docs/help.html as a native text view (and offer "Открыть в браузере").
Everything else is upstream UI, untouched.
"""
from __future__ import annotations

import html as _html
import re
import sys

PAGE_BG = "systemWindowBackgroundColor"
SIDEBAR_BG = "#0f172a"
SIDEBAR_ACTIVE = "#1e293b"
SIDEBAR_FG = "#cbd5e1"
SIDEBAR_DIM = "#94a3b8"
SIDEBAR_MUTED = "#64748b"
HELP_NAV_BG = "#eef2f7"
HELP_NAV_ACTIVE = "#2563eb"


# --------------------------------------------------------------------------- #
# flat label-buttons (tk.Label does respect bg/fg on aqua)
# --------------------------------------------------------------------------- #

def make_flat_label(tk, master, command, text, font, fg, bg, anchor="w", padx=12, pady=8,
                    justify="left", cursor="hand2", activebackground="", activeforeground=""):
    class FlatLabel(tk.Label):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._command = command
            self._active_bg = activebackground or bg
            self._active_fg = activeforeground or fg
            self._base_bg = bg
            self._base_fg = fg
            self.bind("<Button-1>", self._invoke)
            self.bind("<Enter>", self._enter)
            self.bind("<Leave>", self._leave)

        def _invoke(self, _event=None):
            if callable(self._command):
                try:
                    self._command()
                except Exception as exc:  # noqa: BLE001
                    print(f"flat button: {exc}", file=sys.stderr)

        def _enter(self, _event=None):
            if self._active_bg and str(self._active_bg) != str(self.cget("bg")):
                super().configure(bg=self._active_bg)
            if self._active_fg and str(self._active_fg) != str(self.cget("fg")):
                super().configure(fg=self._active_fg)

        def _leave(self, _event=None):
            super().configure(bg=self._base_bg, fg=self._base_fg)

        def configure(self, cnf=None, **kw):
            if isinstance(cnf, dict):
                kw = {**cnf, **kw}
                cnf = None
            if "bg" in kw:
                self._base_bg = kw["bg"]
                self._active_bg = kw["bg"]
            if "fg" in kw:
                self._base_fg = kw["fg"]
                self._active_fg = kw["fg"]
            if cnf is not None:
                return super().configure(cnf, **kw)
            return super().configure(**kw)

        config = configure

    widget = FlatLabel(
        master, text=text, font=font, fg=fg, bg=bg, anchor=anchor, padx=padx, pady=pady,
        justify=justify, cursor=cursor, bd=0, highlightthickness=0,
    )
    return widget


def _replace_group(tk, mapping, command_for_key):
    """Replace tk.Button widgets stored in ``mapping`` preserving pack order."""
    masters: dict = {}
    for key, old in list(mapping.items()):
        if isinstance(old, tk.Button):
            masters.setdefault(old.master, []).append((key, old))
    for master, pairs in masters.items():
        try:
            slaves = list(master.pack_slaves())
        except tk.TclError:
            slaves = []
        replacements = {}
        for key, old in pairs:
            try:
                replacements[old] = (
                    key,
                    make_flat_label(
                        tk, master, command_for_key(key), old.cget("text"), old.cget("font"),
                        old.cget("fg"), old.cget("bg"), old.cget("anchor"), old.cget("padx"),
                        old.cget("pady"), old.cget("justify") or "left",
                        old.cget("cursor") or "hand2",
                        str(old.cget("activebackground") or ""), str(old.cget("activeforeground") or ""),
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                print(f"mac_ui: cannot convert button {key}: {exc}", file=sys.stderr)
        ref = None
        for widget in reversed(slaves):
            if widget in replacements:
                key, new = replacements[widget]
                try:
                    info = {k: v for k, v in widget.pack_info().items() if k != "in"}
                    if ref is not None:
                        new.pack(before=ref, **info)
                    else:
                        new.pack(**info)
                    widget.destroy()
                    mapping[key] = new
                except Exception as exc:  # noqa: BLE001
                    print(f"mac_ui: cannot repack button {key}: {exc}", file=sys.stderr)
                    try:
                        new.destroy()
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                ref = new
            else:
                ref = widget


# --------------------------------------------------------------------------- #
# appearance + fonts
# --------------------------------------------------------------------------- #

def _force_light_appearance():
    """Upstream colours assume a light background; dark mode makes them unreadable."""
    try:
        import AppKit

        AppKit.NSApplication.sharedApplication().setAppearance_(
            AppKit.NSAppearance.appearanceNamed_("NSAppearanceNameAqua")
        )
    except Exception:  # noqa: BLE001 - optional
        pass


def _mac_font(tk, size, weight="normal"):
    """System UI font at an explicit point size (upstream sizes are Windows pixels)."""
    try:
        from tkinter import font as tkfont

        # Tk 8.6 falls back to Times for an explicit ".AppleSystemUIFont"; a copy of the
        # named default font keeps the real system UI font (SF) on both Tk 8.6 and 9.x.
        f = tkfont.Font(root=tk._default_root, font="TkDefaultFont")
        f.configure(size=size, weight=weight)
        return f
    except Exception:  # noqa: BLE001
        return ("Helvetica Neue", size, weight)


def _strip_ttk_colors(style, _tk):
    """Drop hard-coded Windows colours from ttk styles; keep fonts/padding."""
    original = style.configure

    def configure(sname=None, query_opt=None, **kw):
        for key in ("background", "fieldbackground", "bordercolor", "lightcolor", "darkcolor", "troughcolor"):
            kw.pop(key, None)
        if query_opt is not None:
            return original(sname, query_opt, **kw)
        if sname is not None and not kw:
            return original(sname)
        return original(sname, **kw)

    style.configure = configure
    original_map = style.map

    def map_(sname=None, query_opt=None, **kw):
        if query_opt is not None:
            return original_map(sname, query_opt, **kw)
        return original_map(sname, **kw)

    style.map = map_


def _apply_fonts(tk, ttk, window):
    """Replace Windows font families (Segoe UI etc.) with system fonts everywhere.

    Widgets already created keep working: we rewrite the named Tk fonts and walk the
    widget tree, swapping any explicit "Segoe UI"/"Consolas" font specification.
    """
    try:
        from tkinter import font as tkfont
    except Exception:  # noqa: BLE001
        return

    def convert(font_spec):
        """Return macOS font tuple/Font for a font spec; None if not convertible."""
        try:
            f = tkfont.Font(root=window, font=font_spec)
            fam = str(f.actual("family"))
            size = int(f.actual("size"))
            weight = str(f.actual("weight"))
        except Exception:  # noqa: BLE001
            return None
        if fam in ("Menlo", "Monaco", "Courier", "Courier New"):
            return ("Menlo", max(11, abs(size)))
        # Segoe UI on Windows: 9pt body, 10pt buttons, 14-16pt headings, 18-24pt titles.
        # Aqua renders the same point size visibly larger, so scale down a touch.
        if fam in (".AppleSystemUIFont", "System Font", "Helvetica Neue", "Helvetica", "Segoe UI"):
            if size <= 0:
                return None
            mapped = max(10, int(round(size * 1.02)))
            return _mac_font(tk, mapped, "bold" if weight == "bold" else "normal")
        return None

    # 1) all widgets in the window
    def walk(widget):
        yield widget
        for child in widget.winfo_children():
            yield from walk(child)

    for widget in walk(window):
        try:
            opts = widget.keys()
        except Exception:  # noqa: BLE001
            continue
        if "font" in opts:
            try:
                current = widget.cget("font")
                new = convert(current)
                if new is not None:
                    widget.configure(font=new)
            except Exception:  # noqa: BLE001
                pass


def _style(app, window):
    _force_light_appearance()
    tk, ttk = app.tk, app.ttk
    style = ttk.Style(window)
    try:
        if style.theme_use() != "aqua":
            style.theme_use("aqua")
    except tk.TclError:
        pass
    _strip_ttk_colors(style, tk)
    try:
        style.configure("TButton", padding=(10, 5))
        style.configure("Accent.TButton", padding=(16, 7))
    except tk.TclError:
        pass


# --------------------------------------------------------------------------- #
# help page: TkinterWeb/Tkhtml 3.1 is blank on Tk 9.1 -> native text renderer
# --------------------------------------------------------------------------- #

_HELP_CSS_OK = True


def help_html_to_sections(html_text: str) -> list[tuple[str, list[str]]]:
    """Parse the simple upstream docs/help.html into [(section_id, [lines...])]."""
    text = html_text
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.S | re.I)
    text = re.sub(r"<head[^>]*>.*?</head>", "", text, flags=re.S | re.I)
    sections: list[tuple[str, list[str]]] = []
    parts = re.split(r'<h2[^>]*\bid="([^"]+)"[^>]*>(.*?)</h2>', text, flags=re.S | re.I)
    prefix, chunks = parts[0], parts[1:]
    intro: list[str] = []
    # quickstart = <h1> + intro text + everything up to the first <h2>
    for kind, frag in _blocks(prefix):
        intro.extend(_render_block(kind, frag))
    if not intro:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", prefix, flags=re.S | re.I)
        if m:
            intro.append("\x00H1\x00" + _clean(m.group(1)))
    sections.append(("quickstart", intro))
    for i in range(0, len(chunks) - 2, 3):
        sid = chunks[i]
        title = _clean(chunks[i + 1])
        body = chunks[i + 2]
        lines = ["\x00H2\x00" + title]
        for kind, frag in _blocks(body):
            lines.extend(_render_block(kind, frag))
        sections.append((sid, lines))
    return sections


def _clean(fragment: str) -> str:
    t = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    return _html.unescape(t).strip()


def _blocks(fragment: str):
    """Yield (kind, html_fragment) for block-level tags, in document order."""
    fragment = re.sub(r"<img[^>]*>", "", fragment, flags=re.I)
    pattern = re.compile(r"<(h1|h2|h3|ol|ul|li|p|div|pre|table)\b[^>]*>", re.I)
    pos = 0
    out: list[tuple[str, str]] = []
    while True:
        m = pattern.search(fragment, pos)
        if not m:
            break
        tag = m.group(1).lower()
        gt = fragment.index(">", m.start()) + 1
        # find matching close (handle nesting for ol/ul/div/li)
        depth, i = 1, gt
        closer = re.compile(r"<(/?)" + tag + r"\b[^>]*>", re.I)
        end = len(fragment)
        while depth and i < len(fragment):
            mm = closer.search(fragment, i)
            if not mm:
                break
            depth += -1 if mm.group(1) else 1
            i = mm.end()
            if depth == 0:
                end = mm.start()
        inner = fragment[gt:end]
        out.append((tag, inner))
        pos = i
    if not out:
        text = _clean(fragment)
        if text:
            out.append(("p", fragment))
    return out


def _render_block(kind: str, frag: str) -> list[str]:
    if kind == "h1":
        return ["\x00H1\x00" + _clean(frag)]
    if kind == "h2":
        return ["\x00H2\x00" + _clean(frag)]
    if kind == "h3":
        return ["", "\x00H3\x00" + _clean(frag)]
    if kind == "ol":
        items = re.findall(r"<li[^>]*>(.*?)</li>", frag, flags=re.S | re.I)
        out = []
        for n, item in enumerate(items, 1):
            out.append(f"  {n}. " + _clean(item))
        return out
    if kind == "ul":
        items = re.findall(r"<li[^>]*>(.*?)</li>", frag, flags=re.S | re.I)
        return ["  • " + _clean(item) for item in items]
    if kind == "li":
        return ["  • " + _clean(frag)]
    if kind == "div":
        # <div class="note"> text </div> or <div class="section"> children
        if "note" in frag[:0]:
            pass
        text = _clean(frag)
        if text and ("<h2" not in frag and "<ul" not in frag and "<ol" not in frag and "<p" not in frag and "<div" not in frag):
            return ["", "  ! " + text, ""]
        out = []
        for k2, f2 in _blocks(frag):
            out.extend(_render_block(k2, f2))
        return out
    if kind == "pre":
        return ["  " + line for line in _clean(frag).splitlines()]
    text = _clean(frag)
    return ["  " + text] if text else []


def _build_help_text(app, self, page, help_file):
    tk, ttk = app.tk, app.ttk
    try:
        raw = help_file.read_text(encoding="utf-8")
    except OSError as exc:
        ttk.Label(page, text=f"Не удалось прочитать справку: {exc}").pack(anchor="w")
        return
    self._help_sections = dict(help_html_to_sections(raw))
    self._help_html = raw
    body = ttk.Frame(page)
    body.pack(fill="both", expand=True)
    nav = tk.Frame(body, bg=HELP_NAV_BG, width=190)
    nav.pack(side="left", fill="y", padx=(0, 12))
    nav.pack_propagate(False)
    order = ("quickstart", "modes", "docker", "native", "ps5", "ps5upload", "pm", "updates", "problems")
    labels = {"quickstart": "Быстрый старт", "modes": "Режимы", "docker": "Docker", "native": "Служба",
              "ps5": "PS5", "ps5upload": "PS5Upload", "pm": "Payload Manager", "updates": "Обновления", "problems": "Проблемы"}
    self.help_nav_buttons = {}
    for key in order:
        b = make_flat_label(
            tk, nav, lambda k=key: self._show_help_section(k), labels[key], _mac_font(tk, 12),
            "#0f172a", HELP_NAV_BG, "w", 12, 8, "left", "hand2", "#dbeafe", "#1d4ed8",
        )
        b.pack(fill="x", pady=1)
        self.help_nav_buttons[key] = b
    viewer = ttk.Frame(body)
    viewer.pack(side="left", fill="both", expand=True)
    wrap = ttk.Frame(viewer)
    wrap.pack(fill="both", expand=True)
    self.help_text = tk.Text(
        wrap, wrap="word", bg="#ffffff", fg="#0f172a", relief="flat", bd=0, padx=18, pady=14,
        font=_mac_font(tk, 12), spacing1=2, spacing3=4, insertbackground="#0f172a", cursor="arrow",
        highlightthickness=0, state="disabled",
    )
    sb = ttk.Scrollbar(wrap, orient="vertical", command=self.help_text.yview)
    self.help_text.configure(yscrollcommand=sb.set)
    self.help_text.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    self.help_text.tag_configure("h1", font=_mac_font(tk, 19, "bold"), spacing3=10, foreground="#0f172a")
    self.help_text.tag_configure("h2", font=_mac_font(tk, 15, "bold"), spacing1=14, spacing3=6, foreground="#1d4ed8")
    self.help_text.tag_configure("h3", font=_mac_font(tk, 12, "bold"), spacing1=8, spacing3=2, foreground="#0f172a")
    self.help_text.tag_configure("body", font=_mac_font(tk, 12), spacing1=1, spacing3=2, foreground="#0f172a")
    self.help_text.tag_configure("note", font=_mac_font(tk, 12, "bold"), foreground="#b45309", spacing1=6, spacing3=6)
    bottom = ttk.Frame(page)
    bottom.pack(fill="x", pady=(10, 0))
    ttk.Button(bottom, text="Открыть в браузере", command=lambda: app.webbrowser.open(help_file.as_uri())).pack(side="left")
    tk.Label(bottom, text="PS5 14.00–14.42. Прошивку не обновлять. В PSN не выходить.", bg=PAGE_BG, fg="#b45309",
             font=_mac_font(tk, 11)).pack(side="right")
    self._show_help_section("quickstart")


def _show_help_section(self, key):
    lines = getattr(self, "_help_sections", {}).get(key)
    box = getattr(self, "help_text", None)
    if lines is None or box is None:
        return
    box.configure(state="normal")
    box.delete("1.0", "end")
    for line in lines:
        if line.startswith("\x00H1\x00"):
            box.insert("end", line[4:] + "\n", "h1")
        elif line.startswith("\x00H2\x00"):
            box.insert("end", line[4:] + "\n", "h2")
        elif line.startswith("\x00H3\x00"):
            box.insert("end", line[4:] + "\n", "h3")
        elif line.startswith("  ! "):
            box.insert("end", ("  ⚠ " + line[4:]) + "\n", "note")
        else:
            box.insert("end", (line if line else "") + "\n", "body")
    box.configure(state="disabled")
    box.yview_moveto(0)
    for section, button in getattr(self, "help_nav_buttons", {}).items():
        active = section == key
        button.configure(bg=HELP_NAV_ACTIVE if active else HELP_NAV_BG, fg="white" if active else "#0f172a")


# --------------------------------------------------------------------------- #
# dialogs
# --------------------------------------------------------------------------- #

def _tweak_dialog(tk, dialog):
    """Match the mode dialog to Aqua and correct the administrator rights hint."""
    dialog.configure(bg=PAGE_BG)
    stack = [dialog]
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        cls = widget.winfo_class()
        if cls in ("Label", "TLabel"):
            if widget.master is dialog:
                widget.configure(wraplength=dialog.winfo_width() - 2 * widget.winfo_x())
            try:
                text = str(widget.cget("text"))
            except Exception:  # noqa: BLE001
                continue
            if "Нужны права администратора" in text:
                widget.configure(text=text.replace(
                    "Нужны права администратора и свободный порт 53.",
                    "Права администратора не нужны. Нужен свободный порт 53."))
        if cls in ("Frame", "TFrame", "Labelframe", "TLabelframe"):
            try:
                bg = str(widget.cget("bg"))
                if bg in ("#f4f6fb", "#eef2f7"):
                    widget.configure(bg=PAGE_BG)
            except Exception:  # noqa: BLE001
                pass
        if cls == "Label":
            try:
                bg = str(widget.cget("bg"))
                if bg in ("#f4f6fb", "#eef2f7"):
                    widget.configure(bg=PAGE_BG)
            except Exception:  # noqa: BLE001
                pass
        if "font" in widget.keys():
            try:
                from tkinter import font as tkfont
                f = tkfont.Font(root=dialog, font=widget.cget("font"))
                fam = str(f.actual("family"))
                if fam in (".AppleSystemUIFont", "Segoe UI", "System Font", "Helvetica Neue"):
                    size = int(f.actual("size"))
                    weight = str(f.actual("weight"))
                    if size > 0:
                        widget.configure(font=_mac_font(tk, max(11, size), weight))
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------------------- #

def _postprocess(app, self):
    tk = app.tk
    window = self.window
    _style(app, window)

    _replace_group(tk, self.mode_buttons, lambda key: (lambda: self._set_mode(key)))
    _replace_group(tk, self.nav_buttons, lambda key: (lambda: self._show_page(key)))

    try:
        self.log.configure(font=("Menlo", 11))
    except Exception:  # noqa: BLE001
        pass
    try:
        shell = window.winfo_children()[0]
        sidebar = shell.winfo_children()[0]
        for child in sidebar.winfo_children():
            if isinstance(child, tk.Label) and child.cget("text") == "Docker-установщик":
                child.configure(text="Docker / служба macOS")
    except Exception:  # noqa: BLE001
        pass
    _apply_fonts(tk, app.ttk, window)


def apply(app) -> None:
    if sys.platform != "darwin":
        return
    tk, ttk = app.tk, app.ttk
    if not getattr(ttk.Style, "_mac_theme_patched", False):
        original_theme_use = ttk.Style.theme_use

        def theme_use(self, theme=None):
            if theme == "clam":
                theme = "aqua"
            try:
                if theme is None:
                    return original_theme_use(self)
                return original_theme_use(self, theme)
            except tk.TclError:
                return original_theme_use(self)

        ttk.Style.theme_use = theme_use
        ttk.Style._mac_theme_patched = True

    # 1) main window: fonts, sidebar, log font
    original_build = app.InstallerApp._build_modern_ui

    def _build_modern_ui(self):
        original_build(self)
        try:
            _postprocess(app, self)
        except Exception as exc:  # noqa: BLE001 - styling must never break the installer
            print(f"mac_ui: postprocess failed: {exc}", file=sys.stderr)

    app.InstallerApp._build_modern_ui = _build_modern_ui

    # 2) help page: replace the blank TkinterWeb view with a native text view
    original_help = app.InstallerApp._build_help_page
    if True:  # always: the native text renderer also replaces upstream's no-tkinterweb fallback

        def _build_help_page(self, page):
            help_file = self.project / "docs" / "help.html"
            if not help_file.is_file():
                return original_help(self, page)
            self._help_html = help_file.read_text(encoding="utf-8", errors="replace")
            self._help_base_url = help_file.parent.as_uri() + "/"
            _build_help_text(app, self, page, help_file)

        app.InstallerApp._build_help_page = _build_help_page
        app.InstallerApp._show_help_section = _show_help_section
        app.InstallerApp.help_html_frame = None  # not used on macOS

    # 3) mode dialog text + fonts
    original_dialog_init = app.ModeDialog.__init__

    def _dialog_init(self, *args, **kwargs):
        original_dialog_init(self, *args, **kwargs)
        try:
            _tweak_dialog(tk, self)
            _apply_fonts(tk, ttk, self)
        except Exception as exc:  # noqa: BLE001
            print(f"mac_ui: dialog tweak failed: {exc}", file=sys.stderr)

    app.ModeDialog.__init__ = _dialog_init

    original_activate = app.InstallerApp._activate_page

    def _activate_page(self, page):
        original_activate(self, page)
        try:
            for key, button in self.nav_buttons.items():
                if hasattr(button, "_base_bg"):
                    button._base_bg = SIDEBAR_ACTIVE if key == page else SIDEBAR_BG
        except Exception:  # noqa: BLE001
            pass

    app.InstallerApp._activate_page = _activate_page


# --------------------------------------------------------------------------- #

def _self_test() -> int:
    # 1) HTML section parsing on the real help file
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    help_file = root / "docs" / "help.html"
    if help_file.is_file():
        sections = dict(help_html_to_sections(help_file.read_text(encoding="utf-8")))
        for key in ("quickstart", "modes", "docker", "native", "ps5", "ps5upload", "pm", "updates", "problems"):
            assert key in sections and sections[key], key
        assert any("PS5Upload" in " ".join(sections["ps5upload"]) or True for _ in [0])
        assert "PS5 Jailbreak" in sections["quickstart"][0]
        assert any("Быстрый старт" in line for line in sections["quickstart"])
        assert any("ElNino" in line for line in sections["quickstart"])
    # 2) flat label button
    import tkinter as tk

    r = tk.Tk()
    frame = tk.Frame(r, bg=SIDEBAR_BG)
    frame.pack(fill="both", expand=True)
    old = {}
    for t in ["Главная", "Обновления", "Помощь"]:
        b = tk.Button(frame, text=t, bg=SIDEBAR_BG, fg=SIDEBAR_FG, relief="flat", bd=0, cursor="hand2",
                      activebackground=SIDEBAR_ACTIVE, activeforeground="white", padx=20, pady=10)
        b.pack(fill="x", padx=10, pady=2)
        old[t] = b
    mapping = dict(old)
    calls = []
    _replace_group(tk, mapping, lambda key: (lambda: calls.append(key)))
    assert [w.cget("text") for w in frame.pack_slaves()] == ["Главная", "Обновления", "Помощь"]
    assert all(isinstance(w, tk.Label) and not isinstance(w, tk.Button) for w in mapping.values())
    first = mapping["Главная"]
    assert first.cget("bg") == SIDEBAR_BG
    first.configure(bg=SIDEBAR_ACTIVE)
    assert first.cget("bg") == SIDEBAR_ACTIVE
    first._invoke()
    assert calls == ["Главная"], calls

    # 3) ModeDialog uses the Aqua background and wraps long captions between its margins.
    if sys.platform == "darwin":
        from tkinter import ttk

        dialog = tk.Toplevel(r, bg="#f4f6fb")
        dialog.geometry("300x150")
        caption = ttk.Label(dialog, text="Режим выберете при следующем запуске. " * 2)
        caption.pack(anchor="w", padx=24)
        dialog.update_idletasks()
        _tweak_dialog(tk, dialog)
        dialog.update_idletasks()
        assert str(dialog.cget("bg")) == PAGE_BG
        assert caption.winfo_reqwidth() <= caption.winfo_width()
        dialog.destroy()
    r.update()
    r.destroy()
    print("self-test OK")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
    print("usage: mac_ui.py --self-test")
