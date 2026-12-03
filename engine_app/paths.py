"""Where the engine reads from and where it keeps its own state."""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(HERE, "data")

# The Lead Studio install the person pointed at. Override with LS_HOME if it moves.
_OLD_HOME = r"C:\Users\admin\Desktop\Modulario\LeadStudio_Personal"
_NEW_HOME = r"D:\LeadStudio_Personal"
LS_HOME = os.environ.get("LS_HOME") or (_NEW_HOME if os.path.isdir(_NEW_HOME) else _OLD_HOME)
LS_DATA = os.path.join(LS_HOME, "data")
DUCKDB_PATH = os.environ.get("LS_DUCKDB") or os.path.join(
    LS_DATA, "icp_exports", "icp_exports.duckdb")
SQLITE_PATH = os.path.join(LS_DATA, "leadstudio.db")

# When Lead Studio's folder is gone, use the copy the engine keeps in its own data folder.
_LOCAL_DUCKDB = os.path.join(STATE_DIR, "icp_exports", "icp_exports.duckdb")
if not os.path.exists(DUCKDB_PATH) and os.path.exists(_LOCAL_DUCKDB):
    DUCKDB_PATH = _LOCAL_DUCKDB

STATE_DB = os.path.join(STATE_DIR, "affiliates.db")
HANDOVER_DIR = os.path.join(STATE_DIR, "handovers")
WEB_DIR = os.path.join(HERE, "web")

PORT = int(os.environ.get("AFFILIATE_PORT") or 8787)


def ensure_dirs():
    os.makedirs(STATE_DIR, exist_ok=True)
    os.makedirs(HANDOVER_DIR, exist_ok=True)
    # The project is also a (sleeping) Godot project: keep Godot's importer out of
    # the engine's state and handover files.
    marker = os.path.join(STATE_DIR, ".gdignore")
    if not os.path.exists(marker):
        try:
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("")
        except OSError:
            pass


def add_leadstudio_path():
    if LS_HOME not in sys.path:
        sys.path.insert(0, LS_HOME)


def missing():
    out = []
    for label, path in (("Lead Studio folder", LS_HOME),
                        ("DuckDB export", DUCKDB_PATH),
                        ("Lead Studio database", SQLITE_PATH)):
        if not os.path.exists(path):
            out.append({"what": label, "path": path})
    return out

