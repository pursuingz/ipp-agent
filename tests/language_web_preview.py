"""Manual Web-language preview with empty credentials and disposable runtime.

Run with the project Python. The printed URL belongs only to this test server;
no real account settings, existing sessions, or daemon state are loaded.
"""
from __future__ import annotations

import os
import sys
import tempfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    home = Path(tempfile.mkdtemp(prefix=".tmp_language_preview_", dir=root))
    os.environ["TELECOM_AGENT_HOME"] = str(home)
    # Import-time legacy migration and dotenv must not load a real user's data.
    with patch("shutil.copy2"), patch("dotenv.load_dotenv"):
        from telecom_agent import paths
        from telecom_agent.config import ConfigStore
        from telecom_agent.web import server

        paths.atomic_write_json(paths.CONFIG_PATH, {"language": "en", "language_selected": True})
        ConfigStore().reload_if_changed()
        server._read_env = lambda: {}
        server._read_agent_config = lambda: {}
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
        print(f"Preview: http://127.0.0.1:{httpd.server_port}", flush=True)
        print(f"Isolated runtime: {home}", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()


if __name__ == "__main__":
    main()
