"""Sphinx configuration for the agrein skill plugin."""

import json
from pathlib import Path

project = "agrein"
author = "agrein contributors"
copyright = "2026, agrein contributors"
# The plugin version lives only in the manifests; scripts/check-plugins.py fails if they disagree.
release = json.loads(
    (Path(__file__).resolve().parents[1] / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
)["version"]
extensions = ["myst_parser"]
html_theme = "furo"
exclude_patterns = ["_build"]
nitpicky = True


def setup(app):
    from pygments.lexers.special import TextLexer

    # Keep the Mermaid source visible in the HTML documentation.
    app.add_lexer("mermaid", TextLexer)
