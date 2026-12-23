#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bili_dl_gui.py - bili-dl 桌面可视化下载器（Tkinter，零第三方运行时依赖）

功能：粘贴 B 站链接 → 解析视频/清晰度 → 选择保存文件夹 → 选择画质 → 下载并显示进度。
默认读取程序同目录 cookie.txt；没有 Cookie 时按游客公开清晰度工作。
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import shutil
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox
from types import SimpleNamespace

import bili_dl as b

APP_NAME = "bili-dl"
APP_TITLE = "bili-dl · B 站视频下载"


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(rel):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


# ---------------------------------------------------------------------------
# 全局尺寸 / 配色 / 字体
# ---------------------------------------------------------------------------

_SCALE = 1.0


def S(v):
    return int(round(v * _SCALE))


COL_BG = "#F4F5F8"
COL_CARD = "#FFFFFF"
COL_TEXT = "#111827"
COL_TEXT2 = "#667085"
COL_TEXT3 = "#98A2B3"
COL_BORDER = "#E4E7EC"
COL_DIVIDER = "#EEF0F3"
COL_SOFT = "#F8F9FB"
COL_ACCENT = "#FB7299"
COL_ACCENT_HOVER = "#F25D8E"
COL_ACCENT_PRESS = "#E44A7E"
COL_ACCENT_SOFT = "#FFF5F8"
COL_SUCCESS = "#12B76A"
COL_SUCCESS_SOFT = "#ECFDF3"
COL_SUCCESS_TEXT = "#067647"
COL_ERROR = "#F04438"
COL_ERROR_SOFT = "#FEF3F2"
COL_ERROR_TEXT = "#B42318"
COL_WARN_SOFT = "#FFFAEB"
COL_WARN_TEXT = "#B54708"
COL_WARN_DOT = "#F79009"

FONT_FAMILY = "Microsoft YaHei UI"


def fnt(size, weight="normal"):
    return (FONT_FAMILY, -S(size), weight)


QUALITY_LABELS = {
    127: "8K",
    126: "杜比视界",
    125: "HDR",
    120: "4K",
    116: "1080P 60帧",
    112: "1080P+",
    80: "1080P",
    74: "720P 60帧",
    64: "720P",
    32: "480P",
    16: "360P",
    6: "240P",
}


def quality_chip_label(qid):
    return QUALITY_LABELS.get(qid, b.quality_name(qid))


def draw_round_rect(canvas, x1, y1, x2, y2, r, **kwargs):
    r = max(0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=36, **kwargs)


def short_account_label(label):
    if not label:
        return "游客模式 · 未登录", "neutral"
    if label.startswith("已登录"):
        rest = label[len("已登录"):].strip()
        return ("已登录 · " + rest if rest else "已登录", "ok")
    if "无效" in label or "未登录" in label:
        return "Cookie 已失效 · 游客", "warn"
    if "游客" in label or "未提供" in label:
        return "游客模式 · 未登录", "neutral"
    return label, "neutral"


def extract_cookie_from_clipboard(text):
    """从剪贴板文本提取 Cookie：支持 DevTools 复制为 cURL、Cookie: 头、整行 Cookie 或裸 SESSDATA。"""
    s = (text or "").strip()
    if not s:
        return ""
    m = re.search(r"-b\s+\$'((?:\\.|[^'])*)'", s, re.S)
    if m:
        val = m.group(1).replace("\\'", "'").replace("\\\\", "\\")
        return val.strip()
    m = re.search(r"-H\s+'cookie:\s*([^']+)'", s, re.I | re.S)
    if not m:
        m = re.search(r'-H\s+"cookie:\s*([^"]+)"', s, re.I | re.S)
    if not m:
        m = re.search(r"(?im)^\s*cookie:\s*(.+?)\s*$", s)
    if m:
        return m.group(1).strip()
    return s


def normalize_cookie_input(text):
    raw = extract_cookie_from_clipboard(text)
    return b.normalize_cookie_text(raw)


# ---------------------------------------------------------------------------
# 自定义极简控件
# ---------------------------------------------------------------------------

class RoundedButton(tk.Canvas):
    STYLES = {
        "primary": {
            "fill": COL_ACCENT, "hover": COL_ACCENT_HOVER, "active": COL_ACCENT_PRESS,
            "text": "#FFFFFF", "outline": "", "disabled_fill": "#F7C6D5", "disabled_text": "#FFFFFF",
        },
        "ghost": {
            "fill": "#FFFFFF", "hover": "#F7F8FA", "active": "#EEF0F3",
            "text": COL_TEXT, "outline": COL_BORDER, "disabled_fill": "#F7F8FA", "disabled_text": "#B8BDC7",
        },
        "secondary": {
            "fill": "#F3F4F6", "hover": "#EAECEF", "active": "#E1E4E8",
            "text": "#374151", "outline": "", "disabled_fill": "#F5F6F8", "disabled_text": "#B8BDC7",
        },
        "danger": {
            "fill": "#FFFFFF", "hover": COL_ERROR_SOFT, "active": "#FEE4E2",
            "text": COL_ERROR_TEXT, "outline": "#F3C7C3", "disabled_fill": "#F9FAFB", "disabled_text": "#C9CDD4",
        },
    }

    def __init__(self, parent, text, command, width, height, radius, font, bg_parent, style="primary"):
        super().__init__(parent, width=S(width), height=S(height), highlightthickness=0, bd=0, bg=bg_parent)
        self._base_w = S(width)
        self._base_h = S(height)
        self._radius = S(radius)
        self._font = font
        self._text = text
        self._command = command
        self._bg_parent = bg_parent
        self._style = style
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._cur_w = self._base_w
        self._cur_h = self._base_h
        self.configure(cursor="hand2")
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _on_configure(self, event):
        self._cur_w = event.width
        self._cur_h = event.height
        self._draw()

    def _on_enter(self, _e):
        self._hover = True
        self._draw()

    def _on_leave(self, _e):
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e):
        if not self._enabled:
            return
        self._pressed = True
        self._draw()

    def _on_release(self, e):
        if not self._enabled:
            return
        was = self._pressed
        self._pressed = False
        self._draw()
        if was and 0 <= e.x <= self._cur_w and 0 <= e.y <= self._cur_h and self._command:
            self._command()

    def _draw(self):
        self.delete("all")
        st = self.STYLES.get(self._style, self.STYLES["primary"])
        w = max(self._cur_w, self._base_w if self.winfo_width() <= 1 else self.winfo_width())
        h = max(self._cur_h, self._base_h if self.winfo_height() <= 1 else self.winfo_height())
        if not self._enabled:
            fill = st["disabled_fill"]
            fg = st["disabled_text"]
            outline = st["outline"] if self._style == "ghost" else ""
        else:
            if self._pressed:
                fill = st["active"]
            elif self._hover:
                fill = st["hover"]
            else:
                fill = st["fill"]
            fg = st["text"]
            outline = st["outline"]
        draw_round_rect(self, 1, 1, w - 1, h - 1, self._radius, fill=fill,
                        outline=outline or fill, width=S(1) if outline else 0)
        self.create_text(w / 2.0, h / 2.0, text=self._text, fill=fg, font=self._font, anchor="center")

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if self._enabled == enabled:
            return
        self._enabled = enabled
        self._hover = False
        self._pressed = False
        self.configure(cursor="hand2" if enabled else "")
        self._draw()

    def set_text(self, text):
        if text != self._text:
            self._text = text
            self._draw()

    def set_style(self, style):
        if style != self._style:
            self._style = style
            self._draw()

    def set_bg(self, color):
        self._bg_parent = color
        self.configure(bg=color)
        self._draw()


class QualityChip(tk.Canvas):
    def __init__(self, parent, text, selected, command, bg_parent, enabled=True):
        self._font = fnt(10.5, "bold" if selected else "normal")
        measure = tkfont.Font(font=self._font)
        width = max(S(66), measure.measure(text) + S(34))
        self._base_h = S(36)
        super().__init__(parent, width=width, height=self._base_h, highlightthickness=0, bd=0, bg=bg_parent)
        self._base_w = width
        self._cur_w = width
        self._cur_h = self._base_h
        self._text = text
        self._selected = bool(selected)
        self._command = command
        self._bg_parent = bg_parent
        self._enabled = enabled
        self._hover = False
        self._pressed = False
        self.configure(cursor="hand2" if enabled else "")
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _on_configure(self, event):
        self._cur_w = event.width
        self._cur_h = event.height
        self._draw()

    def _on_enter(self, _e):
        self._hover = True
        self._draw()

    def _on_leave(self, _e):
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e):
        if not self._enabled:
            return
        self._pressed = True
        self._draw()

    def _on_release(self, e):
        if not self._enabled:
            return
        was = self._pressed
        self._pressed = False
        self._draw()
        if was and 0 <= e.x <= self._cur_w and 0 <= e.y <= self._cur_h and self._command:
            self._command()

    def _draw(self):
        self.delete("all")
        w = max(self._cur_w, self.winfo_width() if self.winfo_width() > 1 else self._base_w)
        h = max(self._cur_h, self.winfo_height() if self.winfo_height() > 1 else self._base_h)
        if self._selected:
            if self._enabled:
                fill = COL_ACCENT_PRESS if self._pressed else (COL_ACCENT_HOVER if self._hover else COL_ACCENT)
                fg = "#FFFFFF"
            else:
                fill = "#F8CAD8"
                fg = "#FFFFFF"
            outline = fill
        else:
            fill = "#E1E4E8" if (self._pressed and self._enabled) else ("#EAECEF" if (self._hover and self._enabled) else "#F3F4F6")
            fg = "#4B5563" if self._enabled else "#B8BDC7"
            outline = fill
        draw_round_rect(self, 1, 1, w - 1, h - 1, h / 2.0, fill=fill, outline=outline, width=0)
        self.create_text(w / 2.0, h / 2.0, text=self._text, fill=fg, font=self._font, anchor="center")

    def set_selected(self, selected):
        selected = bool(selected)
        if selected == self._selected:
            return
        self._selected = selected
        self._font = fnt(10.5, "bold" if selected else "normal")
        self._draw()

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self._hover = False
        self._pressed = False
        self.configure(cursor="hand2" if enabled else "")
        self._draw()


