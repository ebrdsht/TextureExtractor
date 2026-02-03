"""
TextureExtractor - simple Tkinter app to extract textures from .jar files

Run: python src/app.py
"""

import os
import threading
import zipfile
import webbrowser
import sys
import ctypes
from ctypes import wintypes
import tempfile
import atexit
from pathlib import Path
import re
import json


from tkinter import Tk, StringVar, ttk, messagebox, filedialog, BOTH, LEFT, RIGHT, END
import tkinter as tk
from tkinter import font as tkfont

# Optional tkinterdnd2 support (safer than raw Win32 hooks). If available we will prefer it.
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    BaseTk = TkinterDnD.Tk
    _HAVE_TKDND = True
    _DND_TYPE = DND_FILES
except Exception:
    BaseTk = tk.Tk
    _HAVE_TKDND = False
    _DND_TYPE = None


class _Tooltip:
    """A very small tooltip used to show the full output path on hover."""
    def __init__(self, widget, text_func):
        self.widget = widget
        self._text_func = text_func
        self._tip = None
        widget.bind('<Enter>', self._show)
        widget.bind('<Leave>', self._hide)

    def _show(self, event=None):
        text = self._text_func()
        if not text:
            return
        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        lbl = ttk.Label(self._tip, text=text, background='#ffffe0', relief='solid', borderwidth=1)
        lbl.pack(ipadx=4, ipady=2)
        self._tip.wm_geometry(f'+{x}+{y}')

    def _hide(self, event=None):
        if self._tip:
            try:
                self._tip.destroy()
            except Exception:
                pass
        self._tip = None

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}
DEFAULT_FOLDERS = ['textures/gui', 'textures/blocks', 'textures/items']


def resource_path(*parts):
    """Return a Path to a bundled resource (works when running from a PyInstaller bundle).

    When running from a bundle the base path is located in sys._MEIPASS; otherwise fallback
    to the source tree next to this file.
    """
    import sys
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base.joinpath(*parts)


