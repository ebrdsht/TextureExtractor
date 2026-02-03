# TextureExtractor

<p align="center"><img src="src/assets/app.png" alt="TextureExtractor icon: paintbrush painting a grass block" width="300" style="display:block;margin:0 auto;"></p>

A small local desktop utility (Python + Tkinter) to extract textures from Minecraft mod `.jar` files for use in resource packs.

Features
- Run locally with a simple GUI.
- Select multiple `.jar` files.
- Choose a specific folder to extract with per-`.jar` support (e.g., `textures/gui`, `textures/blocks`, `textures/items`).
- The folder combobox is editable — pick a preset and edit it inline (for example, select `textures` then change to `textures/custom`).
- Extract and preserve archive paths to an output directory.
- Generate a local preview `index.html`.

Requirements
- Python 3.8+
- Uses only the Python standard library (Tkinter included with most Python installs)

Quick start
1. Create a virtual environment (optional):
   - Windows: `python -m venv venv` then `venv\Scripts\activate`
2. Run:
   ```
   python src/app.py
   ```

Windows distribution
- The Windows build is a **standalone executable** and does **not** require Python to be installed. Download the `.exe` and run it directly on Windows (x64).

- Download the latest Windows build:

  [Here](https://github.com/ebrdsht/TextureExtractor/tree/main/dist)

### How it works
- For each `.jar` selected, the app looks for archive entries whose path contains the folder string you choose (for example, `textures/gui`).
- When a file matches, the app preserves the full path inside the archive and writes it into, for example:

  `OUTPUT_DIR/assets/modid/textures/gui/widgets.png`

- The preview file `textures_preview_index.html` is generated at the root of the output folder and opened in your default browser via `file://`.

Notes
- Files are extracted preserving the full archive path under `OUTPUT_DIR/<archive_path>` (for example: `OUTPUT_DIR/assets/modid/textures/gui/widgets.png`).
- The preview file `textures_preview_index.html` is generated at the root of the output folder and opened in your default browser via `file://`.

License
MIT — see `LICENSE`.``


