"""Local bridge framing and shared scalar conversions."""

import socket
from collections.abc import Mapping
from typing import Any

from ..contracts import BackendError, DoctorStatus

EOF_MARKER = "<EOF>"
_EOF = EOF_MARKER.encode()


def env_int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{key} 不是整数：{raw!r}") from None


def request_text(config, body: bytes, *, command: str | None = None) -> str:
    """Read one AgentControl line or a StarDojo command response ending in <EOF>."""
    address = f"{config.host}:{config.port}"
    try:
        sock = socket.create_connection((config.host, config.port), timeout=config.connect_timeout)
    except ConnectionRefusedError as error:
        raise BackendError(DoctorStatus.BRIDGE_UNAVAILABLE, "connect_refused", f"{address} 拒绝连接：{error}") from error
    except TimeoutError as error:
        raise BackendError(DoctorStatus.BRIDGE_UNAVAILABLE, "connect_timeout", f"连接 {address} 超时：{error}") from error
    except OSError as error:
        raise BackendError(DoctorStatus.BRIDGE_UNAVAILABLE, "connect_failed", f"无法连接 {address}：{error}") from error

    line = command is None
    try:
        sock.settimeout(config.read_timeout)
        sock.sendall(body)
        buffer = bytearray()
        while True:
            try:
                chunk = sock.recv(65536 if line else 4096)
            except TimeoutError as error:
                wait = "等待桥响应" if line else f"{command} 等待响应"
                raise BackendError(DoctorStatus.BRIDGE_ERROR, "read_timeout",
                                   f"{wait}超过 {config.read_timeout:g} 秒：{error}") from error
            if not chunk:
                message = "桥在返回完整响应前关闭了连接" if line else f"{command} 响应未以 {EOF_MARKER} 结束即断开"
                raise BackendError(DoctorStatus.BRIDGE_ERROR, "disconnected", message)
            if line and b"\n" in chunk:
                buffer.extend(chunk[:chunk.index(b"\n")])
                break
            buffer.extend(chunk)
            if not line and buffer.endswith(_EOF):
                del buffer[-len(_EOF):]
                break
            if len(buffer) > 64 * 1024 * 1024:
                raise BackendError(DoctorStatus.BRIDGE_ERROR, "response_too_large", "响应超过 64 MiB，疑似协议不匹配")
        return buffer.decode("utf-8", errors="replace")
    except OSError as error:
        message = "与桥通信失败" if line else f"{command} 传输失败"
        raise BackendError(DoctorStatus.BRIDGE_ERROR, "socket_error", f"{message}：{error}") from error
    finally:
        sock.close()


def _as_int(value: Any) -> int | None:
    """接受整数与整值浮点。

    上游 ``Crops[].position`` 是 ``Vector2``，Newtonsoft 会把它写成 ``64.0``；
    只接受 ``int`` 会把整张地图的作物读数静默丢掉。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _as_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _as_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip() and value.strip().lower() != "none":
        return value
    return None
