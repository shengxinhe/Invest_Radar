# -*- coding: utf-8 -*-
"""M8 · FastAPI 服务：业务 API + 静态托管 PWA（精简入口）"""
import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from invest_radar import config, store, watcher
from invest_radar.universe import update_universe
from server import quotes
from server.llm import client as llm_client
from server.routers import ai, market, system, watch

WEB_DIR = config.ROOT / "web_build"


@asynccontextmanager
async def lifespan(app):
    store.init()
    # 幂等迁移：全新库首次启动即补齐 FTS 触发器/版本记录，老库已应用则跳过
    from migrations.runner import run_migrations
    run_migrations()
    _bg = os.environ.get("RADAR_DISABLE_BACKGROUND") != "1"  # 测试隔离开关
    if _bg:
        await quotes.start()       # M5: 共享行情轮询

    async def _warm_universe():
        """主数据过期就后台补，不阻塞冷启动。"""
        try:
            await asyncio.to_thread(update_universe)
        except Exception as e:
            print(f"[universe] 更新失败: {e}")

    app.state.universe_task = (asyncio.create_task(_warm_universe())
                               if _bg else None)
    # P1: 守望者常驻调度（公告轮询 + 通知投递），间隔可配置、默认保守
    app.state.watcher_task = None
    if _bg and getattr(config, "WATCHER_ENABLED", True):
        app.state.watcher_task = asyncio.create_task(watcher.scheduler_loop())
    yield
    if app.state.watcher_task:
        app.state.watcher_task.cancel()
    if _bg:
        await quotes.stop()
    await llm_client.close_http_client()


app = FastAPI(title="投资雷达", version="2.0.0", lifespan=lifespan)

# M1: CORS 收敛——只允许本机与 Tailscale 域名
# M8: 允许网页域名 + Capacitor WebView 的 origin（APK 走 Bearer，不依赖 Cookie）
_ALLOWED = [
    o.strip() for o in os.environ.get(
        "RADAR_ALLOWED_ORIGINS",
        "http://127.0.0.1:8000,http://localhost:8000,http://localhost:5173,"
        "https://you.xn--6or.gay,https://localhost,capacitor://localhost",
    ).split(",") if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Radar-Token"],
    expose_headers=["Content-Disposition"],
)

app.include_router(ai.router)
app.include_router(market.router)
app.include_router(system.router)
app.include_router(watch.router)


# ---------------- 静态托管 ----------------

def fail(msg, code=400):
    raise HTTPException(status_code=code, detail=msg)


def _web_file(rel: str):
    return WEB_DIR / rel


@app.get("/api/manifest.webmanifest", include_in_schema=False)
def manifest_api():
    return manifest()


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    f = _web_file("manifest.webmanifest")
    if not f.exists():
        fail("manifest 不存在", 404)
    return FileResponse(f, media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def sw():
    f = _web_file("sw.js")
    if not f.exists():
        fail("sw.js 不存在", 404)
    return FileResponse(f, media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/"})


@app.get("/", include_in_schema=False)
def index():
    f = _web_file("index.html")
    if not f.exists():
        return JSONResponse(
            {"ok": False, "msg": "web/index.html 不存在，先构建前端: cd web && npm run build"},
            status_code=503)
    return FileResponse(f)


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        fail("not found", 404)
    f = _web_file(path)
    if f.is_file():
        return FileResponse(f)
    idx = _web_file("index.html")
    if idx.exists():
        return FileResponse(idx)
    fail("not found", 404)


def main():
    import argparse
    import uvicorn

    # M8: 从 .env 读默认值，命令行参数优先
    def _env(k, d):
        v = (os.environ.get(k) or "").strip()
        return v or d

    p = argparse.ArgumentParser()
    # 默认只监听本机（配 Tailscale Serve）；局域网直连用 --host 0.0.0.0
    p.add_argument("--host", default=_env("RADAR_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(_env("RADAR_PORT", "8000")))
    p.add_argument("--reload", action="store_true")
    a = p.parse_args()
    uvicorn.run("server.main:app", host=a.host, port=a.port, reload=a.reload)


if __name__ == "__main__":
    main()
