"""싹싹곡분석의 겉모습: 색, 글꼴, 그림, 공통 부품.

색을 바꿀 때는 아래 LIGHT 와 DARK 의 값만 고친다. 바탕은 흰색과 옅은 중간색이고,
분홍(point)은 지금 누를 단추, 고른 것, 켜진 것, 진행 표시, 초점선에만 쓴다.
이 파일은 분석, 저장, 업데이트를 전혀 모른다.
"""
from __future__ import annotations

import ctypes
import io
import os
import sys
import tkinter as tk
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk

from PIL import IcoImagePlugin, Image, ImageDraw, PngImagePlugin  # noqa: F401  ICO·PNG 을 다루는 부분을 미리 불러 둔다

APP_NAME = "싹싹곡분석"
APP_USER_MODEL_ID = "SsakKimchi.ChordAnalyzer"  # 작업 표시줄이 창과 실행 파일을 한 앱으로 묶는 이름
FALLBACK_SANS = "Apple SD Gothic Neo" if sys.platform == "darwin" else "Malgun Gothic"


def resource_path(*parts: str) -> str:
    """소스 실행과 실행 파일(_MEIPASS) 모두에서 묶음 파일의 경로를 찾는다."""
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), *parts)


# --- 색 ---

@dataclass(frozen=True)
class Theme:
    bg: str            # 본문
    band: str          # 제목 자리, 코드 칸, 배너 자리
    pill: str          # 보조 단추
    pill_hover: str
    line: str
    border: str        # 테두리만 있는 단추, 고르는 칸
    ink: str
    muted: str
    faint: str         # 쓸 수 없는 단추의 글자
    point: str         # 지금 누를 단추, 진행 막대
    point_hover: str
    point_ink: str
    point_soft: str    # 조성 표시와 안내 줄의 옅은 바탕
    point_strong: str  # 켜진 스위치, 초점선 (바탕과 대비 3 이상)
    knob: str
    switch_off: str
    danger: str
    dark: bool


LIGHT = Theme(
    bg="#ffffff", band="#f5f3ee", pill="#f0eee8", pill_hover="#e5e2da", line="#eceae4", border="#908d86",
    ink="#1d1c1e", muted="#64615b", faint="#726e67",
    point="#ff94c6", point_hover="#f77fb6", point_ink="#2b0d1c", point_soft="#ffe3ef", point_strong="#d23c83",
    knob="#ffffff", switch_off="#8d8a83", danger="#ad2524", dark=False,
)
DARK = Theme(
    bg="#1b1b1d", band="#242426", pill="#303033", pill_hover="#3d3d41", line="#2f2f32", border="#7c7b80",
    ink="#f4f3f1", muted="#b4b2ae", faint="#9b999e",
    point="#f08bbb", point_hover="#f7a3ca", point_ink="#2b0d1c", point_soft="#4a2a3a", point_strong="#f08bbb",
    knob="#1b1b1d", switch_off="#7c7b80", danger="#ffb0a8", dark=True,
)


def contrast(a: str, b: str) -> float:
    """두 색의 밝기 대비 (WCAG). 글자는 4.5, 그림과 표시는 3 이상이어야 한다."""
    def light(value: str) -> float:
        parts = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b_ = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def system_theme() -> Theme:
    """Windows 의 앱 색 설정을 따른다. 앱을 켤 때 한 번 읽는다."""
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0:
                    return DARK
        except OSError:
            pass
    return LIGHT


# --- Windows 창과 글꼴 ---

def prepare_process() -> None:
    """첫 창을 만들기 전에 부른다: 배율과 작업 표시줄 이름."""
    if sys.platform != "win32":
        return
    for call in (lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),  # 고해상도 화면에서 흐릿함 방지
                 lambda: ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                     ctypes.c_wchar_p(APP_USER_MODEL_ID))):
        try:
            call()
        except (AttributeError, OSError):
            pass


def to_photo(root, image: Image.Image) -> tk.PhotoImage:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return tk.PhotoImage(master=root, data=buf.getvalue())


