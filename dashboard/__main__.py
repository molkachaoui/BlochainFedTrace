"""python -m dashboard  ->  http://localhost:8050 (ouvre le navigateur)."""
import threading
import webbrowser

import uvicorn

PORT = 8050

if __name__ == "__main__":
    threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    uvicorn.run("dashboard.server:app", host="127.0.0.1", port=PORT, log_level="warning")
