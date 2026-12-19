import json
import os
from ctypes import windll

CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'config.json')
DEFAULT_CONFIG = {"x": None, "y": None, "topmost": True, "collapsed": False}

def load_config(path=CONFIG_PATH):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return {**DEFAULT_CONFIG, **json.load(f)}
    except (FileNotFoundError, json.JSONDecodeError):
        return DEFAULT_CONFIG.copy()

def save_config(data, path=CONFIG_PATH):
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception:
        # If write fails, we don't want to corrupt the config
        pass

def get_virtual_screen_bounds():
    try:
        left = windll.user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        top = windll.user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
        width = windll.user32.GetSystemMetrics(78) # SM_CXVIRTUALSCREEN
        height = windll.user32.GetSystemMetrics(79) # SM_CYVIRTUALSCREEN
        return (left, top, width, height)
    except Exception:
        # Fallback to common screen resolution
        return (0, 0, 1920, 1080)

def clamp_position(x, y, win_w, win_h, bounds=None):
    if bounds is None:
        bounds = get_virtual_screen_bounds()
    
    left, top, width, height = bounds
    
    # Clamp x and y to ensure window stays visible
    clamped_x = max(left, min(x, left + width - win_w))
    clamped_y = max(top, min(y, top + height - win_h))
    
    return (clamped_x, clamped_y)