def set_window_icon(root) -> None:
    """이 창과 앞으로 여는 모든 안내창의 그림. 크기마다 그린 것을 다 준다 (iconbitmap 은 하나를 늘려 써서 흐리다)."""
    root._brand_icon = []
    with Image.open(resource_path("assets", "brand", "app.ico")) as ico:
        for size in sorted(ico.info["sizes"]):
            ico.size = size
            root._brand_icon.append(to_photo(root, ico))
    root.iconphoto(True, *root._brand_icon)


def tint_title_bar(win, theme: Theme, color: str) -> None:
    """Windows 제목줄을 화면과 같은 색으로 맞춘다. 지원하지 않는 Windows 에서는 기본 색이 남는다."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.GetAncestor.restype = ctypes.c_void_p
        dwmapi.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    except (AttributeError, OSError):
        return

    def colorref(value: str) -> int:
        return int(value[5:7] + value[3:5] + value[1:3], 16)

    def apply() -> None:
        try:
            hwnd = user32.GetAncestor(win.winfo_id(), 2)  # Tk 바깥 틀(제목줄이 있는 창)
        except (tk.TclError, AttributeError, OSError):
            return
        if not hwnd:
            return
        current_theme, current_color = getattr(win, "_ssak_title_bar", (theme, color))
        dark = ctypes.c_int(int(current_theme.dark))
        # Windows 10 2004 이후는 20, 그 앞 1909 까지는 19 다. 둘 다 안 되면 조용히 넘어간다.
        if dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark)) != 0:
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark), ctypes.sizeof(dark))
        for attribute, value in ((34, colorref(current_theme.bg)), (35, colorref(current_color)),
                                 (36, colorref(current_theme.ink))):
            data = ctypes.c_uint(value)
            dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))

    win._ssak_title_bar = (theme, color)
    apply()
    # Tk 는 창을 처음 보일 때 제목줄이 있는 바깥 틀을 만든다. 보인 뒤에 한 번 더 맞춘다.
    if not getattr(win, "_ssak_title_bar_bound", False):
        try:
            win._ssak_title_bar_bound = True
            win.bind("<Map>", lambda event: apply() if event.widget is win else None, add="+")
        except (tk.TclError, AttributeError):
            pass


_fonts_added = False


def _add_fonts() -> None:
    """글꼴을 설치하지 않고 이 프로그램 안에서만 쓴다. 끝나면 Windows 가 알아서 치운다."""
    global _fonts_added
    if sys.platform == "win32" and not _fonts_added:
        _fonts_added = True
        ctypes.windll.gdi32.AddFontResourceExW(resource_path("fonts", "PretendardVariable.ttf"), 0x10, 0)


def elide(text: str, font, width: int, middle: bool = False) -> str:
    """width 픽셀에 들어가게 줄인다. middle 이면 앞뒤를 남기고 가운데를 줄인다."""
    if font.measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    def cut(n: int) -> str:
        head = n // 3 if middle else n
        return text[:head] + "…" + (text[-(n - head):] if middle and n > head else "")
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(cut(mid)) <= width:
            lo = mid
        else:
            hi = mid - 1
    return cut(lo)


# --- 부품 모양 ---

RING = 3  # 초점선이 들어갈 바깥 여백


class Kit:
    """한 Tk 안에서 함께 쓰는 글꼴, 그림, ttk 모양."""

    def __init__(self, root, theme: Theme, scale: float):
        self.root, self.theme, self.scale = root, theme, scale
        self._images = {}
        _add_fonts()
        has_font = "Pretendard Variable SemiBold" in tkfont.families(root)

        def make(size: int, weight: str):
            if has_font:
                return tkfont.Font(root, family=f"Pretendard Variable {weight}", size=-self.px(size))
            return tkfont.Font(root, family=FALLBACK_SANS, size=-self.px(size),
                               weight="normal" if weight == "Medium" else "bold")
        self.body = make(14, "Medium")
        self.small = make(13, "Medium")
        self.small_bold = make(13, "SemiBold")
        self.strong = make(14, "SemiBold")
        self.h2 = make(19, "ExtraBold")
        self.h1 = make(26, "ExtraBold")
        self.title = make(32, "ExtraBold")
        self.chord = make(30, "ExtraBold")
        self.badge = make(11, "SemiBold")
        self._make_styles()

    def px(self, n: float) -> int:
        return round(n * self.scale)

    # 그림

    def _photo(self, image: Image.Image) -> tk.PhotoImage:
        return to_photo(self.root, image)

    def box(self, w: int, h: int, radius: int, fill=None, outline=None, ring=None, margin: int = 0) -> tk.PhotoImage:
        """모서리가 둥근 상자. margin 은 초점선(ring)을 그릴 바깥 여백이다."""
        key = ("box", w, h, radius, fill, outline, ring, margin)
        if key not in self._images:
            k = 4
            image = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            if ring:
                draw.rounded_rectangle((0, 0, w * k - 1, h * k - 1), (radius + margin) * k, outline=ring,
                                       width=self.px(2) * k)
            m = margin * k
            draw.rounded_rectangle((m, m, w * k - 1 - m, h * k - 1 - m), radius * k, fill=fill, outline=outline,
                                   width=max(1, self.px(1)) * k if outline else 0)
            if len(self._images) > 400:  # 창 크기를 계속 바꿔도 그림이 쌓이지 않게 한다
                self._images = {k_: v for k_, v in self._images.items() if k_[0] != "box" or k_[-1]}
            self._images[key] = self._photo(image.resize((w, h), Image.LANCZOS))
        return self._images[key]

    def icon(self, name: str, color: str, size: int = 18, gap: int = 0) -> tk.PhotoImage:
        """한 가지 색 그림. gap 은 오른쪽 글자와의 간격이다."""
        key = ("icon", name, color, size, gap)
        if key not in self._images:
            s = self.px(size)
            with Image.open(resource_path("assets", "ui", f"{name}.png")) as source:
                mask = source.convert("L").resize((s, s), Image.LANCZOS)
            image = Image.new("RGBA", (s + self.px(gap), s), color + "00")
            image.paste(Image.new("RGBA", (s, s), color), (0, 0), mask)
            self._images[key] = self._photo(image)
        return self._images[key]

    def button_icon(self, name: str, ink: str) -> tuple:
        """단추에 넣을 그림. 쓸 수 없을 때는 옅은 색으로 바뀐다."""
        return self.icon(name, ink, gap=7), "disabled", self.icon(name, self.theme.faint, gap=7)

    def disc(self, diameter: int) -> tk.PhotoImage:
        key = ("disc", diameter)
        if key not in self._images:
            with Image.open(resource_path("assets", "ui", "disc.png")) as source:
                self._images[key] = self._photo(source.resize((diameter, diameter), Image.LANCZOS))
        return self._images[key]

    # ttk 모양

    def _make_styles(self):
        t, px, style = self.theme, self.px, ttk.Style(self.root)
        if "ssak" not in style.theme_names():
            style.theme_create("ssak", parent="default")
        style.theme_use("ssak")
        ring, r = px(RING), px(19)

        def pill_element(name, fill, hover, disabled, outline=None, radius=r):
            size = 2 * (radius + ring)  # 그림을 늘릴 때 쓸 가운데 자리를 조금 남긴다

            def img(color, focus=False, edge=outline):
                return self.box(size + px(24), size + 2, radius, color, edge, t.point_strong if focus else None, ring)
            off_edge = t.line if outline else None
            style.element_create(name, "image", img(fill),
                                 ("disabled", img(disabled, edge=off_edge)),
                                 ("focus", "active", img(hover, True)), ("focus", img(fill, True)),
                                 ("pressed", img(hover)), ("active", img(hover)),
                                 border=radius + ring, padding=0, sticky="nswe")

        style.configure(".", background=t.bg, foreground=t.ink, font=self.body, borderwidth=0, focuscolor=t.bg)
        style.configure("Band.TFrame", background=t.band)
        style.configure("TLabel", background=t.bg, foreground=t.ink)
        for name, options in {
            "Muted": dict(foreground=t.muted, font=self.small),
            "Danger": dict(foreground=t.danger, font=self.small_bold),
            "H1": dict(font=self.h1), "H2": dict(font=self.h2), "Strong": dict(font=self.strong),
            "Title.Band": dict(background=t.band, font=self.title),
            "H1.Band": dict(background=t.band, font=self.h1),
            "Meta.Band": dict(background=t.band, font=self.strong),
            "Path.Band": dict(background=t.band, foreground=t.muted, font=self.small),
            "Art.Band": dict(background=t.band),
            "Badge.Band": dict(background=t.band, foreground=t.muted, font=self.badge),
        }.items():
            style.configure(f"{name}.TLabel", **options)

        chip = px(13)
        style.element_create("Chip.box", "image", self.box(2 * chip + px(16), 2 * chip + 2, chip, t.point_soft),
                             border=chip, padding=0, sticky="nswe")
        for name, back, padding in (("Chip", t.band, (px(12), px(3))), ("Notice", t.bg, (px(14), px(7)))):
            style.layout(f"{name}.TLabel", [("Chip.box", {"sticky": "nswe", "children": [
                ("Label.padding", {"sticky": "nswe", "children": [("Label.label", {"sticky": "w"})]})]})])
            style.configure(f"{name}.TLabel", background=back, font=self.small_bold, padding=padding)

        kinds = {  # 이름: (바탕, 올렸을 때, 쓸 수 없을 때, 테두리, 글자)
            "Primary": (t.point, t.point_hover, t.pill, None, t.point_ink),
            "Line": (None, t.pill_hover, None, t.border, t.ink),
            "Soft": (t.pill, t.pill_hover, t.pill, None, t.ink),
            "Bare": (None, t.pill_hover, None, None, t.ink),
        }
        for kind, (fill, hover, disabled, outline, ink) in kinds.items():
            pill_element(f"{kind}.box", fill, hover, disabled, outline)
            style.layout(f"{kind}.TButton", [(f"{kind}.box", {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": ""})]})]})])
            style.configure(f"{kind}.TButton", font=self.strong, foreground=ink, background=t.bg,
                            padding=(px(18), px(4)), anchor="center")
            style.map(f"{kind}.TButton", foreground=[("disabled", t.faint)])
            style.configure(f"Band.{kind}.TButton", background=t.band)
        for name in ("Bare", "Band.Bare"):
            style.configure(f"{name}.TButton", padding=(px(12), px(4)))

        self._make_switch(style, ring)

        # 고르는 칸
        radius = px(15)
        size = 2 * (radius + ring)
        def field(edge, focus=False, fill=t.bg):
            return self.box(size + px(24), size + px(6), radius, fill, edge, t.point_strong if focus else None, ring)
        style.element_create("Combo.field", "image", field(t.border), ("disabled", field(t.line, fill=t.band)),
                             ("focus", field(t.border, True)), ("active", field(t.ink)),
                             border=radius + ring, padding=0, sticky="nswe")
        style.element_create("Combo.arrow", "image", self.icon("down", t.ink, gap=12),
                             ("disabled", self.icon("down", t.faint, gap=12)), sticky="")
        style.layout("TCombobox", [("Combo.field", {"sticky": "nswe", "children": [
            ("Combo.arrow", {"side": "right", "sticky": ""}),
            ("Combobox.padding", {"sticky": "nswe", "children": [("Combobox.textarea", {"sticky": "nswe"})]})]})])
        style.configure("TCombobox", padding=(px(16), 0, px(4), 0), background=t.band, foreground=t.ink,
                        selectbackground=t.bg, selectforeground=t.ink, insertwidth=0)
        style.map("TCombobox", foreground=[("disabled", t.faint)], selectforeground=[("disabled", t.faint)],
                  selectbackground=[("disabled", t.band)])
        for option, value in (("background", t.bg), ("foreground", t.ink), ("selectBackground", t.point),
                              ("selectForeground", t.point_ink), ("font", self.body), ("borderWidth", 0)):
            self.root.option_add(f"*TCombobox*Listbox.{option}", value)
        style.configure("ComboboxPopdownFrame", relief="solid", borderwidth=1, background=t.bg)

        # 진행 막대
        bar = px(4)
        for name, color in (("trough", t.pill), ("pbar", t.point)):
            style.element_create(f"Slim.{name}", "image", self.box(2 * bar + px(16), 2 * bar, bar, color),
                                 border=(bar, 0), padding=0, sticky="we")
        style.layout("Horizontal.TProgressbar", [("Slim.trough", {"sticky": "we", "children": [
            ("Slim.pbar", {"side": "left", "sticky": "ns"})]})])
        style.configure("Horizontal.TProgressbar", background=t.bg)

        # 스크롤바
        w = px(5)
        def thumb(color):
            return self.box(2 * w, 6 * w, w - px(1), color, margin=px(1))
        style.element_create("Slim.thumb", "image", thumb(t.border), ("disabled", thumb(None)),
                             ("active", thumb(t.ink)), border=(0, 2 * w),
                             padding=0, sticky="ns")
        style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Slim.thumb", {"sticky": "nswe", "expand": True})]})])
        style.configure("Vertical.TScrollbar", troughcolor=t.bg, background=t.bg, width=2 * w)

    def _make_switch(self, style, ring: int):
        t, px, k = self.theme, self.px, 4
        w, h, gap = px(42) + 2 * ring, px(24) + 2 * ring, px(6)  # gap 은 글자와의 간격

        def img(on: bool, focus: bool = False, disabled: bool = False) -> tk.PhotoImage:
            image = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
            draw, m = ImageDraw.Draw(image), ring * k
            if focus:
                draw.rounded_rectangle((0, 0, w * k - 1, h * k - 1), h * k // 2, outline=t.point_strong, width=px(2) * k)
            track = t.line if disabled else t.point_strong if on else t.switch_off
            draw.rounded_rectangle((m, m, w * k - m - 1, h * k - m - 1), h * k // 2 - m, fill=track)
            inset, d = m + px(3) * k, h * k - 2 * (m + px(3) * k)
            x = w * k - inset - d if on else inset
            draw.ellipse((x, inset, x + d, inset + d), fill=t.knob)
            spaced = Image.new("RGBA", (w + gap, h))
            spaced.paste(image.resize((w, h), Image.LANCZOS), (gap, 0))
            photo = self._photo(spaced)
            self._images[("switch", on, focus, disabled)] = photo
            return photo
        style.element_create("Switch.indicator", "image", img(False),
                             ("disabled", "selected", img(True, disabled=True)), ("disabled", img(False, disabled=True)),
                             ("focus", "selected", img(True, True)), ("focus", img(False, True)),
                             ("selected", img(True)), sticky="")
        style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Switch.indicator", {"side": "right", "sticky": ""}),
            ("Checkbutton.label", {"side": "left", "sticky": "w"})]})])
        style.configure("TCheckbutton", background=t.bg, font=self.strong, padding=0)
        style.map("TCheckbutton", foreground=[("disabled", t.faint)])

    def popup(self, win, title: str) -> None:
        """안내창의 바탕과 제목줄."""
        win.title(title)
        win.configure(bg=self.theme.bg)
        root = self.root
        if not getattr(root, "_brand_icon", None):
            set_window_icon(root)
        if win is not root:
            win.iconphoto(False, *root._brand_icon)
        tint_title_bar(win, self.theme, self.theme.bg)


def setup(widget, scale: float, theme: Theme | None = None) -> Kit:
    """widget 이 속한 Tk 의 Kit. ttk 모양은 Tk 하나에 한 번만 만들 수 있어 함께 쓴다."""
    top = widget._root()
    kit = getattr(top, "_ssak_kit", None)
    if kit is None:
        kit = top._ssak_kit = Kit(top, theme or system_theme(), scale)
    return kit


class ScrolledText(tk.Text):
    """얇은 스크롤바가 붙은 글 칸. 배치 명령은 바깥 frame 에 걸린다 (tkinter.scrolledtext 와 같다)."""

    def __init__(self, master, **options):
        kit = setup(master, 1.0)
        t = kit.theme
        self.frame = ttk.Frame(master)
        bar = ttk.Scrollbar(self.frame, orient="vertical")
        bar.pack(side="right", fill="y")
        super().__init__(self.frame, **{**dict(
            bg=t.bg, fg=t.ink, font=kit.body, relief="flat", bd=0, spacing1=kit.px(2), spacing3=kit.px(2),
            selectbackground=t.point, selectforeground=t.point_ink, inactiveselectbackground=t.point_soft,
            insertbackground=t.ink, highlightthickness=kit.px(2), highlightbackground=t.bg,
            highlightcolor=t.point_strong, yscrollcommand=bar.set), **options})
        bar.configure(command=self.yview)
        self.pack(side="left", fill="both", expand=True)
        for manager in (tk.Pack, tk.Grid, tk.Place):
            for name in vars(manager):
                if not name.startswith("_") and name not in ("config", "configure"):
                    setattr(self, name, getattr(self.frame, name))

    def __str__(self):
        return str(self.frame)


class ChordCards(ttk.Frame):
    """코드 구간을 칸으로 늘어놓는다. 보이는 줄만 그려 구간이 수천 개여도 가볍다."""

    def __init__(self, master, kit: Kit):
        super().__init__(master)
        self.kit, self.cells, self.note = kit, [], ""
        self.current = None
        self.on_card_click = None
        t = kit.theme
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self._scroll)
        self.bar.pack(side="right", fill="y")
        self.canvas = tk.Canvas(self, bg=t.bg, bd=0, highlightthickness=kit.px(2), highlightbackground=t.bg,
                                highlightcolor=t.point_strong, yscrollincrement=kit.px(12),
                                yscrollcommand=self.bar.set, takefocus=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._layout())
        self.canvas.bind("<MouseWheel>", lambda e: self._scroll("scroll", -round(e.delta / 120) * 4, "units"))
        self.canvas.bind("<Button-1>", self._on_click)
        for key, args in (("Up", ("scroll", -4, "units")), ("Down", ("scroll", 4, "units")),
                          ("Prior", ("scroll", -1, "pages")), ("Next", ("scroll", 1, "pages")),
                          ("Home", ("moveto", 0)), ("End", ("moveto", 1))):
            self.canvas.bind(f"<{key}>", lambda _e, a=args: self._scroll(*a))

    def show(self, cells, note: str):
        """cells: [(코드 이름, 시간 글자), ...], note: 맨 아래 설명."""
        if cells == self.cells and note == self.note:
            return
        self.cells, self.note, self.current = cells, note, None
        self._layout()
        self._scroll("moveto", 0)

    def set_current(self, index):
        """지금 들리는 코드 칸을 표시하고, 화면 밖이면 보이도록 따라 움직인다."""
        if index is not None and not (0 <= index < len(self.cells)):
            index = None
        if index == self.current:
            return
        self.current = index
        self._draw()
        if index is not None:
            self._scroll_to(index)

    def index_at(self, x, y):
        """캔버스 좌표(x, y)에 있는 코드 칸 번호. 칸 사이 여백이면 None."""
        if not hasattr(self, "card") or not self.cells:
            return None
        px, w, h = self.kit.px, self.card[0], self.card[1]
        step = h + self.gap
        cx, cy = self.canvas.canvasx(x), self.canvas.canvasy(y)
        column = int((cx - px(4)) // (w + self.gap))
        row = int((cy - px(2)) // step)
        if not (0 <= column < self.columns) or row < 0:
            return None
        left, top = px(4) + column * (w + self.gap), px(2) + row * step
        if not (left <= cx <= left + w and top <= cy <= top + h):
            return None
        index = row * self.columns + column
        return index if index < len(self.cells) else None

    def _on_click(self, event):
        self.canvas.focus_set()
        index = self.index_at(event.x, event.y)
        if index is not None and self.on_card_click is not None:
            self.on_card_click(index)
            return "break"
        return None

    def _scroll_to(self, index):
        if not hasattr(self, "card") or not self.columns:
            return
        px, h = self.kit.px, self.card[1]
        top = px(2) + (index // self.columns) * (h + self.gap)
        bottom = top + h
        canvas = self.canvas
        view_top, view_h = canvas.canvasy(0), canvas.winfo_height()
        if view_h <= 1:
            return
        view_bottom = view_top + view_h
        if top < view_top:
            new_top = top - px(12)
        elif bottom > view_bottom:
            new_top = bottom - view_h + px(12)
        else:
            return
        region = str(canvas.cget("scrollregion")).split()
        total = float(region[3]) if len(region) == 4 else 0.0
        if total <= 0:
            return
        new_top = max(0.0, min(new_top, max(0.0, total - view_h)))
        canvas.yview_moveto(new_top / total)
        self._draw()

    def _layout(self):
        """한 줄에 몇 칸이 들어가는지, 전체 높이가 얼마인지 정한다."""
        px, canvas = self.kit.px, self.canvas
        width = canvas.winfo_width() - 2 * px(4)
        if width < px(100):
            return
        self.gap = px(6)
        longest = max((self.kit.chord.measure(c) for c in {s[0] for s in self.cells}), default=0)
        least = max(px(126), longest + px(30))
        self.columns = max(1, (width + self.gap) // (least + self.gap))
        self.card = ((width + self.gap) // self.columns - self.gap, px(82))
        rows = -(-len(self.cells) // self.columns)
        self.note_y = px(2) + rows * (self.card[1] + self.gap) + px(10)
        canvas.delete("all")
        canvas.create_text(px(6), self.note_y, text=self.note, anchor="nw", width=width - px(8), font=self.kit.small,
                           fill=self.kit.theme.muted, tags="note")
        bottom = (canvas.bbox("note") or (0, 0, 0, self.note_y))[3] + px(8)
        canvas.configure(scrollregion=(0, 0, width, max(bottom, canvas.winfo_height() - 2 * px(2))))
        self._draw()

    def _scroll(self, *args):
        if args[0] == "scroll" and self.canvas.yview() == (0.0, 1.0):
            return
        self.canvas.yview(*args)
        self._draw()

    def _draw(self):
        if not hasattr(self, "card"):
            return
        px, t, canvas = self.kit.px, self.kit.theme, self.canvas
        canvas.delete("card")
        w, h = self.card
        step = h + self.gap
        top = canvas.canvasy(0)
        first = max(0, int(top // step))
        last = int((top + canvas.winfo_height()) // step) + 1
        box = self.kit.box(w, h, px(18), t.band)
        current_box = self.kit.box(w, h, px(18), t.point_soft, t.point_strong)
        for i in range(first * self.columns, min(len(self.cells), last * self.columns)):
            chord, when = self.cells[i]
            row, column = divmod(i, self.columns)
            x, y = px(4) + column * (w + self.gap), px(2) + row * step
            silent = chord == "N.C."
            tags = ("card", "current") if i == self.current else ("card",)
            canvas.create_image(x, y, image=current_box if i == self.current else box, anchor="nw", tags=tags)
            canvas.create_text(x + px(15), y + px(12), text=when, anchor="nw",
                               font=self.kit.small, fill=t.muted, tags=tags)
            canvas.create_text(x + px(14), y + px(32), text=chord, anchor="nw", font=self.kit.chord,
                               fill=t.faint if silent else t.ink, tags=tags)


class VolumeScale(tk.Canvas):
    """작은 소리 크기 조절(0~100). 색은 테마에서만 가져온다."""

    def __init__(self, master, kit: Kit, value: int = 70, command=None):
        self.kit, self._command = kit, command
        self._value = max(0, min(100, int(round(float(value)))))
        super().__init__(master, width=kit.px(96), height=kit.px(24), bg=kit.theme.bg,
                         highlightthickness=kit.px(2), highlightbackground=kit.theme.bg,
                         highlightcolor=kit.theme.point_strong, takefocus=1, bd=0)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<Left>", lambda _e: self._step(-5))
        self.bind("<Right>", lambda _e: self._step(5))
        self.bind("<Home>", lambda _e: self.set(0))
        self.bind("<End>", lambda _e: self.set(100))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def get(self) -> int:
        return self._value

    def set(self, value, notify: bool = True) -> int:
        new = max(0, min(100, int(round(float(value)))))
        changed = new != self._value
        self._value = new
        self._draw()
        if changed and notify and self._command is not None:
            self._command(new)
        return new

    def _from_x(self, x: int) -> int:
        pad = self.kit.px(10)
        width = max(1, (self.winfo_width() if self.winfo_width() > 1 else int(self.cget("width"))) - 2 * pad)
        return max(0, min(100, int(round((x - pad) / width * 100))))

    def _on_click(self, event):
        self.focus_set()
        self.set(self._from_x(event.x))
        return "break"

    def _on_drag(self, event):
        self.set(self._from_x(event.x))
        return "break"

    def _step(self, delta: int):
        self.set(self._value + delta)
        return "break"

    def _draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else int(self.cget("width"))
        h = self.winfo_height() if self.winfo_height() > 1 else int(self.cget("height"))
        px, t = self.kit.px, self.kit.theme
        pad, y = px(10), h // 2
        x = pad + round((w - 2 * pad) * self._value / 100)
        self.create_line(pad, y, w - pad, y, width=px(4), fill=t.pill, capstyle="round")
        if self._value > 0:
            self.create_line(pad, y, x, y, width=px(4), fill=t.point, capstyle="round")
        r = px(6)
        self.create_oval(x - r, y - r, x + r, y + r, fill=t.knob, outline=t.point_strong, width=px(2))


class Tooltip:
    """마우스를 올리면 전체 글을 보여 주는 작은 창. 키보드 초점은 가져가지 않는다."""

    def __init__(self, widget, text_getter, kit: Kit):
        self.widget, self._text_getter, self.kit, self._tip = widget, text_getter, kit, None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _show(self, _event=None):
        text = self._text_getter()
        if not text or self._tip is not None:
            return
        t = self.kit.theme
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tk.Label(tip, text=text, bg=t.bg, fg=t.ink, font=self.kit.small, justify="left",
                 padx=self.kit.px(10), pady=self.kit.px(6), highlightthickness=self.kit.px(1),
                 highlightbackground=t.border).pack()
        tip.update_idletasks()
        x = min(self.widget.winfo_rootx(), tip.winfo_screenwidth() - tip.winfo_reqwidth() - self.kit.px(8))
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + self.kit.px(4)
        tip.geometry(f"+{max(0, x)}+{max(0, y)}")
        self._tip = tip

    def _hide(self, _event=None):
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


def show_notice(root, heading: str, text: str) -> None:
    """앱 화면 없이 안내 하나만 보여 주고, 닫을 때까지 기다린다. root 를 안내창으로 쓴다."""
    kit = setup(root, max(1.0, root.winfo_fpixels("1i") / 96))
    set_window_icon(root)
    kit.popup(root, APP_NAME)
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=kit.px(24))
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text=heading, style="H2.TLabel").pack(anchor="w")
    ttk.Label(frame, text=text, wraplength=kit.px(420), justify="left").pack(anchor="w", pady=(kit.px(10), kit.px(20)))
    button = ttk.Button(frame, text="확인", style="Primary.TButton", command=root.quit)
    button.pack(side="right")
    button.focus_set()
    for key in ("<Return>", "<Escape>"):
        root.bind(key, lambda _e: root.quit())
    root.protocol("WM_DELETE_WINDOW", root.quit)
    root.update_idletasks()
    root.geometry(f"+{(root.winfo_screenwidth() - root.winfo_reqwidth()) // 2}"
                  f"+{(root.winfo_screenheight() - root.winfo_reqheight()) // 3}")
    root.deiconify()
    root.mainloop()
