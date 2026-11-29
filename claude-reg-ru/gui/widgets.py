"""Небольшие переиспользуемые виджеты."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .theme import COLORS, FONTS


class Card(tk.Frame):
    def __init__(self, parent, title: str, description: str = "", **kwargs):
        super().__init__(
            parent,
            bg=COLORS["card"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            **kwargs,
        )
        inner = tk.Frame(self, bg=COLORS["card"])
        inner.pack(fill=tk.BOTH, expand=True, padx=22, pady=18)

        tk.Label(
            inner,
            text=title,
            font=FONTS["h1"],
            bg=COLORS["card"],
            fg=COLORS["text"],
            anchor="w",
        ).pack(fill=tk.X)
        if description:
            tk.Label(
                inner,
                text=description,
                font=FONTS["body"],
                bg=COLORS["card"],
                fg=COLORS["muted"],
                anchor="w",
                justify="left",
                wraplength=640,
            ).pack(fill=tk.X, pady=(4, 14))
        else:
            tk.Frame(inner, bg=COLORS["card"], height=10).pack(fill=tk.X)
        self.body = tk.Frame(inner, bg=COLORS["card"])
        self.body.pack(fill=tk.BOTH, expand=True)


def button(
    parent,
    text: str,
    command: Callable,
    style: str = "primary",
    **kwargs,
) -> tk.Button:
    palette = {
        "primary": (COLORS["primary"], "white", COLORS["primary_hover"]),
        "success": (COLORS["success"], "white", "#166534"),
        "warning": (COLORS["warning"], "white", "#92400e"),
        "danger": (COLORS["danger"], "white", "#991b1b"),
        "ghost": (COLORS["card"], COLORS["text"], COLORS["primary_soft"]),
    }
    bg, fg, hover = palette.get(style, palette["primary"])
    widget = tk.Button(
        parent,
        text=text,
        command=command,
        font=FONTS["button"],
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        relief="flat",
        bd=0,
        cursor="hand2",
        padx=14,
        pady=8,
        highlightthickness=1 if style == "ghost" else 0,
        highlightbackground=COLORS["border"],
        **kwargs,
    )
    widget.bind("<Enter>", lambda _e: widget.config(bg=hover))
    widget.bind("<Leave>", lambda _e: widget.config(bg=bg))
    return widget


def field(parent, label: str, variable, *, show: str = "", width: int | None = None):
    tk.Label(
        parent,
        text=label,
        font=FONTS["h2"],
        bg=COLORS["card"],
        fg=COLORS["text"],
        anchor="w",
    ).pack(fill=tk.X, pady=(8, 3))
    entry = tk.Entry(
        parent,
        textvariable=variable,
        font=FONTS["body"],
        bg=COLORS["input"],
        fg=COLORS["text"],
        relief="flat",
        highlightthickness=1,
        highlightbackground=COLORS["border"],
        highlightcolor=COLORS["primary"],
        show=show,
        width=width or 40,
    )
    entry.pack(fill=tk.X, ipady=7)
    return entry


def hint(parent, text: str) -> None:
    tk.Label(
        parent,
        text=text,
        font=FONTS["small"],
        bg=COLORS["card"],
        fg=COLORS["muted"],
        anchor="w",
        justify="left",
        wraplength=660,
    ).pack(fill=tk.X, pady=(4, 0))


def section_label(parent, text: str) -> None:
    tk.Label(
        parent,
        text=text,
        font=FONTS["h2"],
        bg=COLORS["card"],
        fg=COLORS["text"],
        anchor="w",
    ).pack(fill=tk.X, pady=(10, 4))


def styled_tree(parent, columns: tuple[str, ...], height: int = 10):
    style = ttk.Style()
    style.configure(
        "App.Treeview",
        font=FONTS["body"],
        rowheight=26,
        background=COLORS["card"],
        fieldbackground=COLORS["card"],
    )
    style.configure(
        "App.Treeview.Heading",
        font=FONTS["small"],
        background=COLORS["bg"],
        foreground=COLORS["muted"],
    )
    tree = ttk.Treeview(
        parent,
        columns=columns,
        show="headings",
        height=height,
        style="App.Treeview",
        selectmode="extended",
    )
    for column in columns:
        tree.heading(column, text=column)
        tree.column(column, width=120, minwidth=60)
    scroll = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scroll.pack(side=tk.RIGHT, fill=tk.Y)
    return tree


class ScrollFrame(tk.Frame):
    """Прокручиваемый контейнер для страниц."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent, bg=COLORS["bg"], **kwargs)
        self.canvas = tk.Canvas(self, bg=COLORS["bg"], highlightthickness=0)
        self.scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.inner = tk.Frame(self.canvas, bg=COLORS["bg"])
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.canvas.bind_all("<MouseWheel>", self._wheel, add="+")

    def _on_inner(self, _event=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas(self, event) -> None:
        self.canvas.itemconfigure(self.window, width=event.width)

    def _wheel(self, event) -> None:
        if event.widget.winfo_class() in ("Treeview", "Text", "TCombobox", "Listbox", "Spinbox"):
            return
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
