import logging
import os
import socket

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .config import FRONTEND_DIR
from .manager import manager
from .routers import instances, sources, train

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("tx2")

app = FastAPI(title="Axivis RT (TX2)", version="0.1.0")


@app.on_event("startup")
def startup() -> None:
    db.init_db()
    log.info("Restored %d instance(s) from the database", manager.restore_from_db())


@app.get("/api/health", include_in_schema=False)
def health() -> dict:
    return {"status": "ok", "instances": len(manager.list())}


def _local_ipv4() -> list:
    """IPv4 addresses of this machine. With host networking (compose) the
    container sees the Jetson's own interfaces. Read from the kernel so no
    extra tool is needed in the image."""
    ips = []
    try:
        with open("/proc/net/fib_trie") as f:
            lines = f.read().splitlines()
    except OSError:
        return ips
    for prev, line in zip(lines, lines[1:]):
        if line.strip() == "/32 host LOCAL":
            ip = prev.split()[-1]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    return ips


@app.get("/api/system")
def system() -> dict:
    """Which Jetson / train this is — shown at the top of the web page."""
    return {
        "hostname": socket.gethostname(),
        "ips": _local_ipv4(),
        "train_id": os.environ.get("TRAIN_ID") or None,
        "version": os.environ.get("CDGX_VERSION") or None,
    }

app.include_router(sources.router)
app.include_router(instances.router)
app.include_router(train.router)

app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")