class TextureExtractorApp(BaseTk):
    def __init__(self):
        super().__init__()
        self.title('TextureExtractor')
        self.geometry('800x500')


        # set window icon if available
        try:
            ico = resource_path('assets','app.ico')
            if ico.exists():
                # if PyInstaller placed a folder at assets/app.ico, find the actual file inside
                if ico.is_dir():
                    # look for .ico files inside, or a file named app.ico
                    candidate = None
                    for child in ico.iterdir():
                        if child.suffix.lower() == '.ico':
                            candidate = child
                            break
                    if candidate is None:
                        possible = ico / 'app.ico'
                        if possible.exists():
                            candidate = possible
                    if candidate is not None:
                        ico = candidate
                try:
                    # normal icon for the window
                    self.iconbitmap(str(ico))
                except Exception:
                    pass
                # also try to set a Tk PhotoImage icon (some Windows versions use this for taskbar)
                try:
                    from PIL import Image, ImageTk
                    try:
                        img = Image.open(str(ico))
                    except PermissionError:
                        # copy to temp with normal permissions and retry
                        tmp = Path(tempfile.gettempdir()) / 'texture_extractor_app.ico'
                        tmp.write_bytes(Path(ico).read_bytes())
                        img = Image.open(str(tmp))
                        ico_for_load = tmp
                    else:
                        ico_for_load = ico
                    self._tk_icon = ImageTk.PhotoImage(img)
                    try:
                        self.iconphoto(False, self._tk_icon)
                    except Exception:
                        pass
                except Exception:
                    pass
                # Try to set Win32 window icons directly (helps taskbar on some Windows versions)
                try:
                    if sys.platform == 'win32':
                        user32 = ctypes.windll.user32
                        LR_LOADFROMFILE = 0x00000010
                        IMAGE_ICON = 1
                        path_to_load = str(ico_for_load if 'ico_for_load' in locals() else ico)
                        hicon = user32.LoadImageW(None, path_to_load, IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
                        if hicon:
                            WM_SETICON = 0x0080
                            ICON_SMALL = 0
                            ICON_BIG = 1
                            hwnd = self.winfo_id()
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon)
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon)
                except Exception:
                    pass
        except Exception:
            pass

        self.jars = []  # list of dicts {path: Path, folder: str}
        self.output_dir = Path.cwd() / 'extracted_textures'
        self._busy = False

        # Load persisted preferences (silent if missing)
        self._prefs = self._load_prefs()
        # Session-only flag: if set during runtime (via dialog), suppress confirmations
        # for the remainder of this session. We do NOT persist this across restarts.
        self._session_suppress_confirm = False

        self._build_ui()

        # track temporary preview files so we can clean them up on exit
        self._temp_preview_files = []
        atexit.register(self._cleanup_temp_files)
        # ensure cleanup when the window is closed by the user
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # enable drag-and-drop
        if _HAVE_TKDND:
            try:
                self.drop_target_register(_DND_TYPE)
                self.dnd_bind('<<Drop>>', self._on_tk_drop)
            except Exception:
                pass
        else:
            # Keep the Win32 hook as a fallback only if explicitly requested via env
            if sys.platform == 'win32' and os.environ.get('USE_WIN32_DND') == '1':
                try:
                    self._enable_file_drop()
                except Exception:
                    pass

        # enforce a sensible minimum window size so buttons and labels are never collapsed
        try:
            # ensure widgets have computed sizes
            self.update_idletasks()
            preview_w = getattr(self, 'preview_btn', None).winfo_reqwidth() if getattr(self, 'preview_btn', None) else 0
            extract_w = getattr(self, 'extract_btn', None).winfo_reqwidth() if getattr(self, 'extract_btn', None) else 0
            # add padding and space for other UI elements
            min_w = max(640, preview_w + extract_w + 320)
            min_h = 360
            self.minsize(min_w, min_h)
        except Exception:
            try:
                self.minsize(640, 360)
            except Exception:
                pass

    def _build_ui(self):
        top_frame = ttk.Frame(self)
        top_frame.pack(fill='x', padx=8, pady=6)

        add_btn = ttk.Button(top_frame, text='Add .jar files', command=self.add_jars)
        add_btn.pack(side=LEFT, padx=4)

        remove_btn = ttk.Button(top_frame, text='Remove selected', command=self.remove_selected)
        remove_btn.pack(side=LEFT, padx=4)

        out_btn = ttk.Button(top_frame, text='Select output folder', command=self.select_output)
        out_btn.pack(side=LEFT, padx=4)

        self.out_label_var = StringVar(value=str(self.output_dir))
        self.out_label = ttk.Label(top_frame, textvariable=self.out_label_var, anchor='w', justify='left')
        # allow the label to expand and fill available space so we can ellipsize it
        self.out_label.pack(side=LEFT, padx=8, expand=True, fill='x')
        # tooltip to show full path on hover
        _Tooltip(self.out_label, lambda: str(self.output_dir))
        # ensure the label updates when the window resizes
        self.bind('<Configure>', lambda e: self.after(60, self._update_out_label_ellipsis))
        # ensure initial ellipsize after layout
        self.after(200, self._update_out_label_ellipsis)

        # Preview button: start disabled until jars are added and output folder exists
        self.preview_btn = ttk.Button(top_frame, text='Generate & Open Preview', command=self.generate_and_open_preview, state='disabled')
        self.preview_btn.config(width=28)
        self.preview_btn.pack(side=RIGHT, padx=4)

        # Treeview for jar list
        columns = ('jarname', 'folder')
        self.tree = ttk.Treeview(self, columns=columns, show='headings', selectmode='extended')
        self.tree.heading('jarname', text='Jar file')
        self.tree.heading('folder', text='Folder to extract (per-jar)')
        self.tree.column('jarname', width=520)
        self.tree.column('folder', width=220)
        self.tree.pack(fill=BOTH, expand=True, padx=8, pady=6)

        # Frame below tree for folder controls
        folder_frame = ttk.Frame(self)
        folder_frame.pack(fill='x', padx=8, pady=6)

        ttk.Label(folder_frame, text='Folder:').pack(side=LEFT)
        self.folder_var = StringVar()
        # Make the combobox editable so users can select a preset and then edit it inline
        self.folder_combo = ttk.Combobox(folder_frame, textvariable=self.folder_var, state='normal')
        # provide defaults; user can type to customize (e.g. select 'textures' then edit to 'textures/custom')
        self.folder_combo['values'] = DEFAULT_FOLDERS
        self.folder_combo.current(0)
        self.folder_combo.pack(side=LEFT, padx=4)
        # allow user to edit the selected preset directly (e.g. select 'textures' then type '/custom')
        _Tooltip(self.folder_combo, lambda: 'Select a preset or edit it directly (e.g. textures/custom)')

        apply_btn = ttk.Button(folder_frame, text='Apply to selected', command=self.apply_folder_to_selected)
        apply_btn.pack(side=LEFT, padx=6)

        apply_all_btn = ttk.Button(folder_frame, text='Apply to all', command=self.apply_folder_to_all)
        apply_all_btn.pack(side=LEFT, padx=6)

        # Extract button: disabled until jars and output folder are set
        self.extract_btn = ttk.Button(folder_frame, text='Extract files', command=self.start_extract, state='disabled')
        self.extract_btn.config(width=14)
        self.extract_btn.pack(side=RIGHT, padx=6)

        # Status bar and progress
        status_frame = ttk.Frame(self)
        status_frame.pack(fill='x', padx=8, pady=6)

        self.status_var = StringVar(value='Idle')
        status_label = ttk.Label(status_frame, textvariable=self.status_var)
        status_label.pack(side=LEFT)

        self.progress = ttk.Progressbar(status_frame, orient='horizontal', mode='determinate')
        self.progress.pack(side=RIGHT, fill='x', expand=True)

        # Bind selection
        self.tree.bind('<<TreeviewSelect>>', self.on_tree_select)

    def add_jars(self):
        paths = filedialog.askopenfilenames(title='Select jar files', filetypes=[('Java JAR/ZIP', '*.jar *.zip')])
        added = 0
        for p in paths:
            p_path = Path(p)
            if any(j['path'] == p_path for j in self.jars):
                continue
            self.jars.append({'path': p_path, 'folder': DEFAULT_FOLDERS[0]})
            self.tree.insert('', END, values=(p_path.name, DEFAULT_FOLDERS[0]))
            added += 1
        self.status_var.set(f'Added {added} file(s)')
        self._update_button_states()

    def remove_selected(self):
        for iid in list(self.tree.selection()):
            vals = self.tree.item(iid, 'values')
            jarname = vals[0]
            # remove first matching jar
            for i, j in enumerate(self.jars):
                if j['path'].name == jarname:
                    del self.jars[i]
                    break
            self.tree.delete(iid)
        self.status_var.set('Removed selected')
        self._update_button_states()

    def select_output(self):
        p = filedialog.askdirectory(title='Select output directory')
        if p:
            self.output_dir = Path(p)
            self.out_label_var.set(str(self.output_dir))
            self.status_var.set('Output folder set')
            self._update_button_states()
            # update label display now that output changed
            self._update_out_label_ellipsis()

    def on_tree_select(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        vals = self.tree.item(iid, 'values')
        folder = vals[1]
        # show the actual folder value directly in the combobox so it can be edited inline
        self.folder_combo.set(folder)

    def apply_folder_to_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo('Info', 'No JAR selected')
            return
        folder = self._get_folder_from_controls()
        # Warn if the folder is empty since that matches everything in the archive
        if folder == '':
            if not getattr(self, '_session_suppress_confirm', False):
                ok, dont_ask = self._confirm_with_checkbox('Confirm', 'Folder is empty and this will match all files in the archive. Continue?', 'suppress_empty_folder_confirm')
                if dont_ask:
                    # Session-only suppression; do NOT persist to disk
                    self._session_suppress_confirm = True
                if not ok:
                    return
        for iid in sel:
            vals = self.tree.item(iid, 'values')
            jarname = vals[0]
            for j in self.jars:
                if j['path'].name == jarname:
                    j['folder'] = folder
                    break
            self.tree.item(iid, values=(jarname, folder))
        self.status_var.set('Folder applied to selected')
        self._update_button_states()

    def apply_folder_to_all(self):
        folder = self._get_folder_from_controls()
        # Warn if the folder is empty since that matches everything in the archive
        if folder == '':
            if not getattr(self, '_session_suppress_confirm', False):
                ok, dont_ask = self._confirm_with_checkbox('Confirm', 'Folder is empty and this will match all files in the archive. Continue?', 'suppress_empty_folder_confirm')
                if dont_ask:
                    # Session-only suppression; do NOT persist to disk
                    self._session_suppress_confirm = True
                if not ok:
                    return
        for i, j in enumerate(self.jars):
            j['folder'] = folder
            # update tree
            iid = self.tree.get_children()[i]
            self.tree.item(iid, values=(j['path'].name, folder))
        self.status_var.set('Folder applied to all jars')
        self._update_button_states()

    def _get_folder_from_controls(self) -> str:
        # The combobox is editable so users can either pick a preset or type a custom path directly.
        v = self.folder_var.get().strip()
        # Normalize separators: accept backslashes and convert to forward slashes
        v = v.replace('\\', '/')
        # Collapse repeated slashes (e.g. 'textures//blocks' -> 'textures/blocks')
        v = re.sub(r'/+', '/', v)
        # strip leading/trailing slashes
        return v.strip('/')

    def start_extract(self):
        if not self.jars:
            messagebox.showinfo('Info', 'Add at least one .jar file')
            return
        if not self.output_dir:
            messagebox.showinfo('Info', 'Select an output directory')
            return
        # If any jar has an empty folder we warn because that will match everything in the archive
        if any(j['folder'].strip() == '' for j in self.jars):
            if not getattr(self, '_session_suppress_confirm', False):
                cont, dont_ask = self._confirm_with_checkbox('Confirm', 'Some JARs are configured with an empty folder which will match all files. Continue with extraction?', 'suppress_empty_folder_confirm')
                if dont_ask:
                    # Session-only suppression; do NOT persist to disk
                    self._session_suppress_confirm = True
                if not cont:
                    return
        t = threading.Thread(target=self._extract_worker, daemon=True)
        t.start()

    def _extract_worker(self):
        try:
            self._set_busy(True)
            total = len(self.jars)
            extracted_count = 0
            all_extracted_files = []
            for idx, j in enumerate(self.jars, start=1):
                jar_path = j['path']
                folder = j['folder']
                self.status_var.set(f'Extracting from {jar_path.name}...')
                self.progress['value'] = (idx - 1) / total * 100
                extracted = self.extract_from_jar(jar_path, folder, self.output_dir)
                all_extracted_files.extend(extracted)
                extracted_count += len(extracted)
            self.progress['value'] = 100
            self.status_var.set(f'Done: {extracted_count} file(s) extracted')
            messagebox.showinfo('Done', f'Extraction complete. Extracted {extracted_count} file(s).')
        except Exception as e:
            messagebox.showerror('Error', f'Error during extraction: {e}')
        finally:
            self._set_busy(False)
        # ensure buttons reflect initial state
        self._update_button_states()

    def _set_busy(self, busy: bool):
        # disable/enable top-level window controls
        self._busy = busy
        state = 'disabled' if busy else 'normal'
        for w in self.winfo_children():
            try:
                w_state = getattr(w, 'state', None)
                if w_state:
                    w.state([state])
            except Exception:
                pass
        # keep progress updated
        if not busy:
            self.progress['value'] = 0
        # update button enabled/disabled state
        self._update_button_states()

    def _update_button_states(self):
        """Enable or disable the Extract and Generate buttons based on current state.
        Buttons are enabled only when: not busy, at least one JAR added, and the output directory exists.
        """
        try:
            has_jars = len(self.jars) > 0
            output_ok = self.output_dir is not None and Path(self.output_dir).exists()
            enabled = (not self._busy) and has_jars and output_ok
            if enabled:
                try:
                    self.extract_btn.state(['!disabled'])
                except Exception:
                    self.extract_btn.config(state='normal')
                try:
                    self.preview_btn.state(['!disabled'])
                except Exception:
                    self.preview_btn.config(state='normal')
            else:
                try:
                    self.extract_btn.state(['disabled'])
                except Exception:
                    self.extract_btn.config(state='disabled')
                try:
                    self.preview_btn.state(['disabled'])
                except Exception:
                    self.preview_btn.config(state='disabled')
        except Exception:
            pass

    def extract_from_jar(self, jar_path: Path, folder: str, output_dir: Path):
        """Extract files from jar_path whose path contains folder. Preserve the full archive path (write files under OUTPUT_DIR/<archive_path>)."""
        extracted = []
        folder_clean = folder.strip('/')
        with zipfile.ZipFile(jar_path, 'r') as zf:
            for info in zf.infolist():
                name = info.filename.replace('\\', '/')
                if info.is_dir():
                    continue
                # if folder is empty, match everything; otherwise only proceed if folder is contained in the entry name
                if folder_clean != '':
                    if folder_clean not in name:
                        continue
                # ensure we don't write absolute or parent paths
                out_name = name.lstrip('/') if name.startswith('/') else name
                dest = output_dir / out_name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(dest, 'wb') as dst:
                    dst.write(src.read())
                extracted.append(dest)
        return extracted

    def generate_and_open_preview(self):
        # Generate a temporary preview HTML file and open it in the default browser.
        # The temp file is tracked and deleted when the app quits.
        if not self.output_dir.exists():
            messagebox.showinfo('Info', 'Output directory does not exist')
            return
        images = []
        for p in self.output_dir.rglob('*'):
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                images.append(p)
        if not images:
            messagebox.showinfo('No images', 'No image files found in the output directory')
            return
        index_path = self._generate_temp_index_html(images)
        uri = index_path.resolve().as_uri()
        webbrowser.open(uri)
        self.status_var.set(f'Opened preview: {index_path.name}')


    def _generate_index_html(self, images, output_dir: Path) -> Path:
        # Keep the original behavior for non-temp output files (not used by the temp preview).
        index_file = output_dir / 'textures_preview_index.html'
        # make sure button widths don't clip on small output dirs by expanding label widths
        try:
            self.preview_btn.config(width=28)
            self.extract_btn.config(width=14)
        except Exception:
            pass
        lines = [
            '<!doctype html>',
            '<html lang="en"><head><meta charset="utf-8"><title>Texture Preview</title>',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<style>img{max-width:200px;margin:4px;border:1px solid #ccc;} .card{display:inline-block;padding:6px;}</style>',
            '</head><body>',
            '<h1>Texture Preview</h1>',
            '<p>Files extracted under: {}</p>'.format(output_dir.as_posix()),
            '<div>'
        ]
        # group by parent directory for nicer layout
        images_sorted = sorted(images, key=lambda p: (p.parent.as_posix(), p.name))
        current_dir = None
        for p in images_sorted:
            rel = p.relative_to(output_dir)
            parent = p.parent.relative_to(output_dir)
            if current_dir != parent:
                if current_dir is not None:
                    lines.append('</div>')
                lines.append(f'<h2>{parent}</h2>')
                lines.append('<div>')
                current_dir = parent
            lines.append(f'<div class="card"><a href="{rel.as_posix()}" target="_blank"><img src="{rel.as_posix()}" alt="{p.name}"><br>{p.name}</a></div>')
        lines.append('</div></body></html>')
        index_file.write_text('\n'.join(lines), encoding='utf-8')
        return index_file

    def _generate_temp_index_html(self, images) -> Path:
        # Create an HTML temp file that uses absolute file:// URIs so the browser can open images
        fd, path = tempfile.mkstemp(suffix='.html', prefix='textures_preview_')
        os.close(fd)
        index_file = Path(path)
        # ensure the preview button remains fully readable while preview file exists
        try:
            self.preview_btn.config(width=28)
            self.extract_btn.config(width=14)
        except Exception:
            pass

        # Build the temp preview HTML based on the images list
        lines = [
            '<!doctype html>',
            '<html lang="en"><head><meta charset="utf-8"><title>Texture Preview</title>',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<style>img{max-width:200px;margin:4px;border:1px solid #ccc;} .card{display:inline-block;padding:6px;}</style>',
            '</head><body>',
            '<h1>Texture Preview</h1>',
            '<p>Files extracted under: {}</p>'.format(self.output_dir.as_posix()),
            '<div>'
        ]
        images_sorted = sorted(images, key=lambda p: (p.parent.as_posix(), p.name))
        current_dir = None
        for p in images_sorted:
            # use absolute file URIs so the temp file can be placed anywhere
            src = p.resolve().as_uri()
            parent = p.parent.relative_to(self.output_dir)
            if current_dir != parent:
                if current_dir is not None:
                    lines.append('</div>')
                lines.append(f'<h2>{parent}</h2>')
                lines.append('<div>')
                current_dir = parent
            lines.append(f'<div class="card"><a href="{src}" target="_blank"><img src="{src}" alt="{p.name}"><br>{p.name}</a></div>')
        lines.append('</div></body></html>')
        index_file.write_text('\n'.join(lines), encoding='utf-8')
        # track the temp file for cleanup
        self._temp_preview_files.append(index_file)
        return index_file

    def _update_out_label_ellipsis(self):
        """Ellipsize the output path to fit inside the label when window is narrow.
        It will show something like C:\\Us...\\end_folder when space is limited.
        """
        try:
            full = str(self.output_dir)
            if not full:
                self.out_label_var.set('')
                return
            # measure available width
            self.update_idletasks()
            avail = self.out_label.winfo_width()
            if avail <= 10:
                # nothing useful yet
                return
            f = tkfont.Font(font=self.out_label.cget('font'))
            if f.measure(full) <= avail:
                self.out_label_var.set(full)
                return
            # prefer to keep the end segment (basename)
            end = Path(full).name
            end_w = f.measure(end)
            sep_w = f.measure('...')
            # ensure we have at least enough space for '...end'
            if end_w + sep_w >= avail:
                # end is too large; truncate end from the left as needed
                # produce something like '...folder_tail'
                for i in range(len(end)):
                    candidate = '...' + end[-(len(end)-i):]
                    if f.measure(candidate) <= avail:
                        self.out_label_var.set(candidate)
                        return
                # fallback: show truncated start
                self.out_label_var.set('...' )
                return
            # find largest prefix we can keep from the start
            prefix = full
            # greedy reduce prefix length
            max_prefix_chars = max(1, int(len(full) * 0.5))
            for l in range(max_prefix_chars, 0, -1):
                candidate = full[:l] + '...' + end
                if f.measure(candidate) <= avail:
                    self.out_label_var.set(candidate)
                    return
            # last resort
            # show the last part only
            self.out_label_var.set('...' + end)
        except Exception:
            # on any error, display full path
            try:
                self.out_label_var.set(str(self.output_dir))
            except Exception:
                pass


    def _prefs_path(self) -> Path:
        # Store a simple JSON prefs file in the user's home directory
        try:
            home = Path.home()
            return home / '.texture_extractor_prefs.json'
        except Exception:
            return Path('texture_extractor_prefs.json')

    def _load_prefs(self) -> dict:
        p = self._prefs_path()
        if not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {}

    def _save_prefs(self):
        p = self._prefs_path()
        try:
            p.write_text(json.dumps(self._prefs, indent=2), encoding='utf-8')
        except Exception:
            pass

    def _on_pref_change(self, key: str, value):
        try:
            self._prefs[key] = value
            self._save_prefs()
        except Exception:
            pass

    def _confirm_with_checkbox(self, title: str, message: str, pref_key: str):
        """Show a modal confirmation dialog with a "Don't ask me again" checkbox.

        Returns (ok: bool, dont_ask: bool). This dialog does NOT persist the choice to disk;
        if the user checks "Don't ask me again" the caller should set a session-only flag
        (we do this elsewhere) so that the suppression only lasts for the current run.
        """
        try:
            dlg = tk.Toplevel(self)
            dlg.title(title)
            dlg.transient(self)
            dlg.resizable(False, False)
            dlg.grab_set()
            frm = ttk.Frame(dlg, padding=12)
            frm.pack(fill='both', expand=True)
            ttk.Label(frm, text=message, wraplength=420).pack(anchor='w')
            var = tk.BooleanVar(value=False)
            cb = ttk.Checkbutton(frm, text="Don't ask me again", variable=var)
            cb.pack(anchor='w', pady=(8, 0))
            btn_frame = ttk.Frame(frm)
            btn_frame.pack(fill='x', pady=(12, 0))
            result = {'ok': False}

            def on_yes():
                result['ok'] = True
                dlg.destroy()

            def on_no():
                result['ok'] = False
                dlg.destroy()

            yes = ttk.Button(btn_frame, text='Yes', command=on_yes)
            yes.pack(side=LEFT, padx=6)
            no = ttk.Button(btn_frame, text='No', command=on_no)
            no.pack(side=RIGHT, padx=6)

            # Center dialog over parent
            self.update_idletasks()
            x = self.winfo_rootx() + max(0, (self.winfo_width() // 2) - 220)
            y = self.winfo_rooty() + max(0, (self.winfo_height() // 2) - 60)
            dlg.geometry(f'+{x}+{y}')
            self.wait_window(dlg)
            return result['ok'], var.get()
        except Exception:
            # on error, fall back to simple yes/no
            ok = messagebox.askyesno(title, message)
            return ok, False

    def _cleanup_temp_files(self):
        for p in list(self._temp_preview_files):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        self._temp_preview_files.clear()

    def _enable_file_drop(self):
        """Enable native file drag-and-drop on Windows by handling WM_DROPFILES.
        Dropped file paths are passed to self.add_jars_from_paths.
        """
        if sys.platform != 'win32':
            return
        try:
            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            GWL_WNDPROC = -4
            WM_DROPFILES = 0x0233

            # Set prototypes for functions we call to avoid automatic c_int conversion
            shell32.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
            shell32.DragQueryFileW.restype = wintypes.UINT
            shell32.DragFinish.argtypes = (wintypes.HANDLE,)
            try:
                shell32.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)
                shell32.DragAcceptFiles.restype = None
            except Exception:
                # some platforms may not expose this prototype; ignore
                pass
            # CallWindowProcW prototype
            user32.CallWindowProcW.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)
            user32.CallWindowProcW.restype = ctypes.c_longlong

            hwnd = self.winfo_id()

            # Define the Window Proc callback. Use a 64-bit safe LRESULT type.
            WNDPROCTYPE = ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)

            # Store the previous window proc handle
            self._old_wndproc = ctypes.c_void_p()

            def _wnd_proc(hwnd_, msg, wparam, lparam):
                try:
                    if msg == WM_DROPFILES:
                        # Treat wparam as an HDROP handle
                        hdrop = ctypes.c_void_p(wparam)
                        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                        paths = []
                        # allocate a reasonably large buffer
                        buf_len = 4096
                        buf = ctypes.create_unicode_buffer(buf_len)
                        for i in range(int(count)):
                            shell32.DragQueryFileW(hdrop, i, buf, buf_len)
                            if buf.value:
                                paths.append(buf.value)
                        shell32.DragFinish(hdrop)
                        # Ensure we update the UI from the main thread
                        self.after(0, lambda p=paths: self.add_jars_from_paths(p))
                        return 0
                except Exception:
                    # swallow errors in callback to avoid spamming the console
                    return 0
                # Call the previous window proc for default handling
                try:
                    return user32.CallWindowProcW(self._old_wndproc, hwnd_, msg, wparam, lparam)
                except Exception:
                    return 0

            self._wnd_proc_func = WNDPROCTYPE(_wnd_proc)

            # Install the new window proc and save the old one
            SetWindowLongPtr = user32.SetWindowLongPtrW
            SetWindowLongPtr.restype = ctypes.c_void_p
            SetWindowLongPtr.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
            prev = SetWindowLongPtr(ctypes.c_void_p(hwnd), GWL_WNDPROC, ctypes.cast(self._wnd_proc_func, ctypes.c_void_p).value)
            self._old_wndproc = ctypes.c_void_p(prev)

            # Accept dropped files
            shell32.DragAcceptFiles(hwnd, True)
        except Exception:
            # fail silently if DnD is not available
            pass

    def _disable_file_drop(self):
        # restore previous wndproc and unregister drops (Win32 fallback)
        if sys.platform != 'win32':
            return
        try:
            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            GWL_WNDPROC = -4
            hwnd = self.winfo_id()
            if getattr(self, '_old_wndproc', None):
                SetWindowLongPtr = user32.SetWindowLongPtrW
                SetWindowLongPtr(ctypes.c_void_p(hwnd), GWL_WNDPROC, self._old_wndproc)
            try:
                shell32.DragAcceptFiles(hwnd, False)
            except Exception:
                pass
            # remove references
            self._wnd_proc_func = None
            self._old_wndproc = None
        except Exception:
            pass

    def add_jars_from_paths(self, paths):
        added = 0
        for p in paths:
            p_path = Path(p)
            if p_path.suffix.lower() not in ('.jar', '.zip'):
                continue
            if any(j['path'] == p_path for j in self.jars):
                continue
            self.jars.append({'path': p_path, 'folder': DEFAULT_FOLDERS[0]})
            self.tree.insert('', END, values=(p_path.name, DEFAULT_FOLDERS[0]))
            added += 1
        self.status_var.set(f'Added {added} file(s)')

    def _on_tk_drop(self, event):
        """Handle drop events from tkinterdnd2. The event.data string contains file paths
        separated by spaces and possibly enclosed in {} when paths contain spaces.
        """
        data = event.data
        # parse like: {C:/path/with spaces/file.jar} {C:/other.jar}
        paths = []
        cur = ''
        in_brace = False
        for ch in data:
            if ch == '{':
                in_brace = True
                cur = ''
            elif ch == '}':
                in_brace = False
                paths.append(cur)
                cur = ''
            elif ch == ' ' and not in_brace:
                if cur:
                    paths.append(cur)
                    cur = ''
            else:
                cur += ch
        if cur:
            paths.append(cur)
        self.add_jars_from_paths(paths)

    def _on_close(self):
        # clean up DnD and temp files, then destroy the window
        try:
            try:
                if _HAVE_TKDND:
                    # nothing to disable for tkinterdnd2
                    pass
                else:
                    self._disable_file_drop()
            except Exception:
                pass
            self._cleanup_temp_files()
        finally:
            self.destroy()


if __name__ == '__main__':
    app = TextureExtractorApp()
    app.mainloop()
