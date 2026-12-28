"""Cliente basico de Discord Rich Presence via IPC local (sin dependencias externas)."""

from __future__ import annotations

import json
import logging
import os
import platform
import select
import socket
import struct
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from config.settings import APP_NAME, DISCORD_CLIENT_ID, DISCORD_LARGE_IMAGE

DISCORD_DISPLAY_NAME = f"{APP_NAME} BETA"


def _detect_os_name() -> str:
    """Devuelve el nombre legible del sistema operativo actual."""
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform == "win32":
        return "Windows"
    if sys.platform.startswith("linux"):
        return "Linux"
    return platform.system() or sys.platform

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
OP_PING = 3
OP_PONG = 4

RECONNECT_INTERVAL = 5.0
HEALTH_CHECK_INTERVAL = 5.0
SOCKET_TIMEOUT = 3.0


def _candidate_ipc_paths() -> list[str]:
    """Devuelve rutas candidatas del socket/pipe IPC de Discord segun el SO."""
    if sys.platform == "win32":
        return [rf"\\.\pipe\discord-ipc-{index}" for index in range(10)]

    bases: list[str] = []
    for env_key in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP"):
        value = os.environ.get(env_key, "").strip()
        if value:
            bases.append(value)
    bases.append("/tmp")

    seen: set[str] = set()
    unique_bases: list[str] = []
    for base in bases:
        normalized = base.rstrip("/") or "/"
        if normalized not in seen:
            seen.add(normalized)
            unique_bases.append(normalized)

    subdirs = ("", "app/com.discordapp.Discord", "snap.discord")
    paths: list[str] = []
    for base in unique_bases:
        for subdir in subdirs:
            folder = Path(base) / subdir if subdir else Path(base)
            for index in range(10):
                paths.append(str(folder / f"discord-ipc-{index}"))
    return paths


