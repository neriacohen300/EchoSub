"""Messages between two computers: a header in JSON, and perhaps sound after it (16 kHz, 16 bits, one channel)."""

import json
import socket
import struct

import numpy as np

from ..transcribe import SPEECH_RATE as RATE

VERSION = 1  # of what is said; both sides must have the same
PORT = 47820
HELLO = b"EchoSub works for EchoSub\n"  # comes before the encryption begins, as in many protocols. Avast puts a certificate of its own into every connection
# that starts like a web page's, even within one computer; then the client would rightly refuse to speak (measured 2026-12-29)
LONGEST = 120 * RATE  # samples in one message; EchoSub sends at most about 30 s
HEADER = 65536  # bytes

BEAT = 2.0  # s; while the other computer works on an answer, it says so this often
QUIET = 8.0  # s without anything, then the connection counts as lost. A network that breaks off does not say so by itself

_SIZES = struct.Struct("<II")


class Lost(OSError):
    """The other side is gone, or says something that EchoSub does not say."""


def keep_alive(connection) -> None:
    """Notices within half a minute that the other side is gone, also while nothing is asked."""
    connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for name, value in (("TCP_KEEPIDLE", 15), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
        if hasattr(socket, name):
            connection.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)


def exactly(connection, count: int) -> bytes:
    out = bytearray()
    while len(out) < count:
        piece = connection.recv(min(65536, count - len(out)))
        if not piece:
            raise Lost("the connection ended")
        out += piece
    return bytes(out)


def send(connection, message: dict, audio: np.ndarray | None = None) -> None:
    header = json.dumps(message, ensure_ascii=False).encode()
    sound = b"" if audio is None else (np.clip(audio, -1, 1) * 32767).round().astype("<i2").tobytes()
    connection.sendall(_SIZES.pack(len(header), len(sound)) + header + sound)


def receive(connection) -> tuple[dict, np.ndarray]:
    header, sound = _SIZES.unpack(exactly(connection, _SIZES.size))
    if not 0 < header <= HEADER or sound > LONGEST * 2 or sound % 2:
        raise Lost("a message of a wrong size")
    try:
        message = json.loads(exactly(connection, header))
    except ValueError as e:
        raise Lost("not a message") from e
    if not isinstance(message, dict):
        raise Lost("not a message")
    return message, np.frombuffer(exactly(connection, sound), "<i2").astype(np.float32) / 32767
