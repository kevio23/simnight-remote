"""Entry point for SimNightAutoStart.exe (PyInstaller), the helper that opens the app with iRacing."""
import sys

from simnight.autostart import helper_main

if __name__ == "__main__":
    sys.exit(helper_main())
