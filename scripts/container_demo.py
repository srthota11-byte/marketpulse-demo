"""Serve only the dedicated synthetic database on the container interface."""

from pathlib import Path

import uvicorn

from market_anomaly.terminal.__main__ import seed_demo
from market_anomaly.terminal.app import create_app

if __name__ == "__main__":
    demo = Path("/demo")
    database = demo / "market.sqlite3"
    seed_demo(database)
    application = create_app(
        database,
        settings_path=demo / "no-local-settings.toml",
        static_dir=Path("/app/frontend/dist"),
        lab_dir=demo / "experiments",
        demo=True,
    )
    # Only the isolated container binds its interface. Publish to host loopback in Docker.
    uvicorn.run(application, host="0.0.0.0", port=8765, proxy_headers=False, access_log=False)
