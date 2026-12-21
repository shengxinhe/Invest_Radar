# -*- coding: utf-8 -*-
"""
M2 · DeepSeek 客户端（异步版）
- httpx.AsyncClient：不阻塞 FastAPI 事件循环
- 模块级复用连接池（懒加载），降低 TTFT
- 并发限制（信号量）、超时、取消、错误分类、token 统计
- Key 来源（统一口径，见 current_key）：设置页存入 DB 的密文优先，
  其次回退到环境变量 DEEPSEEK_API_KEY（.env）；两者都没有则 AI 不可用
"""
import asyncio
import json
import logging
import os

from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent.parent
ENV_PATH = ROOT / ".env"

log = logging.getLogger("llm")

# ---------------- .env ----------------

def load_env():
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_env()

BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")      # M8: 仅作兜底，正常应走用户自己的 Key

MODEL_CHEAP = os.environ.get("DEEPSEEK_MODEL_CHEAP", "deepseek-chat")
MODEL_STRONG = os.environ.get("DEEPSEEK_MODEL_STRONG", "deepseek-reasoner")

# 提示词版本号：改动 prompts.py 语义时必须 bump（用于 AI 缓存失效）
PROMPT_VERSION = "t2.0-1"

# M8: 每个 Key 独立并发闸门，避免一个用户打满拖累其他人
_sems: dict[str, asyncio.Semaphore] = {}
_PER_KEY_CONCURRENCY = 3


def _sem_for(key: str) -> asyncio.Semaphore:
    k = (key or "")[-8:] or "_none_"
    s = _sems.get(k)
    if s is None:
        s = asyncio.Semaphore(_PER_KEY_CONCURRENCY)
        _sems[k] = s
    return s


# ---------------- 全局连接池（懒加载复用） ----------------

_http_client: httpx.AsyncClient | None = None
_http_client_lock: asyncio.Lock | None = None


def _get_lock() -> asyncio.Lock:
    global _http_client_lock
    if _http_client_lock is None:
        _http_client_lock = asyncio.Lock()
    return _http_client_lock


def get_http_client() -> httpx.AsyncClient:
    """
    获取模块级复用的 httpx.AsyncClient（懒加载）。
    连接池复用可显著降低每次请求的建连开销与首字延迟（TTFT）。
    注意：httpx.AsyncClient 的 timeout 在单次请求时通过参数覆盖，
    这里设置一个宽松的默认值，避免默认 5s 过短。
    """
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(180.0, connect=10.0),
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=20,
                keepalive_expiry=30.0,
            ),
        )
    return _http_client


async def close_http_client() -> None:
    """优雅关闭全局连接池，供 FastAPI lifespan 关闭时调用。"""
    global _http_client
    client = _http_client
    _http_client = None
    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except Exception as e:
            log.warning("close_http_client failed: %s", e)


# 用量统计（进程内累计）
_usage = {"calls": 0, "tokens": 0, "errors": 0, "last_error": ""}


class LLMError(Exception):
    def __init__(self, kind, msg):
        self.kind = kind     # auth/rate/timeout/network/bad_response/cancelled
        super().__init__(msg)


def _valid(key: str) -> bool:
    k = (key or "").strip()
    return (k.startswith("sk-") and len(k) > 20
            and all(ord(ch) < 128 for ch in k))


def _env_key() -> str:
    """环境变量里的 Key（.env 由 load_env/load_dotenv 注入 os.environ）。

    每次现读 os.environ，而不是用 import 时的 API_KEY 快照，
    这样测试/部署注入的环境变量也能生效。
    """
    k = (os.environ.get("DEEPSEEK_API_KEY") or API_KEY or "").strip()
    return k if _valid(k) else ""


def current_key(uid: int | None = None) -> str:
    """
    单用户模式下取 DeepSeek Key，优先级：
    1. 设置页存入 DB 的密文（usersecret，Fernet 解密）
    2. 环境变量 DEEPSEEK_API_KEY（.env 兜底）
    都没有/不合法则返回空串，调用方据此返回 503。
    uid 参数保留以兼容旧调用（后台任务等），恒定单用户。
    """
    try:
        from server import usersecret
        if uid is None:
            uid = 1
        k = usersecret.get_key(uid)
        if _valid(k):
            return k
    except Exception:
        pass
    return _env_key()


def key_source(uid: int | None = None) -> str:
    """当前 Key 来自哪里：'db' / 'env' / ''（不暴露 Key 本身，供状态接口用）"""
    try:
        from server import usersecret
        if _valid(usersecret.get_key(1 if uid is None else uid)):
            return "db"
    except Exception:
        pass
    return "env" if _env_key() else ""


