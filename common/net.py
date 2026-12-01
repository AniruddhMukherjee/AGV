"""Shared helpers for sending and receiving over sockets.

Requirement covered: all (foundation)
Owner: (assign a group member)

What goes here:
- Send/receive a full message over TCP
- Helpers for UDP send/receive
"""




"""Small socket helpers so every module opens sockets the same way."""

import ipaddress
import socket

from common import messages
from common.settings import BROADCAST_ADDR, BUFFER_SIZE, DISCOVERY_PORT, SUBNET_PREFIX

LIMITED_BROADCAST = "255.255.255.255"


def local_ip() -> str:
    """IP address of the adapter this machine uses to reach other networks.
    connect() on a UDP socket sends nothing; it only makes the OS choose a route."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


def broadcast_addresses() -> list:
    """Where to send broadcasts.
    "auto": the subnet broadcast (e.g. 192.168.29.255), which leaves through the right adapter,
    plus 255.255.255.255 as a fallback. Receivers ignore the duplicate."""
    if BROADCAST_ADDR != "auto":
        return [BROADCAST_ADDR]
    addrs = []
    ip = local_ip()
    if not ip.startswith("127."):
        net = ipaddress.ip_interface(f"{ip}/{SUBNET_PREFIX}").network
        addrs.append(str(net.broadcast_address))
    addrs.append(LIMITED_BROADCAST)
    return addrs


def udp_broadcast_socket(port: int = DISCOVERY_PORT) -> socket.socket:
    """UDP socket that can send and receive broadcasts.
    Several processes on one machine can bind the same port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):          # not on Windows
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("", port))
    return sock


def udp_socket() -> socket.socket:
    """Plain UDP socket on a free port, for direct node-to-node messages."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)   # so it can also send HELLO broadcasts
    sock.bind(("", 0))
    return sock


def send(sock: socket.socket, msg: dict, addr: tuple) -> None:
    sock.sendto(messages.encode(msg), addr)


def broadcast(sock: socket.socket, msg: dict, port: int = DISCOVERY_PORT) -> None:
    data = messages.encode(msg)
    for addr in broadcast_addresses():
        try:
            sock.sendto(data, (addr, port))
        except OSError:
            pass        # e.g. no network on that address; the other address may still work


def receive(sock: socket.socket) -> tuple[dict, tuple]:
    """Block until one valid message arrives. Returns (message, sender_address)."""
    while True:
        data, addr = sock.recvfrom(BUFFER_SIZE)
        try:
            return messages.decode(data), addr
        except ValueError:
            continue    # ignore junk on the port