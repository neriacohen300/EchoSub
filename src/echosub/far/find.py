"""Finding the other computer in the home network, so that nobody has to type an address: a question to everybody, which only servers answer."""

import json
import socket
import struct
import sys
import time

from .wire import PORT

QUESTION = b"EchoSub: who works for others? 1"


def answer(name: str, port: int, certificate: str) -> bytes:
    """`certificate`: the beginning of the fingerprint, which is no secret."""
    return json.dumps({"echosub": 1, "name": name, "port": port, "id": certificate}).encode()


def _own_addresses() -> list[str]:
    if sys.platform != "win32":  # there the computer's name usually leads to 127.0.1.1 only
        import fcntl

        found = set()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for _, card in socket.if_nameindex():
                try:
                    said = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", card.encode()[:15]))  # SIOCGIFADDR
                    found.add(socket.inet_ntoa(said[20:24]))
                except OSError:
                    continue  # a network without an address
        return ["", *sorted(found - {"127.0.0.1"})]
    try:
        found = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        found = set()
    return ["", *sorted(found)]  # a question without an address of ours leaves through one network only


def look(certificate: str = "", seconds: float = 1.5, port: int = PORT, to: str = "255.255.255.255") -> list[tuple[str, int, str]]:
    """(address, port, name) of all servers, or of the one with this beginning of a fingerprint; then it returns as soon as that one answers."""
    asking, found = [], {}
    try:
        for own in _own_addresses():
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            asking.append(s)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                s.bind((own, 0))
                s.setblocking(False)
                s.sendto(QUESTION, (to, port))
            except OSError:
                continue  # a network that is off
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for s in asking:
                try:
                    data, (address, _) = s.recvfrom(1024)
                    said = json.loads(data)
                    if said["echosub"] == 1 and 0 < int(said["port"]) < 65536:
                        found.setdefault(str(said["id"]), (address, int(said["port"]), str(said["name"])[:60]))
                except (OSError, ValueError, KeyError, TypeError):
                    continue
            if certificate and certificate in found:
                break
            time.sleep(0.02)
    finally:
        for s in asking:
            s.close()
    return [f for i, f in found.items() if not certificate or i == certificate]