def available(uid: int | None = None) -> bool:
    """该用户是否配置了可用的 Key"""
    return _valid(current_key(uid))


def usage_snapshot():
    return dict(_usage)


def _headers(key: str):
    if not _valid(key):
        raise LLMError("auth", "LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务")
    return {"Authorization": f"Bearer {key}",
            "Content-Type": "application/json"}


def _classify(exc) -> LLMError:
    if isinstance(exc, (asyncio.CancelledError, httpx.ReadTimeout,
                        httpx.ConnectTimeout, httpx.WriteTimeout,
                        httpx.PoolTimeout)):
        return LLMError("timeout" if "Timeout" in type(exc).__name__ else "cancelled",
                        f"{type(exc).__name__}")
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return LLMError("auth", f"HTTP {code}")
        if code == 429:
            return LLMError("rate", "HTTP 429 限流")
        return LLMError("bad_response", f"HTTP {code}: {exc.response.text[:160]}")
    if isinstance(exc, (httpx.ConnectError, httpx.RemoteProtocolError, OSError)):
        return LLMError("network", str(exc)[:160])
    return LLMError("bad_response", str(exc)[:160])


# ---------------- 非流式 ----------------

async def chat(messages, model=None, temperature=0.3, max_tokens=800,
               timeout=120, api_key=None, uid=None):
    key = api_key or current_key(uid)
    url = f"{BASE_URL}/chat/completions"
    body = {"model": model or MODEL_CHEAP, "messages": messages,
            "temperature": temperature, "max_tokens": max_tokens, "stream": False}
    async with _sem_for(key):
        try:
            client = get_http_client()
            r = await client.post(url, json=body, headers=_headers(key),
                                  timeout=timeout)
            r.raise_for_status()
            d = r.json()
        except Exception as e:
            _usage["errors"] += 1
            err = _classify(e)
            _usage["last_error"] = str(err)
            raise err from e
    _usage["calls"] += 1
    tok = (d.get("usage") or {}).get("total_tokens", 0)
    _usage["tokens"] += tok
    return {"text": d["choices"][0]["message"]["content"], "tokens": tok}


# ---------------- 流式（异步生成器） ----------------

async def chat_stream(messages, model=None, temperature=0.3, max_tokens=800,
                      timeout=180, usage_out=None, api_key=None, uid=None):
    """
    异步流式：逐片 yield 文本。
    usage_out: 可选 dict，函数结束时回填 tokens。
    取消（客户端断开）会抛 asyncio.CancelledError，由调用方处理。
    """
    key = api_key or current_key(uid)
    url = f"{BASE_URL}/chat/completions"
    body = {"model": model or MODEL_CHEAP, "messages": messages,
            "temperature": temperature, "max_tokens": max_tokens, "stream": True}

    async with _sem_for(key):
        try:
            client = get_http_client()
            async with client.stream("POST", url, json=body,
                                     headers=_headers(key),
                                     timeout=timeout) as r:
                if r.status_code != 200:
                    raw = (await r.aread()).decode("utf-8", "replace")[:200]
                    _usage["errors"] += 1
                    if r.status_code in (401, 403):
                        raise LLMError("auth", f"HTTP {r.status_code}")
                    if r.status_code == 429:
                        raise LLMError("rate", "HTTP 429 限流")
                    raise LLMError("bad_response",
                                   f"HTTP {r.status_code}: {raw}")

                buf = b""
                total_chars = 0
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        s = line.decode("utf-8", "replace").strip()
                        if not s.startswith("data:"):
                            continue
                        payload = s[5:].strip()
                        if payload == "[DONE]":
                            _usage["calls"] += 1
                            # 粗估 token（深层统计需 provider usage）
                            est = max(1, total_chars // 2)
                            _usage["tokens"] += est
                            if usage_out is not None:
                                usage_out["tokens"] = est
                            return
                        try:
                            d = json.loads(payload)
                            piece = (d["choices"][0].get("delta") or {}).get("content")
                            if piece:
                                total_chars += len(piece)
                                yield piece
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                _usage["calls"] += 1
                if usage_out is not None:
                    usage_out["tokens"] = max(1, total_chars // 2)
        except LLMError:
            raise
        except asyncio.CancelledError:
            log.info("LLM stream cancelled by client")
            raise
        except Exception as e:
            _usage["errors"] += 1
            err = _classify(e)
            _usage["last_error"] = str(err)
            raise err from e
