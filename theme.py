"""
Dark technical theme for AI monitoring dashboard.
This module defines color palettes, fonts, layout constants, and UI components
for a dark-themed technical interface.
"""

import tkinter as tk
from typing import Optional


# Color palette based on "D · Mission Control" dark technical theme
COLORS = {
    # Backgrounds and surfaces
    'bg': "#0a1220",           # BG_DARK
    'titlebar': "#070d18",      # BG_TITLEBAR
    'surface': "#0e1a2c",      # BG_PANEL
    'panel': "#0e1a2c",        # BG_PANEL
    'card': "#13233a",         # BG_CARD
    'input': "#0b1626",        # BG_INPUT
    
    # Borders and accents
    'border': "#24384f",       # BORDER
    'border_accent': "#29b6f6", # ACCENT
    
    # Text colors
    'text_primary': "#d9e6f5",  # Primary text
    'text_secondary': "#8aa0ba", # Secondary text
    'text_muted': "#60758f",   # Muted text
    
    # Accent colors
    'accent': "#29b6f6",       # Main accent (blue)
    'accent_dim': "#1b8fc4",   # Dimmed accent
    'accent_alt': "#ffb300",   # Alternative accent (orange)
    
    # Status colors
    'ok': "#3ddc84",           # Green for OK status
    'warn': "#ffb300",         # Orange for warning
    'crit': "#ff5252",         # Red for critical
    
    # Resource tracking
    'track': "#0b1626",        # Track background for progress bars
    'vram_fill': "#29b6f6",    # VRAM fill color (blue)
    'ram_fill': "#3ddc84",     # RAM fill color (green)
    'gpu_fill': "#b14cff",     # GPU fill color (purple) - from Neon Technical ACCENT2
    
    # Temperature colors
    'temp_ok': "#3ddc84",      # Green for normal temp
    'temp_warn': "#ffb300",    # Orange for warning temp
    'temp_crit': "#ff5252",   # Red for critical temp
    
    # Network status
    'offline': "#60758f",       # Gray for offline
    'hover': "#1c2f4a"         # Hover effect
}


# Font definitions using Windows-friendly fonts
FONTS = {
    'title': ("Bahnschrift", 10, "bold"),
    'section': ("Bahnschrift", 8, "bold"),
    'label': ("Segoe UI", 8),
    'value': ("Consolas", 9, "bold"),
    'value_lg': ("Consolas", 11, "bold"),
    'mono': ("Consolas", 8),
    'mono_sm': ("Consolas", 7),
    'badge': ("Consolas", 7, "bold"),
    'button': ("Segoe UI", 9, "bold")
}


# Layout constants
LAYOUT = {
    'width': 340,
    'padding': 10,
    'gap': 6,
    'bar_height': 12,
    'header_height': 28,
    'border_width': 1
}


def color_for_ratio(ratio: float, warn_at: float = 0.70, crit_at: float = 0.90) -> str:
    """Return color based on ratio value."""
    if ratio >= crit_at:
        return COLORS['crit']
    elif ratio >= warn_at:
        return COLORS['warn']
    else:
        return COLORS['ok']


def color_for_temp(temp_c: float) -> str:
    """Return color based on temperature in Celsius (RTX 3060 thresholds)."""
    if temp_c >= 83:
        return COLORS['temp_crit']
    elif temp_c >= 70:
        return COLORS['temp_warn']
    else:
        return COLORS['temp_ok']


class CanvasProgressBar(tk.Canvas):
    """Crisp flat instrument-style canvas progress bar with tick marks and dynamic fill."""

    def __init__(
        self,
        parent: tk.Misc,
        width: int = 200,
        height: int = 12,
        fill_color: Optional[str] = None,
        track_color: Optional[str] = None,
        show_ticks: bool = True,
        **kwargs,
    ):
        self._track_color = track_color or COLORS['track']
        self._fill_color = fill_color or COLORS['accent']
        self._show_ticks = show_ticks
        self._ratio = 0.0
        self._text: Optional[str] = None
        self._width = max(0, int(width))
        self._height = max(0, int(height))

        super().__init__(
            parent,
            width=self._width,
            height=self._height,
            bg=self._track_color,
            highlightthickness=1,
            highlightbackground=COLORS['border'],
            bd=0,
            **kwargs,
        )
        self.bind("<Configure>", self._on_configure)
        self._redraw()

    def _on_configure(self, event):
        if event.width > 1 and event.height > 1:
            self._width = event.width
            self._height = event.height
            self._redraw()

    def _redraw(self):
        self.delete("all")
        w, h = self._width, self._height
        if w <= 0 or h <= 0:
            return
        self.create_rectangle(0, 0, w, h, fill=self._track_color, outline="")
        fill_w = int(round(w * self._ratio))
        if fill_w > 0:
            self.create_rectangle(0, 0, fill_w, h, fill=self._fill_color, outline="")
        if self._show_ticks and w >= 40:
            tick_color = COLORS['border']
            for frac in (0.25, 0.50, 0.75):
                x = int(round(w * frac))
                self.create_line(x, 0, x, h, fill=tick_color, width=1)
        if self._text:
            self.create_text(
                w // 2,
                h // 2,
                text=self._text,
                fill=COLORS['text_primary'],
                font=FONTS['mono_sm'],
            )

    def set_value(self, ratio: float, color: Optional[str] = None, text: Optional[str] = None):
        """Set progress bar value (clamped to 0.0..1.0) with optional color and overlay text."""
        self._ratio = max(0.0, min(1.0, float(ratio)))
        if color is not None:
            self._fill_color = color
        self._text = text
        self._redraw()


def draw_status_lamp(canvas: tk.Canvas, x: float, y: float, radius: float, color: str, tag: str = "lamp"):
    """Draw a crisp Mission Control status lamp circle on a canvas."""
    canvas.delete(tag)
    canvas.create_oval(
        x - radius,
        y - radius,
        x + radius,
        y + radius,
        fill=color,
        outline=COLORS['border'],
        width=1,
        tags=tag,
    )


def format_bytes_gb(num_bytes: float) -> str:
    """Format bytes as GB (or MB if < 1 GB)."""
    if num_bytes < 0:
        num_bytes = 0
    gb = num_bytes / (1024 ** 3)
    if gb >= 1:
        return f"{gb:.1f} GB"
    mb = num_bytes / (1024 ** 2)
    return f"{mb:.0f} MB"


def format_bytes_mib(num_bytes: float) -> str:
    """Format bytes as MiB."""
    if num_bytes < 0:
        num_bytes = 0
    mib = num_bytes / (1024 ** 2)
    return f"{mib:.0f} MiB"


# Test the module
if __name__ == "__main__":
    # Create a simple test window to demonstrate the theme
    root = tk.Tk()
    root.title("Theme Test")
    root.geometry("400x300")
    root.configure(bg=COLORS['bg'])
    
    # Test fonts
    title_label = tk.Label(root, text="Title", font=FONTS['title'], 
                          fg=COLORS['text_primary'], bg=COLORS['bg'])
    title_label.pack(pady=10)
    
    # Test progress bar
    canvas = tk.Canvas(root, width=200, height=20, bg=COLORS['surface'])
    canvas.pack(pady=10)
    
    progress_bar = CanvasProgressBar(canvas)
    progress_bar.set_value(0.65, text="65%")
    
    root.mainloop()