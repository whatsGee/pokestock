"""Entry point: serves the web UI and runs the monitor engine in the background.

Listens on this computer only. The dashboard has no login and its settings include your
API key, so do not set HOST to a public address.
"""
import os

import uvicorn


def main():
    uvicorn.run("app.web:app", host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8787")), log_level="info")


if __name__ == "__main__":
    main()