class RoundedEntry(tk.Canvas):
    def __init__(self, parent, placeholder="", text="", height=46, radius=12, font=None,
                 bg_parent=COL_CARD, fill="#F8F9FB", border=COL_BORDER, focus_border=COL_ACCENT,
                 text_color=COL_TEXT, placeholder_color=COL_TEXT3):
        super().__init__(parent, height=S(height), highlightthickness=0, bd=0, bg=bg_parent)
        self._h = S(height)
        self._radius = S(radius)
        self._font = font
        self._bg_parent = bg_parent
        self._fill = fill
        self._border = border
        self._focus_border = focus_border
        self._text_color = text_color
        self._placeholder_color = placeholder_color
        self._placeholder = placeholder
        self._placeholder_active = False
        self._focused = False
        self._enabled = True
        self.entry = tk.Entry(self, bd=0, relief="flat", highlightthickness=0, bg=fill, fg=text_color,
                             insertbackground=focus_border, font=font, disabledbackground="#F3F4F6",
                             disabledforeground="#6B7280")
        self._win = self.create_window(S(15), self._h // 2, anchor="w", window=self.entry)
        self.configure(cursor="xterm")
        self.bind("<Configure>", self._on_configure)
        self.bind("<Button-1>", self._on_canvas_click)
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        self.entry.bind("<KeyPress>", self._on_key_press)
        self.entry.bind("<<Paste>>", self._on_paste)
        self.entry.bind("<<Cut>>", self._on_cut)
        if text:
            self.set(text)
        elif placeholder:
            self._activate_placeholder()
        self._draw()

    def _on_canvas_click(self, _e):
        if self._enabled:
            self.entry.focus_set()

    def _on_configure(self, event):
        self._draw()

    def _activate_placeholder(self):
        self._placeholder_active = True
        self.entry.delete(0, "end")
        self.entry.insert(0, self._placeholder)
        self.entry.configure(fg=self._placeholder_color if self._enabled else "#98A2B3")

    def _deactivate_placeholder(self):
        if self._placeholder_active:
            self._placeholder_active = False
            self.entry.delete(0, "end")
            self.entry.configure(fg=self._text_color)

    def _on_focus_in(self, _e):
        self._focused = True
        self._draw()

    def _on_focus_out(self, _e):
        self._focused = False
        if self._enabled and not self.entry.get():
            self._activate_placeholder()
        self._draw()

    def _on_key_press(self, event):
        if not self._placeholder_active:
            return None
        if event.keysym in ("BackSpace", "Delete"):
            self._deactivate_placeholder()
            return "break"
        if event.char and event.char.isprintable() and not (event.state & 0x4):
            self._deactivate_placeholder()
        return None

    def _on_paste(self, _event):
        if self._placeholder_active:
            self._deactivate_placeholder()
        return None

    def _on_cut(self, _event):
        if self._placeholder_active:
            return "break"
        return None

    def _draw(self):
        self.delete("bg")
        w = self.winfo_width() if self.winfo_width() > 1 else S(240)
        h = self._h
        fill = self._fill if self._enabled else "#F3F4F6"
        outline = self._focus_border if (self._focused and self._enabled) else self._border
        width = S(2) if (self._focused and self._enabled) else S(1)
        draw_round_rect(self, S(1), S(1), w - S(1), h - S(1), self._radius, fill=fill,
                        outline=outline, width=width, tags="bg")
        self.tag_lower("bg")
        self.coords(self._win, S(15), h // 2)
        self.itemconfigure(self._win, width=max(S(20), w - S(30)), height=S(26))
        self.entry.configure(bg=fill)

    def get(self):
        if self._placeholder_active:
            return ""
        return self.entry.get().strip()

    def set(self, text):
        text = "" if text is None else str(text)
        if self._placeholder_active:
            self._placeholder_active = False
        self.entry.delete(0, "end")
        if text:
            self.entry.configure(fg=self._text_color)
            self.entry.insert(0, text)
        elif self._placeholder:
            self._activate_placeholder()

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if enabled:
            self.entry.configure(state="normal")
            if self._placeholder_active:
                self.entry.configure(fg=self._placeholder_color)
            elif not self.entry.get():
                if self._placeholder:
                    self._activate_placeholder()
            else:
                self.entry.configure(fg=self._text_color)
        else:
            if self._placeholder_active:
                self._placeholder_active = False
                self.entry.delete(0, "end")
            self.entry.configure(state="disabled")
        self.configure(cursor="xterm" if enabled else "")
        self._draw()

    def bind_return(self, callback):
        self.entry.bind("<Return>", lambda _e: callback())
        self.entry.bind("<KP_Enter>", lambda _e: callback())

    def focus(self):
        if self._enabled:
            self.entry.focus_set()


class ProgressBar(tk.Canvas):
    def __init__(self, parent, height=8, bg_parent=COL_SOFT, track="#ECEFF3", fill=COL_ACCENT):
        super().__init__(parent, height=S(height), highlightthickness=0, bd=0, bg=bg_parent)
        self._h = S(height)
        self._value = 0.0
        self._bg_parent = bg_parent
        self._track = track
        self._fill = fill
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def _draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else S(200)
        h = self._h
        draw_round_rect(self, 0, 0, w - 1, h - 1, h / 2.0, fill=self._track, outline=self._track, width=0)
        if self._value > 0:
            fw = max(h, int(w * min(1.0, self._value)))
            draw_round_rect(self, 0, 0, fw - 1, h - 1, h / 2.0, fill=self._fill, outline=self._fill, width=0)

    def set_value(self, value):
        value = max(0.0, min(1.0, float(value or 0.0)))
        if abs(value - self._value) < 0.001 and value not in (0.0, 1.0):
            return
        self._value = value
        self._draw()

    def set_fill(self, color):
        if color != self._fill:
            self._fill = color
            self._draw()

    def set_bg(self, color):
        self._bg_parent = color
        self.configure(bg=color)
        self._draw()


class RoundedContainer(tk.Canvas):
    def __init__(self, parent, radius=18, fill="#FFFFFF", outline=COL_BORDER, padding=(24, 20),
                 bg_parent=COL_BG, shadow=False, height=None):
        super().__init__(parent, highlightthickness=0, bd=0, bg=bg_parent)
        if height is not None:
            self.configure(height=S(height))
        self._radius = S(radius)
        self._fill = fill
        self._outline = outline
        self._padx = S(padding[0])
        self._pady = S(padding[1])
        self._shadow = shadow
        self._bg_parent = bg_parent
        self.inner = tk.Frame(self, bg=fill)
        self._win = self.create_window(0, 0, anchor="nw", window=self.inner)
        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, event):
        w, h = event.width, event.height
        if w < 4 or h < 4:
            return
        self.delete("bg")
        if self._shadow:
            draw_round_rect(self, S(2), S(4), w - S(2), h - S(1), self._radius,
                            fill="#E9ECF2", outline="#E9ECF2", width=0, tags="bg")
        draw_round_rect(self, S(1), S(1), w - S(1), h - S(1), self._radius,
                        fill=self._fill, outline=self._outline or self._fill,
                        width=S(1) if self._outline else 0, tags="bg")
        self.tag_lower("bg")
        self.coords(self._win, self._padx, self._pady)
        self.itemconfigure(self._win, width=max(1, w - 2 * self._padx), height=max(1, h - 2 * self._pady))

    def set_fill(self, fill, outline=None):
        self._fill = fill
        self._outline = fill if outline is None else outline
        self.inner.configure(bg=fill)
        event = SimpleNamespace(width=self.winfo_width(), height=self.winfo_height())
        if event.width > 4 and event.height > 4:
            self._on_configure(event)

    def set_bg(self, color):
        self._bg_parent = color
        self.configure(bg=color)
        event = SimpleNamespace(width=self.winfo_width(), height=self.winfo_height())
        if event.width > 4 and event.height > 4:
            self._on_configure(event)


class AccountPill(tk.Canvas):
    PALETTE = {
        "ok": ("#ECFDF3", "#067647", "#12B76A"),
        "neutral": ("#EEF0F3", "#4B5563", "#98A2B3"),
        "warn": (COL_WARN_SOFT, COL_WARN_TEXT, COL_WARN_DOT),
        "error": (COL_ERROR_SOFT, COL_ERROR_TEXT, COL_ERROR),
    }

    def __init__(self, parent, bg_parent, text="", state="neutral"):
        super().__init__(parent, highlightthickness=0, bd=0, bg=bg_parent, height=S(32), width=S(100))
        self._bg_parent = bg_parent
        self._font = fnt(10)
        self._text = text
        self._state = state
        self._render()

    def set(self, text, state="neutral"):
        self._text = text or ""
        self._state = state if state in self.PALETTE else "neutral"
        self._render()

    def set_bg(self, color):
        self._bg_parent = color
        self.configure(bg=color)
        self._render()

    def _render(self):
        self.delete("all")
        bg, fg, dot = self.PALETTE.get(self._state, self.PALETTE["neutral"])
        measure = tkfont.Font(font=self._font)
        tw = measure.measure(self._text)
        w = tw + S(50)
        h = S(32)
        self.configure(width=w, height=h, bg=self._bg_parent)
        draw_round_rect(self, 0, 0, w - 1, h - 1, h / 2.0, fill=bg, outline=bg, width=0)
        r = S(3.5)
        cx, cy = S(16), h / 2.0
        self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=dot, outline=dot)
        self.create_text(S(28), h / 2.0, text=self._text, fill=fg, font=self._font, anchor="w")