class _IpcTransport:
    """Transporte minimo de tramas IPC de Discord sobre socket Unix o named pipe."""

    def __init__(self) -> None:
        self._sock: socket.socket | None = None
        self._pipe: Any = None

    @property
    def connected(self) -> bool:
        return self._sock is not None or self._pipe is not None

    def connect(self, client_id: str) -> None:
        if not client_id:
            raise ValueError("Discord client_id vacio")

        last_error: Exception | None = None
        for path in _candidate_ipc_paths():
            if sys.platform != "win32" and not os.path.exists(path):
                continue
            try:
                if sys.platform == "win32":
                    self._pipe = open(path, "r+b", buffering=0)
                else:
                    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    sock.settimeout(SOCKET_TIMEOUT)
                    sock.connect(path)
                    self._sock = sock
                self.send(OP_HANDSHAKE, {"v": 1, "client_id": client_id})
                # Consume respuesta READY de handshake
                hs_op, _hs_payload = self._read_frame()
                if hs_op == OP_CLOSE:
                    raise ConnectionError("Discord cerro el handshake IPC")
                return
            except OSError as exc:
                last_error = exc
                self.close(send_close=False)

        raise ConnectionError(f"No se encontro Discord IPC disponible ({last_error or 'sin sockets'})")

    def send(self, op: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        header = struct.pack("<II", op, len(encoded))
        data = header + encoded
        if self._pipe is not None:
            self._pipe.write(data)
            self._pipe.flush()
        elif self._sock is not None:
            self._sock.sendall(data)
        else:
            raise ConnectionError("Discord IPC no conectado")

    def _read_exact(self, size: int) -> bytes:
        chunks: list[bytes] = []
        remaining = size
        while remaining > 0:
            if self._pipe is not None:
                chunk = self._pipe.read(remaining)
            elif self._sock is not None:
                chunk = self._sock.recv(remaining)
            else:
                raise ConnectionError("Discord IPC no conectado")
            if not chunk:
                raise ConnectionError("Conexion IPC cerrada por Discord")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _read_frame(self) -> tuple[int, dict[str, Any]]:
        header = self._read_exact(8)
        op, length = struct.unpack("<II", header)
        raw = self._read_exact(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {}
        return op, payload if isinstance(payload, dict) else {}

    def poll_alive(self) -> None:
        """Verifica sin bloquear si Discord sigue conectado y responde pings/cierres."""
        if not self.connected:
            raise ConnectionError("Discord IPC no conectado")

        if self._sock is not None:
            readable, _, _ = select.select([self._sock], [], [], 0)
            if not readable:
                return
            peek = self._sock.recv(1, socket.MSG_PEEK)
            if not peek:
                raise ConnectionError("Conexion IPC cerrada por Discord")
            op, payload = self._read_frame()
            if op == OP_PING:
                self.send(OP_PONG, payload)
            elif op == OP_CLOSE:
                raise ConnectionError("Discord cerro la sesion IPC")
            return

        if self._pipe is not None and sys.platform == "win32":
            import ctypes
            import ctypes.wintypes
            import msvcrt

            handle = ctypes.wintypes.HANDLE(msvcrt.get_osfhandle(self._pipe.fileno()))
            avail = ctypes.wintypes.DWORD(0)
            ok = ctypes.windll.kernel32.PeekNamedPipe(
                handle,
                None,
                0,
                None,
                ctypes.byref(avail),
                None,
            )
            if not ok:
                raise ConnectionError("Tuberia IPC cerrada por Discord")
            if avail.value > 0:
                op, payload = self._read_frame()
                if op == OP_PING:
                    self.send(OP_PONG, payload)
                elif op == OP_CLOSE:
                    raise ConnectionError("Discord cerro la sesion IPC")

    def set_activity(self, activity: dict[str, Any] | None) -> None:
        self.send(
            OP_FRAME,
            {
                "cmd": "SET_ACTIVITY",
                "args": {
                    "pid": os.getpid(),
                    "activity": activity,
                },
                "nonce": str(uuid.uuid4()),
            },
        )
        # Drena la respuesta sin bloquear indefinidamente si Discord no responde
        try:
            op, payload = self._read_frame()
            if op == OP_PING:
                self.send(OP_PONG, payload)
            elif op == OP_CLOSE:
                raise ConnectionError("Discord cerro la sesion IPC")
            elif payload.get("evt") == "ERROR":
                raise ConnectionError(f"Discord rechazo SET_ACTIVITY: {payload.get('data')}")
        except TimeoutError:
            pass

    def close(self, send_close: bool = True) -> None:
        if send_close and self.connected:
            try:
                self.send(OP_CLOSE, {})
            except Exception:
                pass
        if self._pipe is not None:
            try:
                self._pipe.close()
            except Exception:
                pass
            self._pipe = None
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None


class DiscordPresence:
    """Gestiona la presencia en Discord (en launcher, en juego o idle) en un hilo daemon."""

    def __init__(
        self,
        logger: logging.Logger,
        enabled: bool = True,
        client_id: str = DISCORD_CLIENT_ID,
        large_image: str = DISCORD_LARGE_IMAGE,
    ) -> None:
        self.client_id = client_id.strip()
        self.logger = logger
        self.enabled = bool(enabled)
        self.large_image = large_image.strip()
        self.os_name = _detect_os_name()

        self._lock = threading.Lock()
        self._wakeup = threading.Event()
        self._stop = False
        self._transport = _IpcTransport()
        self._logged_missing_client_id = False

        self._mode_key: tuple[Any, ...] | None = None
        self._started_at = int(time.time())
        self._activity: dict[str, Any] | None = None
        self._dirty = False

        self._thread = threading.Thread(target=self._run_loop, name="FixnerDiscordRPC", daemon=True)
        self._thread.start()

    def _build_activity(self, details: str, state: str) -> dict[str, Any]:
        activity: dict[str, Any] = {
            "details": details,
            "state": state,
            "timestamps": {"start": self._started_at},
        }
        if self.large_image:
            activity["assets"] = {
                "large_image": self.large_image,
                "large_text": DISCORD_DISPLAY_NAME,
            }
        return activity

    def _update_mode(self, mode_key: tuple[Any, ...], details: str, state: str) -> None:
        with self._lock:
            if mode_key == self._mode_key:
                return
            self._mode_key = mode_key
            self._activity = self._build_activity(details, state)
            self._dirty = True
            self._wakeup.set()

    def set_launcher(self) -> None:
        self._update_mode(
            ("launcher",),
            "En el launcher",
            f"{DISCORD_DISPLAY_NAME} · OS: {self.os_name}",
        )

    def set_idle(self) -> None:
        self._update_mode(
            ("idle",),
            "Inactivo",
            f"{DISCORD_DISPLAY_NAME} · OS: {self.os_name}",
        )

    def set_playing(self, version: str, username: str = "") -> None:
        clean_version = version.strip()
        clean_user = username.strip()
        details = f"Jugando Minecraft {clean_version}" if clean_version else "Jugando Minecraft"
        state = (
            f"Usuario: {clean_user} · OS: {self.os_name}"
            if clean_user
            else f"En partida · OS: {self.os_name}"
        )
        self._update_mode(
            ("playing", clean_version, clean_user),
            details,
            state,
        )

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            target = bool(enabled)
            if self.enabled == target:
                return
            self.enabled = target
            self._dirty = True
            self._wakeup.set()

    def clear(self) -> None:
        with self._lock:
            self._mode_key = None
            self._activity = None
            self._dirty = True
            self._wakeup.set()

    def close(self) -> None:
        with self._lock:
            self._stop = True
            self._activity = None
            self._dirty = True
            self._wakeup.set()
        if self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _run_loop(self) -> None:
        next_connect_attempt = 0.0
        was_connected_once = False
        while True:
            self._wakeup.clear()
            with self._lock:
                stop = self._stop
                enabled = self.enabled
                activity = dict(self._activity) if self._activity is not None else None
                dirty = self._dirty
                client_id = self.client_id

            if stop:
                if self._transport.connected:
                    try:
                        self._transport.set_activity(None)
                    except Exception:
                        pass
                    self._transport.close()
                return

            if not enabled:
                if self._transport.connected:
                    try:
                        self._transport.set_activity(None)
                    except Exception:
                        pass
                    self._transport.close()
                with self._lock:
                    self._dirty = False
                self._wakeup.wait()
                continue

            if not client_id:
                if not self._logged_missing_client_id:
                    self.logger.info(
                        "Discord Rich Presence desactivado: define DISCORD_CLIENT_ID en config/settings.py."
                    )
                    self._logged_missing_client_id = True
                with self._lock:
                    self._dirty = False
                self._wakeup.wait()
                continue

            if not self._transport.connected and activity is None:
                self._wakeup.wait()
                continue

            now = time.monotonic()
            if not self._transport.connected:
                if now < next_connect_attempt:
                    wait_time = max(0.2, next_connect_attempt - now)
                    self._wakeup.wait(timeout=wait_time)
                    continue
                try:
                    self._transport.connect(client_id)
                    if was_connected_once:
                        self.logger.info("Discord Rich Presence reconectado.")
                    else:
                        self.logger.info("Discord Rich Presence conectado.")
                        was_connected_once = True
                    dirty = True
                except Exception:
                    next_connect_attempt = time.monotonic() + RECONNECT_INTERVAL
                    self._wakeup.wait(timeout=RECONNECT_INTERVAL)
                    continue

            if dirty:
                try:
                    self._transport.set_activity(activity)
                    with self._lock:
                        # Solo limpiar dirty si el estado no volvio a cambiar mientras se enviaba
                        if self._activity == activity and self._enabled_matches(enabled) and not self._stop:
                            self._dirty = False
                except Exception as exc:
                    self.logger.warning(
                        "Discord Rich Presence desconectado (%s); reintentando...",
                        exc,
                    )
                    self._transport.close(send_close=False)
                    next_connect_attempt = time.monotonic() + RECONNECT_INTERVAL
                    self._wakeup.wait(timeout=RECONNECT_INTERVAL)
                    continue

            # Espera con timeout para detectar cierres/reinicios de Discord en caliente
            woke = self._wakeup.wait(timeout=HEALTH_CHECK_INTERVAL)
            if not woke and self._transport.connected:
                try:
                    self._transport.poll_alive()
                except Exception as exc:
                    self.logger.warning(
                        "Discord Rich Presence perdio la conexion (%s); reintentando...",
                        exc,
                    )
                    self._transport.close(send_close=False)
                    next_connect_attempt = time.monotonic() + 0.5

    def _enabled_matches(self, expected: bool) -> bool:
        return self.enabled == expected
