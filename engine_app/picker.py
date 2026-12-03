"""Native file and folder dialogs, opened in their own process.

A browser cannot give the page the real path of a chosen file, and the lead
files must be read where they sit instead of being copied through the page.
So the page asks the server, the server starts this module as a child, and
the chosen paths come back through a small temporary JSON file.

Run as ``python -m engine_app.picker --out FILE``; the dialog is plain tkinter
from the standard library, and it gets its own main thread because tkinter must
not be driven from an HTTP worker thread.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile


IMPORT_EXTENSIONS = ("csv", "tsv", "txt", "vcf", "vcard", "eml", "md", "json",
                     "html", "htm", "xml", "log")
TIMEOUT = 600
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PickerError(Exception):
    """The dialog could not be opened; the page shows the message."""


def available():
    return importlib.util.find_spec("tkinter") is not None


def _pattern(extensions):
    return " ".join("*." + str(ext).lstrip(".") for ext in extensions or IMPORT_EXTENSIONS)


def _dialog(out_path, title, extensions, multi=False, folder=False):
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    pattern = _pattern(extensions)
    paths = []
    try:
        if folder:
            chosen = filedialog.askdirectory(parent=root, title=title, mustexist=True)
            paths = [str(chosen)] if chosen else []
        elif multi:
            chosen = filedialog.askopenfilenames(
                parent=root, title=title,
                filetypes=[("Files the importer reads", pattern), ("All files", "*.*")])
            paths = [str(x) for x in (chosen or ())]
        else:
            chosen = filedialog.askopenfilename(
                parent=root, title=title,
                filetypes=[("Files the importer reads", pattern), ("All files", "*.*")])
            paths = [str(chosen)] if chosen else []
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"paths": paths}, fh, ensure_ascii=False)


def _command(out_path, title, extensions, multi, folder):
    cmd = [sys.executable, "-m", "engine_app.picker", "--out", out_path,
           "--title", title, "--extensions", ",".join(extensions or IMPORT_EXTENSIONS)]
    if multi:
        cmd.append("--multi")
    if folder:
        cmd.append("--folder")
    return cmd


def ask(title="Choose files", extensions=None, multi=False, folder=False):
    """Open the dialog from a request handler and return the chosen paths."""
    if not available():
        raise PickerError("This build has no file dialog (tkinter is missing). "
                          "Type the path instead.")
    handle, out_path = tempfile.mkstemp(prefix="ls_pick_", suffix=".json")
    os.close(handle)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            _command(out_path, title, extensions, multi, folder),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT, creationflags=flags, env=env, cwd=ROOT)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            raise PickerError("The file dialog failed: %s" %
                              (detail[-1] if detail else "exit code %d" % result.returncode))
        with open(out_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except subprocess.TimeoutExpired:
        raise PickerError("The file dialog was left open for too long.")
    except (OSError, ValueError) as exc:
        raise PickerError("The file dialog returned nothing: %s" % exc)
    finally:
        try:
            os.remove(out_path)
        except OSError:
            pass
    return [str(p) for p in (data.get("paths") or []) if str(p).strip()]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--title", default="Choose files")
    parser.add_argument("--extensions", default=",".join(IMPORT_EXTENSIONS))
    parser.add_argument("--multi", action="store_true")
    parser.add_argument("--folder", action="store_true")
    args = parser.parse_args(argv)
    extensions = [x.strip() for x in args.extensions.split(",") if x.strip()]
    _dialog(args.out, args.title, extensions, args.multi, args.folder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
