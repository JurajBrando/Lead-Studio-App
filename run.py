"""Start the affiliate engine and open it in the browser."""
import threading
import time
import webbrowser

from engine_app import paths, server, state


def main():
    paths.ensure_dirs()
    state.init()
    url = "http://127.0.0.1:%d" % paths.PORT
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    print("Affiliate engine: %s" % url)
    print("Reading: %s" % paths.LS_HOME)
    print("State:   %s" % paths.STATE_DB)
    print("Handovers: %s" % paths.HANDOVER_DIR)
    print("Press Ctrl+C to stop.")
    server.main()


if __name__ == "__main__":
    main()
