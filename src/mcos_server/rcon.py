# SPDX-License-Identifier: GPL-3.0-or-later
"""Minecraft's RCON: sends commands to a running server (only on 127.0.0.1)."""

import socket
import struct

LOGIN, COMMAND = 3, 2


class RconError(RuntimeError):
    pass


def packet(req_id, kind, body):
    data = struct.pack("<ii", req_id, kind) + body.encode("utf-8") + b"\0\0"
    return struct.pack("<i", len(data)) + data


def parse(data):
    """(id, kind, body) of one packet without its length prefix."""
    req_id, kind = struct.unpack("<ii", data[:8])
    return req_id, kind, data[8:-2].decode("utf-8", errors="replace")


def _recv_exact(s, n):
    data = b""
    while len(data) < n:
        chunk = s.recv(n - len(data))
        if not chunk:
            raise RconError("The server closed the connection.")
        data += chunk
    return data


def _recv(s):
    size = struct.unpack("<i", _recv_exact(s, 4))[0]
    return parse(_recv_exact(s, size))


def command(port, password, cmd, timeout=5):
    """Sends one command; returns the server's answer (color codes removed)."""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout) as s:
            s.sendall(packet(1, LOGIN, password))
            if _recv(s)[0] == -1:
                raise RconError("The server refused the console password.")
            s.sendall(packet(2, COMMAND, cmd))
            return strip_colors(_recv(s)[2])
    except OSError as e:
        raise RconError("The server isn't ready yet.") from e


def strip_colors(text):
    out, skip = [], False
    for ch in text:
        if skip:
            skip = False
        elif ch == "§":
            skip = True
        else:
            out.append(ch)
    return "".join(out)
