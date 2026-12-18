# ==============================================================================
# File: integration/desktop_defaults.py
# Role in project: Build-time/default server origin configuration for the
#                  AI Receipt desktop setup application.
# Responsibilities:
#   1. Expose the `SERVER` constant pointing to the default AI Receipt server
#      origin (`http://localhost:8000` for local development).
#   2. Serve as a single dedicated constant file that the Windows packaging
#      build script can rewrite to point distributed installers at a hosted URL.
# ==============================================================================
# Public server origin only. The Windows build script sets this for distribution.
# Define the default server origin URL used when the desktop setup app first opens.
SERVER='http://localhost:8000'

