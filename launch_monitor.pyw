#!/usr/bin/env pythonw
"""
Windowless launcher for the Local AI Monitor application.
This file can be double-clicked to start the monitor without a console window.
"""

import sys
import os

# Ensure the script directory is in sys.path so double-clicking or running from any cwd works
script_dir = os.path.dirname(os.path.abspath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)

# Import and run the main function from monitor.py
from monitor import main

if __name__ == "__main__":
    main()