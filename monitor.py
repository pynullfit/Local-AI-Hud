#!/usr/bin/env python3
"""
Main entry point for the Local AI Monitor application.
"""

import sys
import os
import tkinter as tk

# Ensure the script directory is in sys.path so double-clicking or running from any cwd works
script_dir = os.path.dirname(os.path.abspath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)

from ui import MonitorHUD

def main():
    """Main entry point for the monitor application."""
    root = tk.Tk()
    app = MonitorHUD(root)
    root.mainloop()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Monitor interrupted by user.")
        sys.exit(0)