class RoundedDropdown(tk.Canvas):
    """极简圆角下拉选择（用于分P切换），弹出菜单使用系统菜单。"""

    def __init__(self, parent, values, on_select, width=560, height=36, bg_parent=COL_CARD, font=None):
        super().__init__(parent, width=S(width), height=S(height), highlightthickness=0, bd=0, bg=bg_parent)
        self._base_w = S(width)
        self._base_h = S(height)
        self._cur_w = self._base_w
        self._cur_h = self._base_h
        self._bg_parent = bg_parent
        self._font = font or fnt(10)
        self._values = list(values)
        self._index = 0
        self._on_select = on_select
        self._enabled = True
        self._hover = False
        self._open = False
        self.configure(cursor="hand2")
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._draw()

    def _on_configure(self, event):
        self._cur_w = event.width
        self._cur_h = event.height
        self._draw()

    def _on_enter(self, _e):
        self._hover = True
        self._draw()

    def _on_leave(self, _e):
        self._hover = False
        self._draw()

    def _ellipsize(self, text, max_w):
        f = tkfont.Font(font=self._font)
        if f.measure(text) <= max_w:
            return text
        ell = "…"
        while len(text) > 1 and f.measure(text + ell) > max_w:
            text = text[:-1]
        return text.rstrip() + ell

    def _draw(self):
        self.delete("all")
        w = max(self._cur_w, self.winfo_width() if self.winfo_width() > 1 else self._base_w)
        h = max(self._cur_h, self.winfo_height() if self.winfo_height() > 1 else self._base_h)
        if not self._enabled:
            fill, outline, fg = "#F3F4F6", "#EDEFF2", "#A6AEBB"
        else:
            fill = "#EEF0F3" if (self._hover or self._open) else "#F8F9FB"
            outline = COL_ACCENT if self._open else COL_BORDER
            fg = COL_TEXT2
        draw_round_rect(self, 1, 1, w - 1, h - 1, h / 2.0, fill=fill, outline=outline,
                        width=S(1), tags="bg")
        text = self._values[self._index] if self._values else "请选择分P"
        avail = max(S(40), w - S(52))
        self.create_text(S(16), h / 2.0, text=self._ellipsize(text, avail), fill=fg,
                         font=self._font, anchor="w")
        cx, cy = w - S(20), h / 2.0 - S(1)
        self.create_line(cx - S(4), cy - S(2), cx, cy + S(2), cx + S(4), cy - S(2),
                         fill=fg, width=S(1.6), capstyle="round", joinstyle="round")

    def _on_click(self, _e):
        if not self._enabled or not self._values:
            return
        if len(self._values) > 28:
            self._open_long_list()
            return
        self._open = True
        self._draw()
        menu = tk.Menu(self, tearoff=0, font=self._font, bg="#FFFFFF", fg=COL_TEXT,
                       activebackground=COL_ACCENT_SOFT, activeforeground=COL_ACCENT_PRESS,
                       bd=0, relief="flat")
        for i, label in enumerate(self._values):
            menu.add_command(label=("●  " if i == self._index else "     ") + label,
                             command=lambda i=i: self._choose(i))
        try:
            menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self._base_h + S(4))
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass
            self._open = False
            self._draw()

    def _open_long_list(self):
        """长列表（如几百集的番剧）用带滚动条的选集窗口，避免系统菜单超出屏幕。"""
        top = tk.Toplevel(self)
        top.title("选择剧集")
        top.configure(bg=COL_BG)
        try:
            top.transient(self.winfo_toplevel())
        except Exception:
            pass
        w, h = S(500), S(520)
        sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()
        x = min(max(0, self.winfo_rootx()), max(0, sw - w - S(20)))
        y = self.winfo_rooty() + self._base_h + S(6)
        y = min(y, max(0, sh - h - S(40)))
        top.geometry(f"{w}x{h}+{x}+{y}")
        top.resizable(False, False)
        tk.Label(top, text=f"选择剧集（共 {len(self._values)} 条，含预告/花絮）", font=fnt(11, "bold"),
                 fg=COL_TEXT, bg=COL_BG).pack(anchor="w", padx=S(18), pady=(S(14), S(8)))
        body = tk.Frame(top, bg=COL_CARD)
        body.pack(fill="both", expand=True, padx=S(14))
        lb = tk.Listbox(body, font=self._font, activestyle="none", bg="#FFFFFF", fg=COL_TEXT,
                        selectbackground=COL_ACCENT, selectforeground="#FFFFFF", highlightthickness=0,
                        bd=0, relief="flat", exportselection=False)
        sb = tk.Scrollbar(body, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        lb.pack(side="left", fill="both", expand=True)
        for label in self._values:
            lb.insert("end", "  " + label)
        lb.selection_set(self._index)
        lb.activate(self._index)
        lb.see(self._index)

        def choose(_e=None):
            sel = lb.curselection()
            idx = sel[0] if sel else lb.index("active")
            try:
                top.grab_release()
            except Exception:
                pass
            top.destroy()
            self._choose(idx)

        def cancel(_e=None):
            try:
                top.grab_release()
            except Exception:
                pass
            top.destroy()

        lb.bind("<Double-Button-1>", choose)
        lb.bind("<Return>", choose)
        top.bind("<Escape>", cancel)
        btns = tk.Frame(top, bg=COL_BG)
        btns.pack(fill="x", padx=S(14), pady=S(12))
        ok_btn = RoundedButton(btns, "确定", choose, width=84, height=36, radius=10,
                               font=fnt(10, "bold"), bg_parent=COL_BG, style="primary")
        ok_btn.pack(side="right")
        cancel_btn = RoundedButton(btns, "取消", cancel, width=72, height=36, radius=10,
                                   font=fnt(10, "bold"), bg_parent=COL_BG, style="ghost")
        cancel_btn.pack(side="right", padx=(0, S(8)))
        try:
            top.grab_set()
        except Exception:
            pass
        lb.focus_set()

    def _choose(self, idx):
        if idx == self._index:
            return
        self._index = idx
        self._draw()
        if self._on_select:
            self._on_select(idx)

    def set_values(self, values, index=0):
        self._values = list(values)
        self._index = max(0, min(index, len(self._values) - 1)) if self._values else 0
        self._draw()

    def set_index(self, index):
        if self._values:
            self._index = max(0, min(index, len(self._values) - 1))
        self._draw()

    def get_index(self):
        return self._index

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self._hover = False
        self.configure(cursor="hand2" if enabled else "")
        self._draw()


# ---------------------------------------------------------------------------
# 进度汇聚（后台下载线程 -> 主线程 UI 队列）
# ---------------------------------------------------------------------------

class GuiProgressSink:
    """与 bili_dl.ProgressBoard 同接口，供后台下载线程调用；快照通过 queue 送回主线程。"""

    def __init__(self, emit_callback):
        self.lock = threading.Lock()
        self.items = {}
        self.order = []
        self.emit_callback = emit_callback
        self.t0 = time.monotonic()
        self.last_emit = 0.0

    def _ensure_locked(self, label, total=None):
        if label not in self.items:
            self.order.append(label)
            self.items[label] = {"done": 0, "base": 0, "total": total, "t0": time.monotonic()}

    def _snapshot_locked(self, now):
        items = []
        done_total = 0
        total_size = 0
        all_total = bool(self.order)
        moved = 0.0
        for label in self.order:
            it = self.items[label]
            done = it["done"]
            total = it["total"]
            moved += max(0, done - it["base"])
            done_total += done
            if total:
                total_size += total
                items.append({"label": label, "done": done, "total": total,
                              "pct": min(100.0, done * 100.0 / total)})
            else:
                all_total = False
                items.append({"label": label, "done": done, "total": None, "pct": None})
        elapsed = max(0.001, now - self.t0)
        speed = moved / elapsed
        total = total_size if (all_total and total_size > 0) else None
        if total:
            done = sum(min(i["done"], i["total"]) for i in items)
            eta = 0.0 if done >= total else ((total - done) / speed if speed > 1 else None)
        else:
            done = done_total
            eta = None
        return {"done": done, "total": total, "speed": speed, "eta": eta, "items": items}

    def _maybe_emit(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_emit < 0.08:
            return
        self.last_emit = now
        with self.lock:
            snap = self._snapshot_locked(now)
        try:
            self.emit_callback(snap)
        except Exception:
            pass

    def add(self, label, total=None):
        with self.lock:
            self._ensure_locked(label, total)

    def seed(self, label, done, total=None):
        with self.lock:
            self._ensure_locked(label, total)
            it = self.items[label]
            it["done"] = done
            it["base"] = done
            it["t0"] = time.monotonic()
            if total:
                it["total"] = total
        self._maybe_emit(True)

    def set_total(self, label, total):
        with self.lock:
            self._ensure_locked(label, total)
            if total:
                self.items[label]["total"] = total
        self._maybe_emit(False)

    def advance(self, label, n):
        with self.lock:
            self._ensure_locked(label)
            self.items[label]["done"] += n
        self._maybe_emit(False)

    def finish(self, label, size):
        with self.lock:
            self._ensure_locked(label, size)
            self.items[label]["done"] = size
            self.items[label]["total"] = size
        self._maybe_emit(True)


# ---------------------------------------------------------------------------
# 设置窗口（Cookie）
# ---------------------------------------------------------------------------

class SettingsDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("设置 · bili-dl")
        self.configure(bg=COL_BG)
        self.resizable(False, False)
        self.transient(app.root)
        w, h = S(700), S(590)
        try:
            rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
            rw, rh = app.root.winfo_width(), app.root.winfo_height()
            px = rx + max(0, (rw - w) // 2)
            py = ry + max(0, (rh - h) // 2)
        except Exception:
            px = py = S(120)
        self.geometry(f"{w}x{h}+{px}+{py}")
        try:
            ico = resource_path("assets/icon.ico")
            if os.path.exists(ico):
                self.iconbitmap(ico)
        except Exception:
            pass
        self._closed = False
        self._busy = False
        self._queued_after = []
        self.result_queue = queue.Queue()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        self.bind("<Control-Return>", lambda _e: self._on_save())
        self.after(60, self._grab_focus)
        self.after(80, self._poll_results)

    def _grab_focus(self):
        if self._closed:
            return
        try:
            self.grab_set()
        except Exception:
            pass

    def _build_ui(self):
        # 顶栏
        header = tk.Frame(self, bg=COL_BG)
        header.pack(fill="x", padx=S(28), pady=(S(20), S(12)))
        left = tk.Frame(header, bg=COL_BG)
        left.pack(side="left")
        tk.Label(left, text="设置", font=fnt(20, "bold"), fg=COL_TEXT, bg=COL_BG).pack(anchor="w")
        tk.Label(left, text="账号 Cookie · 保存时自动规范化并验证登录态", font=fnt(10),
                 fg=COL_TEXT2, bg=COL_BG).pack(anchor="w", pady=(S(2), 0))
        self.close_btn = RoundedButton(header, "完成", self._close, width=72, height=34, radius=17,
                                       font=fnt(10, "bold"), bg_parent=COL_BG, style="ghost")
        self.close_btn.pack(side="right")

        card = RoundedContainer(self, radius=20, fill=COL_CARD, outline=COL_BORDER,
                                padding=(26, 22), bg_parent=COL_BG, shadow=True)
        card.pack(fill="both", expand=True, padx=S(24), pady=(0, S(22)))
        inner = card.inner

        # 当前账号
        cur_row = tk.Frame(inner, bg=COL_CARD)
        cur_row.pack(fill="x")
        tk.Label(cur_row, text="当前账号", font=fnt(10.5, "bold"), fg=COL_TEXT, bg=COL_CARD).pack(side="left")
        cur_text, cur_state = short_account_label(getattr(self.app, "account_raw_label", ""))
        self.current_pill = AccountPill(cur_row, COL_CARD, text=cur_text, state=cur_state)
        self.current_pill.pack(side="right")

        # 输入区标题
        tk.Label(inner, text="粘贴 Cookie", font=fnt(11, "bold"), fg=COL_TEXT,
                 bg=COL_CARD).pack(anchor="w", pady=(S(14), 0))
        tk.Label(inner, text="支持完整 Cookie 整行、SESSDATA 单值、Cookie: 前缀或 Netscape cookies.txt 文本",
                 font=fnt(9), fg=COL_TEXT3, bg=COL_CARD).pack(anchor="w", pady=(S(3), 0))

        box = RoundedContainer(inner, height=172, radius=14, fill="#F8F9FB", outline=COL_BORDER,
                               padding=(12, 10), bg_parent=COL_CARD)
        box.pack(fill="x", pady=(S(8), 0))
        self.cookie_text = tk.Text(
            box.inner, bg="#F8F9FB", fg=COL_TEXT, insertbackground=COL_ACCENT, bd=0, relief="flat",
            highlightthickness=0, wrap="word", font=fnt(9.5), padx=S(2), pady=S(2),
            selectbackground="#FBD0DE", selectforeground=COL_TEXT,
        )
        self.cookie_text.pack(fill="both", expand=True)
        self.placeholder = tk.Label(
            box.inner, text="在这里粘贴 Cookie，例如：SESSDATA=...; bili_jct=...; buvid3=...\n\n也可从浏览器 Network 里直接复制整行 Cookie，或点下方「从剪贴板填入」。",
            bg="#F8F9FB", fg=COL_TEXT3, font=fnt(9.5), justify="left", anchor="nw",
        )
        self.placeholder.place(x=S(2), y=S(2))
        self.placeholder.bind("<Button-1>", lambda _e: self.cookie_text.focus_set())
        self.cookie_text.bind("<FocusIn>", self._update_placeholder)
        self.cookie_text.bind("<FocusOut>", self._update_placeholder)
        self.cookie_text.bind("<KeyRelease>", self._update_placeholder)
        self.cookie_text.bind("<<Paste>>", lambda _e: self.after(20, self._update_placeholder))

        # 快捷按钮
        tools = tk.Frame(inner, bg=COL_CARD)
        tools.pack(fill="x", pady=(S(10), 0))
        self.paste_btn = RoundedButton(tools, "从剪贴板填入", self._paste_clipboard, width=128, height=36,
                                       radius=10, font=fnt(10, "bold"), bg_parent=COL_CARD, style="primary")
        self.paste_btn.pack(side="left")
        self.import_btn = RoundedButton(tools, "从文件导入…", self._import_file, width=112, height=36,
                                        radius=10, font=fnt(10, "bold"), bg_parent=COL_CARD, style="ghost")
        self.import_btn.pack(side="left", padx=(S(8), 0))
        self.clear_btn = RoundedButton(tools, "清空", self._clear_text, width=68, height=36,
                                       radius=10, font=fnt(10, "bold"), bg_parent=COL_CARD, style="ghost")
        self.clear_btn.pack(side="left", padx=(S(8), 0))

        # 获取方法
        howto = (
            "怎么获取：浏览器登录 B 站 → 按 F12 → Network（网络）→ 刷新并点任一 api.bilibili.com 请求 → "
            "复制 Request Headers 里的 Cookie 整行；也可以只复制 SESSDATA 的值。\n"
            "保存时会自动规范为单行、写入程序目录的 cookie.txt，并立即请求 nav 验证账号。"
        )
        tk.Label(inner, text=howto, font=fnt(9), fg=COL_TEXT2, bg=COL_CARD, justify="left",
                 anchor="w", wraplength=S(600)).pack(fill="x", pady=(S(10), 0))

        self.msg_label = tk.Label(inner, text="", font=fnt(9.5), fg=COL_TEXT2, bg=COL_CARD,
                                  anchor="w", justify="left", wraplength=S(600))
        self.msg_label.pack(fill="x", pady=(S(8), 0))

        # 底部按钮
        bottom = tk.Frame(inner, bg=COL_CARD)
        bottom.pack(side="bottom", fill="x", pady=(S(8), 0))
        self.save_btn = RoundedButton(bottom, "保存并验证", self._on_save, width=124, height=42,
                                      radius=12, font=fnt(10.5, "bold"), bg_parent=COL_CARD, style="primary")
        self.save_btn.pack(side="right")
        self.cancel_btn = RoundedButton(bottom, "取消", self._close, width=82, height=42,
                                        radius=12, font=fnt(10.5, "bold"), bg_parent=COL_CARD, style="ghost")
        self.cancel_btn.pack(side="right", padx=(0, S(8)))

    def _text_value(self):
        return self.cookie_text.get("1.0", "end").strip()

    def _update_placeholder(self, _event=None):
        try:
            empty = not self._text_value()
            if empty:
                self.placeholder.place(x=S(2), y=S(2))
            else:
                self.placeholder.place_forget()
        except Exception:
            pass

    def _set_text(self, text):
        self.cookie_text.delete("1.0", "end")
        if text:
            self.cookie_text.insert("1.0", text)
        self._update_placeholder()

    def _set_msg(self, text, kind="info"):
        colors = {"info": COL_TEXT2, "ok": COL_SUCCESS_TEXT, "err": COL_ERROR_TEXT, "warn": COL_WARN_TEXT}
        self.msg_label.configure(text=text, fg=colors.get(kind, COL_TEXT2))

    def _set_busy(self, busy):
        self._busy = busy
        self.save_btn.set_enabled(not busy)
        self.save_btn.set_text("验证中…" if busy else "保存并验证")
        for btn in (self.paste_btn, self.import_btn, self.clear_btn, self.cancel_btn):
            btn.set_enabled(not busy)
        try:
            self.cookie_text.configure(state="disabled" if busy else "normal")
        except Exception:
            pass

    def _paste_clipboard(self):
        if self._busy:
            return
        try:
            raw = self.clipboard_get()
        except Exception:
            raw = ""
        if not raw.strip():
            self._set_msg("剪贴板为空。请先在浏览器里复制 Cookie，再点「从剪贴板填入」。", "err")
            return
        try:
            cookie = normalize_cookie_input(raw)
        except Exception as e:
            self._set_msg(f"剪贴板内容不是有效 Cookie：{e}", "err")
            return
        self._set_text(cookie)
        self._set_msg(f"已从剪贴板识别并填入 Cookie（{len(cookie)} 字符），点「保存并验证」即可。", "ok")
        self.cookie_text.focus_set()

    def _import_file(self):
        if self._busy:
            return
        path = filedialog.askopenfilename(
            parent=self, title="选择 Cookie 文本文件",
            filetypes=[("Cookie 文本", "*.txt"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
                raw = f.read()
            cookie = normalize_cookie_input(raw)
        except Exception as e:
            self._set_msg(f"读取或识别失败：{e}", "err")
            return
        self._set_text(cookie)
        self._set_msg(f"已从文件导入 Cookie（{len(cookie)} 字符），点「保存并验证」即可。", "ok")

    def _clear_text(self):
        if self._busy:
            return
        self._set_text("")
        self._set_msg("", "info")
        self.cookie_text.focus_set()

    def _on_save(self):
        if self._busy or self._closed:
            return
        raw = self._text_value()
        if not raw:
            self._set_msg("请先粘贴 Cookie，或点「从剪贴板填入」。", "err")
            return
        try:
            cookie = normalize_cookie_input(raw)
        except Exception as e:
            self._set_msg(f"Cookie 格式无法识别：{e}", "err")
            return
        if "SESSDATA=" not in cookie:
            self._set_msg("没有找到 SESSDATA。请粘贴完整 Cookie 整行，或只粘贴 SESSDATA 的值。", "err")
            return
        self._set_busy(True)
        self._set_msg("正在请求 B 站 nav 接口验证账号…", "info")
        threading.Thread(target=self._validate_worker, args=(cookie,), daemon=True).start()

    def _validate_worker(self, cookie):
        try:
            http = b.HttpClient(cookie, b.UA_DEFAULT, timeout=15)
            d = http.get_json(b.API_NAV, params={"web_location": "333.1387"}, retries=2)
            code = d.get("code")
            if code != 0:
                raise b.BiliError(f"接口返回 code={code} {d.get('message') or ''}".strip())
            data = d.get("data") or {}
            if not data.get("isLogin"):
                raise b.BiliError("Cookie 无效或已过期（nav 显示未登录）")
            tmp = self.app.cookie_path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(cookie)
            os.replace(tmp, self.app.cookie_path)
            vip_obj = data.get("vip") if isinstance(data.get("vip"), dict) else {}
            vip = (data.get("vipStatus") == 1) or (vip_obj.get("status") == 1)
            label = f"已登录 {data.get('uname') or ''}（{'大会员' if vip else '普通账号'}）".strip()
            self.result_queue.put(("ok", (cookie, label)))
        except Exception as e:
            self.result_queue.put(("err", str(e)))

    def _poll_results(self):
        if self._closed:
            return
        try:
            while True:
                kind, payload = self.result_queue.get_nowait()
                if kind == "ok":
                    cookie, label = payload
                    self.app.apply_cookie(cookie, label)
                    text, state = short_account_label(label)
                    self.current_pill.set(text, state)
                    self._set_busy(False)
                    self._set_msg(f"已保存并通过验证：{label}。Cookie 已写入 cookie.txt。", "ok")
                    self._queued_after.append(self.after(900, self._close))
                else:
                    self._set_busy(False)
                    self._set_msg(f"验证失败：{payload}", "err")
        except queue.Empty:
            pass
        if not self._closed:
            self._queued_after.append(self.after(80, self._poll_results))

    def _close(self):
        if self._closed:
            return
        self._closed = True
        for after_id in self._queued_after:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class BiliDlApp:
    def __init__(self, root):
        self.root = root
        self.base_dir = app_dir()
        self.cookie_path = os.path.join(self.base_dir, "cookie.txt")
        self.cookie = self._load_cookie()
        self.events = queue.Queue()
        self.state = "idle"
        self.parsed = None
        self.selected_quality = None
        self.chips = []
        self.cancel_event = None
        self.last_output = None
        self.worker = None
        self._closing = False
        self._poll_job = None
        self.account_raw_label = "正在检查账号…"
        self.settings_dialog = None

        self.default_output = os.path.join(self.base_dir, "downloads")
        self._build_ui()
        self._apply_controls()
        self._set_status_idle()
        self._start_account_check()
        self._poll_queue()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(120, self._focus_link_entry)

    # ---------- 启动 / 外部状态 ----------

    def _load_cookie(self):
        try:
            args = SimpleNamespace(
                cookie=None,
                cookie_file=self.cookie_path if os.path.isfile(self.cookie_path) else None,
                sessdata=None,
            )
            return b.load_cookie(args)
        except Exception:
            return ""

    def _focus_link_entry(self):
        try:
            self.link_entry.focus()
        except Exception:
            pass

    def _update_account(self, label):
        self.account_raw_label = label or ""
        text, state = short_account_label(self.account_raw_label)
        self.account_pill.set(text, state)

    def _open_settings(self):
        if self.state in ("parsing", "probing", "downloading", "merging"):
            return
        if self.settings_dialog is not None:
            try:
                if self.settings_dialog.winfo_exists():
                    self.settings_dialog.lift()
                    self.settings_dialog.focus_set()
                    return
            except Exception:
                pass
        self.settings_dialog = SettingsDialog(self)

    def apply_cookie(self, cookie, label):
        changed = (cookie or "") != (self.cookie or "")
        self.cookie = cookie or ""
        self._update_account(label or "")
        if changed:
            self.parsed = None
            self.selected_quality = None
            self._clear_chips()
            self.title_label.configure(text="解析后在这里显示视频标题与作者信息", font=fnt(12), fg=COL_TEXT3)
            self.meta_label.configure(text="")
            self.page_row.pack_forget()
            self.page_label.configure(text="分P")
            self.quality_note.configure(text="解析链接后显示可选清晰度", fg=COL_TEXT3)
            self.state = "idle"
            self._set_status_idle()
            self._apply_controls()
            text, _state = short_account_label(label or "")
            self.parse_msg.configure(text=f"Cookie 已更新为 {text}，请重新解析链接", fg=COL_SUCCESS_TEXT)
        else:
            text, _state = short_account_label(label or "")
            self.parse_msg.configure(text=f"Cookie 已验证：{text}", fg=COL_SUCCESS_TEXT)

    def _start_account_check(self):
        if not self.cookie:
            self.events.put(("account", "游客（未提供 Cookie）"))
            return

        def run():
            try:
                http = b.HttpClient(self.cookie, b.UA_DEFAULT, timeout=15)
                label = b.Resolver(http, {}).auth_label()
            except Exception:
                label = "已登录 · 状态未知"
            self.events.put(("account", label))

        threading.Thread(target=run, daemon=True).start()

    def _poll_queue(self):
        if self._closing:
            return
        try:
            for _ in range(200):
                kind, payload = self.events.get_nowait()
                self._handle_event(kind, payload)
        except queue.Empty:
            pass
        if not self._closing:
            self._poll_job = self.root.after(40, self._poll_queue)

    def _handle_event(self, kind, payload):
        if kind == "account":
            self._update_account(payload)
        elif kind == "parse_ok":
            self._on_parse_ok(payload)
        elif kind == "parse_err":
            self._on_parse_err(payload)
        elif kind == "page_ok":
            self._on_page_ok(payload)
        elif kind == "page_err":
            self._on_page_err(payload)
        elif kind == "progress":
            self._on_progress(payload)
        elif kind == "status":
            self._on_status_event(payload)
        elif kind == "done":
            self._on_done(payload)
        elif kind == "error":
            self._on_download_error(payload)
        elif kind == "cancelled":
            self._on_cancelled(payload)

    # ---------- 界面搭建 ----------

    def _build_ui(self):
        root = self.root
        root.title(APP_TITLE)
        root.configure(bg=COL_BG)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w = min(S(1040), max(S(920), sw - S(40)))
        h = min(S(745), max(S(700), sh - S(80)))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - S(12))
        root.geometry(f"{w}x{h}+{x}+{y}")
        root.minsize(S(920), S(700))
        try:
            ico = resource_path("assets/icon.ico")
            if os.path.exists(ico):
                root.iconbitmap(ico)
        except Exception:
            pass

        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=1)

        # ---- 顶栏 ----
        header = tk.Frame(root, bg=COL_BG)
        header.grid(row=0, column=0, sticky="ew", padx=S(34), pady=(S(20), S(14)))
        header.grid_columnconfigure(0, weight=1)

        left = tk.Frame(header, bg=COL_BG)
        left.grid(row=0, column=0, sticky="w")
        try:
            self._icon_src = tk.PhotoImage(file=resource_path("assets/icon.png"))
            factor = max(1, int(round(256.0 / max(1, S(42)))))
            self._icon_img = self._icon_src.subsample(factor, factor)
            icon_lbl = tk.Label(left, image=self._icon_img, bg=COL_BG, bd=0)
            icon_lbl.pack(side="left")
        except Exception:
            icon_lbl = tk.Label(left, text="↓", font=fnt(24, "bold"), fg="#FFFFFF", bg=COL_ACCENT,
                                width=2, height=1)
            icon_lbl.pack(side="left")
        title_box = tk.Frame(left, bg=COL_BG)
        title_box.pack(side="left", padx=(S(12), 0))
        tk.Label(title_box, text="bili-dl", font=fnt(22, "bold"), fg=COL_TEXT, bg=COL_BG).pack(anchor="w")
        tk.Label(title_box, text="B 站视频下载器", font=fnt(10), fg=COL_TEXT2, bg=COL_BG).pack(anchor="w")

        self.settings_btn = RoundedButton(header, "设置", self._open_settings, width=72, height=32,
                                          radius=16, font=fnt(10, "bold"), bg_parent=COL_BG, style="ghost")
        self.settings_btn.grid(row=0, column=1, sticky="e", padx=(0, S(10)))
        self.account_pill = AccountPill(header, COL_BG, text="正在检查账号…", state="neutral")
        self.account_pill.grid(row=0, column=2, sticky="e")

        # ---- 主卡片 ----
        card = RoundedContainer(root, radius=22, fill=COL_CARD, outline=COL_BORDER,
                                padding=(30, 24), bg_parent=COL_BG, shadow=True)
        card.grid(row=1, column=0, sticky="nsew", padx=S(30), pady=(0, S(20)))
        self.card = card
        inner = card.inner
        self.inner = inner
        inner.bind("<Configure>", self._on_inner_configure)

        # 1. 视频链接
        row = tk.Frame(inner, bg=COL_CARD)
        row.pack(fill="x")
        tk.Label(row, text="视频 / 番剧链接", font=fnt(11, "bold"), fg=COL_TEXT, bg=COL_CARD).pack(side="left")
        tk.Label(row, text="支持普通视频、番剧 ep / ss、b23.tv 短链、BV 号 / av 号", font=fnt(9),
                 fg=COL_TEXT3, bg=COL_CARD).pack(side="right")

        link_row = tk.Frame(inner, bg=COL_CARD)
        link_row.pack(fill="x", pady=(S(8), 0))
        self.link_entry = RoundedEntry(
            link_row,
            placeholder="粘贴 B 站视频或番剧链接（如 /video/BV... 或 /bangumi/play/ep...）",
            height=46, radius=12, font=fnt(11), bg_parent=COL_CARD,
        )
        self.link_entry.pack(side="left", fill="x", expand=True)
        self.link_entry.bind_return(self._on_parse_click)
        self.parse_btn = RoundedButton(link_row, "解析链接", self._on_parse_click, width=112, height=46,
                                       radius=12, font=fnt(11, "bold"), bg_parent=COL_CARD)
        self.parse_btn.pack(side="left", padx=(S(10), 0))

        self.parse_msg = tk.Label(inner, text="", font=fnt(9), fg=COL_TEXT2, bg=COL_CARD, anchor="w")
        self.parse_msg.pack(fill="x", pady=(S(6), 0))

        tk.Frame(inner, bg=COL_DIVIDER, height=S(1)).pack(fill="x", pady=(S(8), S(12)))

        # 2. 视频信息
        self.info_frame = tk.Frame(inner, bg=COL_CARD)
        self.info_frame.pack(fill="x")
        self.title_label = tk.Label(
            self.info_frame, text="解析后在这里显示视频 / 番剧标题与信息", font=fnt(12),
            fg=COL_TEXT3, bg=COL_CARD, anchor="w", justify="left", wraplength=S(880),
        )
        self.title_label.pack(fill="x")
        self.meta_label = tk.Label(self.info_frame, text="", font=fnt(10), fg=COL_TEXT2,
                                   bg=COL_CARD, anchor="w")
        self.meta_label.pack(fill="x", pady=(S(4), 0))

        self.page_row = tk.Frame(self.info_frame, bg=COL_CARD)
        self.page_label = tk.Label(self.page_row, text="分P", font=fnt(10, "bold"), fg=COL_TEXT2, bg=COL_CARD)
        self.page_label.pack(side="left")
        self.page_dropdown = RoundedDropdown(self.page_row, [], self._on_page_changed, width=560,
                                             height=36, bg_parent=COL_CARD, font=fnt(10))
        self.page_dropdown.pack(side="left", padx=(S(10), 0))

        # 3. 下载画质
        qhead = tk.Frame(inner, bg=COL_CARD)
        qhead.pack(fill="x", pady=(S(14), 0))
        tk.Label(qhead, text="下载画质", font=fnt(11, "bold"), fg=COL_TEXT, bg=COL_CARD).pack(side="left")
        self.quality_note = tk.Label(qhead, text="解析链接后显示可选清晰度", font=fnt(9),
                                     fg=COL_TEXT3, bg=COL_CARD)
        self.quality_note.pack(side="right")
        self.chips_frame = tk.Frame(inner, bg=COL_CARD)
        self.chips_frame.pack(fill="x", pady=(S(8), 0))
        self.chips_placeholder = tk.Label(self.chips_frame, text="—", font=fnt(10),
                                          fg=COL_TEXT3, bg=COL_CARD)
        self.chips_placeholder.grid(row=0, column=0, sticky="w")

        # 4. 保存路径
        shead = tk.Frame(inner, bg=COL_CARD)
        shead.pack(fill="x", pady=(S(12), 0))
        tk.Label(shead, text="保存到", font=fnt(11, "bold"), fg=COL_TEXT, bg=COL_CARD).pack(side="left")
        tk.Label(shead, text="下载完成后文件保存在此文件夹", font=fnt(9), fg=COL_TEXT3,
                 bg=COL_CARD).pack(side="right")
        save_row = tk.Frame(inner, bg=COL_CARD)
        save_row.pack(fill="x", pady=(S(8), 0))
        self.path_entry = RoundedEntry(
            save_row, placeholder="选择保存文件夹", text=self.default_output, height=46,
            radius=12, font=fnt(10.5), bg_parent=COL_CARD,
        )
        self.path_entry.pack(side="left", fill="x", expand=True)
        self.browse_btn = RoundedButton(save_row, "选择文件夹", self._on_browse, width=118, height=46,
                                        radius=12, font=fnt(10.5, "bold"), bg_parent=COL_CARD, style="ghost")
        self.browse_btn.pack(side="left", padx=(S(10), 0))

        # 5. 操作按钮
        self.action_row = tk.Frame(inner, bg=COL_CARD)
        self.action_row.pack(fill="x", pady=(S(16), 0))
        self.download_btn = RoundedButton(self.action_row, "下载视频", self._on_download_click, width=240,
                                          height=50, radius=14, font=fnt(12, "bold"),
                                          bg_parent=COL_CARD, style="primary")
        self.download_btn.pack(side="left", fill="x", expand=True)
        self.cancel_btn = RoundedButton(self.action_row, "取消下载", self._on_cancel_click, width=104,
                                        height=50, radius=14, font=fnt(10.5, "bold"),
                                        bg_parent=COL_CARD, style="danger")

        # 6. 状态 / 进度面板
        self.status_panel = RoundedContainer(inner, height=100, radius=14, fill=COL_SOFT,
                                             outline=COL_SOFT, padding=(16, 12), bg_parent=COL_CARD)
        self.status_panel.pack(fill="x", pady=(S(14), 0))
        sf = self.status_panel.inner
        self.status_top = tk.Frame(sf, bg=COL_SOFT)
        self.status_top.pack(fill="x")
        self.status_label = tk.Label(self.status_top, text="等待解析", font=fnt(10.5, "bold"),
                                     fg=COL_TEXT, bg=COL_SOFT)
        self.status_label.pack(side="left")
        self.percent_label = tk.Label(self.status_top, text="", font=fnt(11, "bold"),
                                      fg=COL_ACCENT, bg=COL_SOFT)
        self.open_btn = RoundedButton(self.status_top, "打开文件夹", self._on_open_folder, width=96,
                                      height=30, radius=9, font=fnt(9.5, "bold"),
                                      bg_parent=COL_SOFT, style="ghost")
        self.progress_bar = ProgressBar(sf, height=8, bg_parent=COL_SOFT, track="#ECEFF3", fill=COL_ACCENT)
        self.progress_bar.pack(fill="x", pady=(S(9), 0))
        self.detail_label = tk.Label(sf, text="解析链接后在这里查看下载进度", font=fnt(9.5),
                                     fg=COL_TEXT2, bg=COL_SOFT, anchor="w", justify="left",
                                     wraplength=S(840))
        self.detail_label.pack(fill="x", pady=(S(6), 0))

    def _on_inner_configure(self, event):
        width = max(S(320), event.width - S(8))
        try:
            self.title_label.configure(wraplength=width)
            self.detail_label.configure(wraplength=width - S(36))
        except Exception:
            pass

    # ---------- 状态面板控制 ----------

    def _set_panel_bg(self, color):
        self.status_panel.set_fill(color, color)
        for wdg in (self.status_top, self.status_label, self.percent_label, self.detail_label, self.progress_bar):
            try:
                wdg.configure(bg=color)
            except Exception:
                pass
        self.progress_bar.set_bg(color)
        self.open_btn.set_bg(color)

    def _set_status_idle(self):
        self._set_panel_bg(COL_SOFT)
        self.percent_label.pack_forget()
        self.open_btn.pack_forget()
        self._show_progress_bar()
        self.progress_bar.set_fill(COL_ACCENT)
        self.progress_bar.set_value(0)
        self.status_label.configure(text="等待解析", fg=COL_TEXT)
        self.detail_label.configure(text="解析链接后在这里查看下载进度", fg=COL_TEXT2)
        self.percent_label.configure(text="")

    def _set_status_parsing(self, title="正在解析链接…", detail="正在获取视频信息与可用清晰度"):
        self._set_panel_bg(COL_SOFT)
        self.percent_label.pack_forget()
        self.open_btn.pack_forget()
        self.progress_bar.set_fill(COL_ACCENT)
        self.progress_bar.set_value(0.0)
        self._show_progress_bar()
        self.status_label.configure(text=title, fg=COL_TEXT)
        self.detail_label.configure(text=detail, fg=COL_TEXT2)

    def _set_status_ready(self):
        self._set_panel_bg(COL_SOFT)
        self.percent_label.pack_forget()
        self.open_btn.pack_forget()
        self.progress_bar.set_fill(COL_ACCENT)
        self.progress_bar.set_value(0.0)
        self._show_progress_bar()
        qname = b.quality_name(self.selected_quality) if self.selected_quality is not None else ""
        self.status_label.configure(text="已就绪，等待下载", fg=COL_TEXT)
        if self.parsed and self.parsed.get("kind") == "bangumi" and self.parsed.get("preview"):
            sec = self.parsed.get("preview_seconds") or 0
            self.detail_label.configure(
                text=f"已选择 {qname} · 试看片段 {b.fmt_duration(sec)}，点击「下载视频」开始", fg=COL_TEXT2
            )
        else:
            self.detail_label.configure(text=f"已选择 {qname}，点击「下载视频」开始", fg=COL_TEXT2)

    def _show_progress_bar(self):
        self.progress_bar.set_fill(COL_ACCENT)
        self.progress_bar.pack(fill="x", pady=(S(9), 0), before=self.detail_label)

    def _set_status_downloading(self, title="正在下载…", detail="正在连接 CDN…"):
        self._set_panel_bg(COL_SOFT)
        self.open_btn.pack_forget()
        self._show_progress_bar()
        self.progress_bar.set_value(0.0)
        self.status_label.configure(text=title, fg=COL_TEXT)
        if not self.percent_label.winfo_ismapped():
            self.percent_label.pack(side="right")
        self.percent_label.configure(text="0%", fg=COL_ACCENT)
        self.detail_label.configure(text=detail, fg=COL_TEXT2)

    def _set_status_merging(self, title="正在无损合并音视频…"):
        self._set_panel_bg(COL_SOFT)
        self.open_btn.pack_forget()
        self._show_progress_bar()
        self.progress_bar.set_value(1.0)
        self.status_label.configure(text=title, fg=COL_TEXT)
        if not self.percent_label.winfo_ismapped():
            self.percent_label.pack(side="right")
        self.percent_label.configure(text="100%", fg=COL_ACCENT)
        self.detail_label.configure(text="ffmpeg -c copy 正在封装 MP4，请稍候…", fg=COL_TEXT2)

    def _set_status_success(self, out_path, size, result):
        self._set_panel_bg(COL_SUCCESS_SOFT)
        self.percent_label.pack_forget()
        self.progress_bar.pack(fill="x", pady=(S(9), 0), before=self.detail_label)
        self.progress_bar.set_fill(COL_SUCCESS)
        self.progress_bar.set_value(1.0)
        self.status_label.configure(text="下载完成", fg=COL_SUCCESS_TEXT)
        name = os.path.basename(out_path)
        qname = result.get("quality_name") or ""
        extra = "  ·  试看片段" if result.get("is_preview") else ""
        self.detail_label.configure(text=f"{name}  ·  {b.fmt_size(size)}  ·  {qname}{extra}", fg="#05603A")
        if not self.open_btn.winfo_ismapped():
            self.open_btn.pack(side="right", padx=(S(8), 0))

    def _set_status_error(self, title, message):
        self._set_panel_bg(COL_ERROR_SOFT)
        self.percent_label.pack_forget()
        self.open_btn.pack_forget()
        self.progress_bar.pack_forget()
        self.status_label.configure(text=title, fg=COL_ERROR_TEXT)
        self.detail_label.configure(text=message, fg=COL_ERROR_TEXT)

    def _set_status_cancelled(self):
        self._set_status_ready()
        self.status_label.configure(text="已取消下载", fg=COL_TEXT)
        self.detail_label.configure(text="已保留临时文件，再次点击「下载视频」将从断点继续", fg=COL_TEXT2)

    # ---------- 控件启用状态 ----------

    def _apply_controls(self):
        st = self.state
        busy = st in ("parsing", "probing", "downloading", "merging")
        has_parsed = self.parsed is not None
        ready_to_download = has_parsed and st in ("ready", "done")

        self.link_entry.set_enabled(not busy)
        self.parse_btn.set_enabled(not busy)
        self.parse_btn.set_text("解析中…" if st in ("parsing", "probing") else "解析链接")
        self.browse_btn.set_enabled(not busy)
        self.path_entry.set_enabled(not busy)
        self.settings_btn.set_enabled(not busy)

        if st == "downloading":
            self.download_btn.set_text("下载中…")
        elif st == "merging":
            self.download_btn.set_text("合并中…")
        elif st == "done":
            self.download_btn.set_text("重新下载")
        else:
            self.download_btn.set_text("下载视频")
        self.download_btn.set_enabled(ready_to_download)

        if st in ("downloading", "merging"):
            if not self.cancel_btn.winfo_ismapped():
                self.cancel_btn.pack(side="left", padx=(S(10), 0))
            self.cancel_btn.set_enabled(st == "downloading")
            self.cancel_btn.set_text("取消下载" if st == "downloading" else "合并中")
        else:
            if self.cancel_btn.winfo_ismapped():
                self.cancel_btn.pack_forget()

        for chip in self.chips:
            chip.set_enabled(has_parsed and st in ("ready", "done"))
        item_count = 0
        if has_parsed:
            item_count = len(self.parsed["episodes"]) if self.parsed.get("kind") == "bangumi" else len(self.parsed["pages"])
        if has_parsed and item_count > 1:
            self.page_dropdown.set_enabled(not busy)
        else:
            self.page_dropdown.set_enabled(False)

    # ---------- 解析链接 ----------

    def _on_parse_click(self):
        if self.state in ("parsing", "probing", "downloading", "merging"):
            return
        raw = self.link_entry.get().strip()
        if not raw:
            self.parse_msg.configure(text="请先粘贴 B 站视频链接或 BV 号", fg=COL_ERROR_TEXT)
            self.link_entry.focus()
            return
        self.parsed = None
        self.selected_quality = None
        self._clear_chips()
        self.title_label.configure(text="正在解析视频信息…", font=fnt(12), fg=COL_TEXT3)
        self.meta_label.configure(text="")
        self.page_row.pack_forget()
        self.parse_msg.configure(text="正在解析链接，请稍候…", fg=COL_TEXT2)
        self.quality_note.configure(text="正在获取可用清晰度…", fg=COL_TEXT3)
        self.state = "parsing"
        self._set_status_parsing()
        self._apply_controls()
        self.worker = threading.Thread(target=self._parse_worker, args=(raw,), daemon=True)
        self.worker.start()

    def _probe_options(self, resolver, cid):
        options = []
        dash, derr = resolver.fetch_dash(cid, 127, "auto")
        if dash:
            for q in dash.get("available_ids") or []:
                if q not in options:
                    options.append(q)
        h5, herr = resolver.fetch_html5(cid, 80)
        if h5 and h5.get("quality_id") not in options:
            options.append(h5["quality_id"])
        if not options:
            raise b.BiliError(derr or herr or "未获取到可用清晰度")
        options.sort(reverse=True)
        return options

    def _parse_worker(self, raw):
        try:
            http = b.HttpClient(self.cookie, b.UA_DEFAULT, timeout=15)
            target, page_from = b.parse_target(raw, http)
            if b.is_bangumi_target(target):
                season = b.fetch_pgc_season(http, target)
                episodes = b.pgc_episodes(season)
                if not episodes:
                    raise b.BiliError("该番剧没有可下载的剧集")
                # 主剧集按集数升序排前面，预告/花絮排后面，方便在长列表里选集
                episodes = sorted(
                    episodes,
                    key=lambda e: (
                        1 if e.get("badge") == "预告" else 0,
                        int(e["title"]) if str(e.get("title") or "").isdigit() else 999999,
                        e.get("ep_id") or 0,
                    ),
                )
                idx = 0
                if target.get("ep_id"):
                    found = next((i for i, e in enumerate(episodes) if str(e["ep_id"]) == str(target["ep_id"])), None)
                    if found is None:
                        raise b.BiliError("未在番剧剧集列表中找到该 ep")
                    idx = found
                resolver = b.Resolver(http, target)
                ep = episodes[idx]
                options, first, info = resolver.probe_pgc(ep, "auto")
                try:
                    auth_label = resolver.auth_label()
                except Exception:
                    auth_label = "游客（未提供 Cookie）" if not self.cookie else "Cookie 无效/未登录（按游客画质下载）"
                preview = bool(first.get("is_preview") or info.get("preview"))
                preview_sec = self._preview_seconds_from_result(first) if preview else 0
                payload = {
                    "kind": "bangumi", "raw": raw, "target": target, "season": season,
                    "episodes": episodes, "page_index": idx, "options": options,
                    "auth_label": auth_label, "preview": preview, "preview_seconds": preview_sec,
                }
                self.events.put(("parse_ok", payload))
                return
            view = b.fetch_view(http, target)
            if view.get("bvid"):
                target["bvid"] = view["bvid"]
            pages = b.view_pages(view)
            if not pages:
                raise b.BiliError("未找到可用分P")
            idx = 0
            if page_from is not None and 1 <= page_from <= len(pages):
                idx = page_from - 1
            resolver = b.Resolver(http, target)
            options = self._probe_options(resolver, pages[idx]["cid"])
            try:
                auth_label = resolver.auth_label()
            except Exception:
                auth_label = "游客（未提供 Cookie）" if not self.cookie else "Cookie 无效/未登录（按游客画质下载）"
            payload = {
                "kind": "ugc", "raw": raw, "target": target, "view": view, "pages": pages,
                "page_index": idx, "options": options, "auth_label": auth_label,
            }
            self.events.put(("parse_ok", payload))
        except Exception as e:
            self.events.put(("parse_err", str(e)))

    def _preview_seconds_from_result(self, result):
        if not isinstance(result, dict):
            return 0
        pm = result.get("preview_ms") or 0
        if not pm:
            pm = sum((s.get("length") or 0) for s in (result.get("segments") or []))
        try:
            return max(0, int(pm) // 1000)
        except (TypeError, ValueError):
            return 0

    def _clear_chips(self):
        for ch in self.chips:
            try:
                ch.destroy()
            except Exception:
                pass
        self.chips = []
        for child in list(self.chips_frame.winfo_children()):
            if child is not self.chips_placeholder:
                try:
                    child.destroy()
                except Exception:
                    pass
        self.chips_placeholder.configure(text="—")
        if not self.chips_placeholder.winfo_ismapped():
            self.chips_placeholder.grid(row=0, column=0, sticky="w")

    def _build_chips(self, options, selected):
        for ch in self.chips:
            try:
                ch.destroy()
            except Exception:
                pass
        self.chips = []
        for child in list(self.chips_frame.winfo_children()):
            if child is self.chips_placeholder:
                child.grid_forget()
            else:
                child.destroy()
        for i, qid in enumerate(options):
            chip = QualityChip(
                self.chips_frame, quality_chip_label(qid), selected=(qid == selected),
                command=lambda q=qid: self._select_quality(q), bg_parent=COL_CARD, enabled=True,
            )
            chip.grid(row=i // 6, column=i % 6, sticky="w", padx=(0, S(8)), pady=(0, S(8)))
            self.chips.append(chip)

    def _update_bangumi_meta(self, ep):
        season = self.parsed["season"]
        episodes = self.parsed["episodes"]
        ep_line = f"第{ep['title']}话" + (f" {ep['long_title']}" if ep.get("long_title") else "")
        main_count = sum(1 for e in episodes if e.get("badge") != "预告")
        extra_count = len(episodes) - main_count
        count_text = f"共 {main_count} 集" + (f"（另有 {extra_count} 条预告）" if extra_count else "")
        parts = ["番剧", count_text, ep_line, f"时长 {b.fmt_duration(ep.get('duration'))}"]
        badge = ep.get("badge") or ""
        if badge:
            parts.append("大会员专享" if badge == "会员" else badge)
        self.meta_label.configure(text="  ·  ".join(parts))

    def _apply_bangumi_note(self, count, preview, preview_sec, logged):
        if preview:
            sec_text = b.fmt_duration(preview_sec) if preview_sec else "试看"
            self.quality_note.configure(text=f"共 {count} 档 · 仅试看 {sec_text}", fg=COL_WARN_TEXT)
            self.parse_msg.configure(
                text=f"提示：本集为大会员专享，当前仅能下载 {sec_text} 试看片段；免费集可完整下载（完整版需有效大会员）",
                fg=COL_WARN_TEXT,
            )
        else:
            self.quality_note.configure(
                text=f"共 {count} 档 · {'当前账号可用' if logged else '游客可用'}",
                fg=COL_TEXT2 if logged else COL_TEXT3,
            )
            self.parse_msg.configure(text="番剧解析成功，选择清晰度后点击「下载视频」", fg=COL_SUCCESS_TEXT)

    def _on_parse_ok(self, payload):
        self.parsed = payload
        self.selected_quality = payload["options"][0]
        self.state = "ready"
        self.last_output = None
        self._update_account(payload["auth_label"])
        _auth_text, auth_state = short_account_label(payload["auth_label"])
        options = payload["options"]
        idx = payload["page_index"]

        if payload.get("kind") == "bangumi":
            season = payload["season"]
            episodes = payload["episodes"]
            ep = episodes[idx]
            self.title_label.configure(text=season.get("title") or "(无标题)", font=fnt(15, "bold"), fg=COL_TEXT)
            self._update_bangumi_meta(ep)
            values = [
                f"第{e['title']}话" + (f"  ·  {e['long_title']}" if e.get("long_title") else "")
                + (f"  ·  {e['badge']}" if e.get("badge") else "")
                for e in episodes
            ]
            self.page_label.configure(text="选集")
            self.page_dropdown.set_values(values, idx)
            self.page_dropdown.set_enabled(True)
            if not self.page_row.winfo_ismapped():
                self.page_row.pack(fill="x", pady=(S(8), 0))
            self._build_chips(options, self.selected_quality)
            logged = payload["auth_label"].startswith("已登录")
            self._apply_bangumi_note(len(options), bool(payload.get("preview")),
                                     payload.get("preview_seconds") or 0, logged)
            self._set_status_ready()
            self._apply_controls()
            return

        view = payload["view"]
        pages = payload["pages"]
        self.title_label.configure(text=view.get("title") or "(无标题)", font=fnt(15, "bold"), fg=COL_TEXT)
        owner = (view.get("owner") or {}).get("name") or "未知 UP 主"
        bvid = view.get("bvid") or f"av{view.get('aid')}"
        meta_parts = [f"UP 主 {owner}", f"时长 {b.fmt_duration(view.get('duration'))}", bvid]
        if len(pages) > 1:
            meta_parts.append(f"共 {len(pages)} P")
        self.meta_label.configure(text="  ·  ".join(meta_parts))
        self.page_label.configure(text="分P")
        if len(pages) > 1:
            values = [f"P{p['page']}  ·  {p['part']}" for p in pages]
            self.page_dropdown.set_values(values, idx)
            self.page_dropdown.set_enabled(True)
            if not self.page_row.winfo_ismapped():
                self.page_row.pack(fill="x", pady=(S(8), 0))
        else:
            self.page_row.pack_forget()

        self._build_chips(options, self.selected_quality)
        logged = payload["auth_label"].startswith("已登录")
        if auth_state == "warn":
            note = f"共 {len(options)} 档 · Cookie 已失效，按游客清晰度显示"
        elif logged:
            note = f"共 {len(options)} 档 · 当前账号可用"
        else:
            note = f"共 {len(options)} 档 · 游客可用"
        self.quality_note.configure(text=note, fg=COL_TEXT2 if logged else COL_TEXT3)
        self.parse_msg.configure(text="解析成功，选择画质后点击「下载视频」", fg=COL_SUCCESS_TEXT)
        self._set_status_ready()
        self._apply_controls()

    def _on_parse_err(self, message):
        self.parsed = None
        self.selected_quality = None
        self.state = "idle"
        self._clear_chips()
        self.title_label.configure(text="解析失败，请检查链接后重试", font=fnt(12), fg=COL_TEXT3)
        self.meta_label.configure(text="")
        self.page_row.pack_forget()
        self.parse_msg.configure(text=f"解析失败：{message}", fg=COL_ERROR_TEXT)
        self.quality_note.configure(text="暂无可选清晰度", fg=COL_TEXT3)
        self._set_status_error("解析失败", message)
        self._apply_controls()

    # ---------- 切换分P ----------

    def _on_page_changed(self, idx):
        if not self.parsed or self.state not in ("ready", "done"):
            return
        if idx == self.parsed["page_index"]:
            return
        self.state = "probing"
        self._apply_controls()
        is_bg = self.parsed.get("kind") == "bangumi"
        unit = "剧集" if is_bg else "分P"
        self.parse_msg.configure(text=f"正在切换{unit}并重新获取画质…", fg=COL_TEXT2)
        self.quality_note.configure(text="正在获取可用清晰度…", fg=COL_TEXT3)
        self._set_status_parsing(f"正在切换{unit}…", f"正在获取该{unit}的可下载清晰度")
        self.worker = threading.Thread(target=self._page_probe_worker, args=(idx,), daemon=True)
        self.worker.start()

    def _page_probe_worker(self, idx):
        try:
            parsed = self.parsed
            http = b.HttpClient(self.cookie, b.UA_DEFAULT, timeout=15)
            resolver = b.Resolver(http, parsed["target"])
            if parsed.get("kind") == "bangumi":
                ep = parsed["episodes"][idx]
                options, first, info = resolver.probe_pgc(ep, "auto")
                try:
                    auth_label = resolver.auth_label()
                except Exception:
                    auth_label = parsed.get("auth_label") or ""
                preview = bool(first.get("is_preview") or info.get("preview"))
                preview_sec = self._preview_seconds_from_result(first) if preview else 0
                self.events.put(("page_ok", {
                    "page_index": idx, "options": options, "auth_label": auth_label,
                    "preview": preview, "preview_seconds": preview_sec,
                }))
                return
            pg = parsed["pages"][idx]
            options = self._probe_options(resolver, pg["cid"])
            try:
                auth_label = resolver.auth_label()
            except Exception:
                auth_label = parsed.get("auth_label") or ""
            self.events.put(("page_ok", {"page_index": idx, "options": options, "auth_label": auth_label}))
        except Exception as e:
            self.events.put(("page_err", {"index": idx, "message": str(e)}))

    def _on_page_ok(self, payload):
        if not self.parsed:
            return
        self.parsed["page_index"] = payload["page_index"]
        self.parsed["options"] = payload["options"]
        self.parsed["auth_label"] = payload.get("auth_label") or self.parsed.get("auth_label") or ""
        self.selected_quality = payload["options"][0]
        self.state = "ready"
        self._update_account(self.parsed["auth_label"])
        logged = self.parsed["auth_label"].startswith("已登录")
        self._build_chips(payload["options"], self.selected_quality)
        if self.parsed.get("kind") == "bangumi":
            idx = payload["page_index"]
            ep = self.parsed["episodes"][idx]
            preview = bool(payload.get("preview"))
            preview_sec = payload.get("preview_seconds") or 0
            self.parsed["preview"] = preview
            self.parsed["preview_seconds"] = preview_sec
            self.page_dropdown.set_index(idx)
            self._update_bangumi_meta(ep)
            self._apply_bangumi_note(len(payload["options"]), preview, preview_sec, logged)
        else:
            self.quality_note.configure(
                text=f"共 {len(payload['options'])} 档 · {'当前账号可用' if logged else '游客可用'}",
                fg=COL_TEXT2 if logged else COL_TEXT3,
            )
            self.parse_msg.configure(text="已切换分P，选择画质后点击「下载视频」", fg=COL_SUCCESS_TEXT)
        self._set_status_ready()
        self._apply_controls()

    def _on_page_err(self, payload):
        if not self.parsed:
            return
        prev = self.parsed["page_index"]
        self.page_dropdown.set_index(prev)
        self.state = "ready"
        unit = "剧集" if self.parsed.get("kind") == "bangumi" else "分P"
        self.parse_msg.configure(text=f"切换{unit}失败：{payload['message']}", fg=COL_ERROR_TEXT)
        self.quality_note.configure(text=f"共 {len(self.parsed['options'])} 档", fg=COL_TEXT2)
        self._set_status_ready()
        self._apply_controls()

    # ---------- 选择文件夹 ----------

    def _on_browse(self):
        if self.state in ("parsing", "probing", "downloading", "merging"):
            return
        current = self.path_entry.get().strip() or self.base_dir
        initial = current if os.path.isdir(current) else self.base_dir
        chosen = filedialog.askdirectory(parent=self.root, initialdir=initial, title="选择视频保存文件夹")
        if chosen:
            self.path_entry.set(os.path.normpath(chosen))

    def _on_open_folder(self):
        folder = os.path.dirname(self.last_output) if self.last_output else self.path_entry.get().strip()
        if folder and os.path.isdir(folder):
            try:
                os.startfile(folder)
            except Exception as e:
                self.detail_label.configure(text=f"无法打开文件夹：{e}", fg=COL_ERROR_TEXT)

    # ---------- 画质选择 ----------

    def _select_quality(self, qid):
        if not self.parsed or self.state not in ("ready", "done"):
            return
        self.selected_quality = qid
        for chip_qid, chip in zip(self.parsed["options"], self.chips):
            chip.set_selected(chip_qid == qid)
        if self.state == "done":
            self.state = "ready"
            self._apply_controls()
            self.parse_msg.configure(text="已切换画质，点击「下载视频」开始新任务", fg=COL_TEXT2)
        self._set_status_ready()

    # ---------- 开始 / 取消下载 ----------

    def _on_download_click(self):
        if not self.parsed or self.state not in ("ready", "done"):
            return
        raw_path = self.path_entry.get().strip()
        if not raw_path:
            self._set_status_error("无法下载", "请先选择保存文件夹")
            return
        try:
            output_dir = os.path.abspath(os.path.expanduser(raw_path))
            os.makedirs(output_dir, exist_ok=True)
        except OSError as e:
            self._set_status_error("无法下载", f"无法创建保存文件夹：{e}")
            return
        self.path_entry.set(output_dir)

        parsed = self.parsed
        idx = parsed["page_index"]
        if parsed.get("kind") == "bangumi":
            pg = parsed["episodes"][idx]
            out_name = b.output_bangumi_filename(parsed["season"], pg, preview=bool(parsed.get("preview")))
        else:
            pg = parsed["pages"][idx]
            out_name = b.output_filename(parsed["view"], pg, len(parsed["pages"]))
        out_path = os.path.join(output_dir, out_name)
        if os.path.exists(out_path):
            ok = messagebox.askyesno(
                "文件已存在",
                f"目标文件已存在：\n{out_name}\n\n是否覆盖并重新下载？",
                parent=self.root,
            )
            if not ok:
                return

        self.cancel_event = threading.Event()
        self.state = "downloading"
        self._set_status_downloading("正在准备下载…", "正在解析所选画质…")
        self._apply_controls()
        qid = self.selected_quality
        self.worker = threading.Thread(
            target=self._download_worker, args=(parsed, pg, output_dir, out_path, qid, self.cancel_event),
            daemon=True,
        )
        self.worker.start()

    def _on_cancel_click(self):
        if self.cancel_event is not None and self.state == "downloading":
            self.cancel_event.set()
            self.cancel_btn.set_enabled(False)
            self.cancel_btn.set_text("正在取消…")

    def _download_worker(self, parsed, pg, output_dir, out_path, qid, cancel_event):
        tmpdir = None
        try:
            http = b.HttpClient(self.cookie, b.UA_DEFAULT, timeout=20)
            resolver = b.Resolver(http, parsed["target"])
            if parsed.get("kind") == "bangumi":
                result = resolver.resolve_pgc_media(pg, qid, "auto")
                rid = f"ep{pg['ep_id']}"
            else:
                result, notes = resolver.resolve_media(pg["cid"], qid, "auto", "auto", bool(self.cookie))
                rid = f"{parsed['view'].get('bvid') or ('av' + str(parsed['view'].get('aid')))}_p{pg['page']}"
            actual_qid = result["quality_id"]
            if cancel_event.is_set():
                raise b.DownloadCancelled("已取消下载")

            ffmpeg = shutil.which("ffmpeg")
            if result["kind"] == "dash" and not ffmpeg:
                raise b.BiliError("所选清晰度需要 ffmpeg 合并音视频，但系统未找到 ffmpeg。请安装 ffmpeg 并加入 PATH 后重试。")
            tmpdir = os.path.join(output_dir, ".bili_dl_tmp", rid)
            os.makedirs(tmpdir, exist_ok=True)

            sink = GuiProgressSink(lambda snap: self.events.put(("progress", snap)))
            if result["kind"] == "dash":
                self.events.put(("status", ("downloading", "正在下载视频与音频…")))
                vpath, apath = b.download_dash_streams(http, result, tmpdir, sink,
                                                       cancel_event=cancel_event)
                if cancel_event.is_set():
                    raise b.DownloadCancelled("已取消下载")
                self.events.put(("status", ("merging", "正在无损合并音视频…")))
                merged = os.path.join(tmpdir, "merged.mp4")
                b.merge_dash(ffmpeg, vpath, apath, merged)
                if cancel_event.is_set():
                    raise b.DownloadCancelled("已取消下载")
                if not os.path.exists(merged) or os.path.getsize(merged) <= 0:
                    raise b.BiliError("ffmpeg 未生成有效输出文件")
                os.replace(merged, out_path)
            else:
                self.events.put(("status", ("downloading", "正在下载视频…")))
                paths = b.download_progressive(http, result, tmpdir, sink, cancel_event=cancel_event)
                if cancel_event.is_set():
                    raise b.DownloadCancelled("已取消下载")
                if len(paths) == 1:
                    os.replace(paths[0], out_path)
                else:
                    if not ffmpeg:
                        raise b.BiliError("该视频为多段直链，需要 ffmpeg 合并；请安装 ffmpeg 并加入 PATH 后重试。")
                    self.events.put(("status", ("merging", f"正在合并 {len(paths)} 段视频…")))
                    merged = os.path.join(tmpdir, "merged.mp4")
                    b.concat_segments(ffmpeg, paths, tmpdir, merged)
                    if not os.path.exists(merged) or os.path.getsize(merged) <= 0:
                        raise b.BiliError("ffmpeg 未生成有效输出文件")
                    os.replace(merged, out_path)

            if not os.path.exists(out_path) or os.path.getsize(out_path) <= 0:
                raise b.BiliError("输出文件不存在或为空")
            size = os.path.getsize(out_path)
            self.events.put(("done", {
                "out_path": out_path, "size": size, "result": result, "page": pg.get("page"),
                "actual_qid": actual_qid,
            }))
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)
                try:
                    os.rmdir(os.path.dirname(tmpdir))
                except OSError:
                    pass
        except Exception as e:
            if cancel_event.is_set() or isinstance(e, b.DownloadCancelled):
                self.events.put(("cancelled", str(e)))
            else:
                self.events.put(("error", str(e)))
            # 失败/取消时保留 .part 与临时文件，便于下次断点续传

    # ---------- 下载事件 ----------

    def _on_progress(self, snap):
        if self.state != "downloading":
            return
        total = snap.get("total")
        done = snap.get("done") or 0
        frac = (done / total) if total else 0.0
        self.progress_bar.set_value(frac)
        items = snap.get("items") or []
        two = len(items) > 1
        title = "正在下载视频与音频…" if two else "正在下载视频…"
        self.status_label.configure(text=title, fg=COL_TEXT)
        if not self.percent_label.winfo_ismapped():
            self.percent_label.pack(side="right")
        self.percent_label.configure(text=(f"{int(frac * 100)}%" if total else "…"), fg=COL_ACCENT)
        parts = []
        if total:
            parts.append(f"{b.fmt_size(done)} / {b.fmt_size(total)}")
        else:
            parts.append(f"已下载 {b.fmt_size(done)}")
        speed = snap.get("speed") or 0
        if speed > 1:
            parts.append(f"{b.fmt_size(speed)}/s")
        eta = snap.get("eta")
        if eta is not None and frac < 1.0:
            parts.append(f"剩余 {b.fmt_eta(eta)}")
        detail = " · ".join(parts)
        if two:
            sub = " · ".join(
                f"{it['label']} {it['pct']:.0f}%" if it.get("pct") is not None else it["label"] for it in items
            )
            detail = f"{sub}   |   {detail}"
        self.detail_label.configure(text=detail, fg=COL_TEXT2)

    def _on_status_event(self, payload):
        kind, title = payload
        if kind == "downloading":
            if self.state == "downloading":
                self.status_label.configure(text=title, fg=COL_TEXT)
        elif kind == "merging":
            if self.state in ("downloading", "merging"):
                self.state = "merging"
                self._set_status_merging(title)
                self._apply_controls()

    def _on_done(self, payload):
        self.last_output = payload["out_path"]
        self.state = "done"
        self._set_status_success(payload["out_path"], payload["size"], payload["result"])
        if payload["result"].get("is_preview"):
            self.parse_msg.configure(text="试看片段下载完成（完整版需有效大会员）；可继续解析下一个链接", fg=COL_WARN_TEXT)
        else:
            self.parse_msg.configure(text="下载完成，可继续解析下一个链接", fg=COL_SUCCESS_TEXT)
        self._apply_controls()

    def _on_download_error(self, message):
        self.state = "ready" if self.parsed else "idle"
        self._set_status_error("下载失败", message)
        self._apply_controls()

    def _on_cancelled(self, _message=None):
        self.state = "ready" if self.parsed else "idle"
        if self.parsed:
            self._set_status_cancelled()
        else:
            self._set_status_idle()
        self._apply_controls()

    # ---------- 关闭 ----------

    def _on_close(self):
        self._closing = True
        if self.cancel_event is not None:
            self.cancel_event.set()
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except Exception:
                pass
        try:
            self.root.destroy()
        except Exception:
            pass


def run_smoke_test(out_path):
    """无界面自检：验证打包后的网络、Cookie、清晰度解析链路，结果写入 JSON 文件。"""
    import json
    result = {"ok": False}
    try:
        cookie_path = os.path.join(app_dir(), "cookie.txt")
        args = SimpleNamespace(
            cookie=None,
            cookie_file=cookie_path if os.path.isfile(cookie_path) else None,
            sessdata=None,
        )
        cookie = b.load_cookie(args)
        http = b.HttpClient(cookie, b.UA_DEFAULT, timeout=15)
        target, _ = b.parse_target("BV1E5UTzoEoC", http)
        view = b.fetch_view(http, target)
        if view.get("bvid"):
            target["bvid"] = view["bvid"]
        pg = b.view_pages(view)[0]
        resolver = b.Resolver(http, target)
        dash, derr = resolver.fetch_dash(pg["cid"], 127, "auto")
        h5, herr = resolver.fetch_html5(pg["cid"], 80)
        result = {
            "ok": bool(dash or h5),
            "title": view.get("title"),
            "auth": resolver.auth_label(),
            "dash_ids": (dash or {}).get("available_ids"),
            "html5_quality": (h5 or {}).get("quality_id"),
            "dash_error": derr,
            "html5_error": herr,
            "cookie_loaded": bool(cookie),
        }
        try:
            s_free = b.fetch_pgc_season(http, {"ep_id": "733316"})
            eps_free = b.pgc_episodes(s_free)
            free_res, free_err = resolver.fetch_pgc_playurl(eps_free[0]["ep_id"], eps_free[0]["cid"], 80, "auto")
            s_vip = b.fetch_pgc_season(http, {"ep_id": "3854828"})
            eps_vip = b.pgc_episodes(s_vip)
            ep_vip = next(e for e in eps_vip if str(e["ep_id"]) == "3854828")
            prev_res, prev_err = resolver.fetch_pgc_playurl(ep_vip["ep_id"], ep_vip["cid"], 80, "auto")
            result["bangumi_free"] = {
                "season": s_free.get("title"), "ok": bool(free_res), "err": free_err,
                "kind": free_res.get("kind") if free_res else None,
                "is_preview": free_res.get("is_preview") if free_res else None,
                "available_ids": free_res.get("available_ids") if free_res else None,
            }
            result["bangumi_vip_preview"] = {
                "season": s_vip.get("title"), "ok": bool(prev_res), "err": prev_err,
                "kind": prev_res.get("kind") if prev_res else None,
                "is_preview": prev_res.get("is_preview") if prev_res else None,
                "quality": prev_res.get("quality_id") if prev_res else None,
                "preview_ms": prev_res.get("preview_ms") if prev_res else None,
            }
        except Exception as e:
            result["bangumi_check_error"] = repr(e)
    except Exception as e:
        result = {"ok": False, "error": repr(e)}
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return 0 if result.get("ok") else 1


def main():
    global _SCALE, FONT_FAMILY
    if len(sys.argv) >= 3 and sys.argv[1] == "--smoke-test":
        sys.exit(run_smoke_test(sys.argv[2]))
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    root = tk.Tk()
    try:
        dpi = root.winfo_fpixels("1i")
        _SCALE = max(1.0, min(2.0, dpi / 96.0))
    except Exception:
        _SCALE = 1.0
    try:
        families = set(tkfont.families(root))
        for cand in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "PingFang SC", "Arial"):
            if cand in families:
                FONT_FAMILY = cand
                break
    except Exception:
        pass
    root.tk.call("tk", "scaling", max(1.0, 96.0 * _SCALE / 72.0))
    app = BiliDlApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
