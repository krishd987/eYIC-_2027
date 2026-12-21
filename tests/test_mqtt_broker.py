"""Tiny local MQTT 3.1.1 broker just for testing MiniMQTTClient end-to-end.
Accepts one subscriber + one publisher, QoS0 only, no auth."""
import socket
import struct
import threading


def _encode_len(n):
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        if n > 0:
            b |= 0x80
        out.append(b)
        if n == 0:
            return bytes(out)


def _read_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError
        buf += chunk
    return bytes(buf)


def _read_remaining_len(sock):
    mult, value = 1, 0
    while True:
        b = _read_exact(sock, 1)[0]
        value += (b & 0x7F) * mult
        if not (b & 0x80):
            return value
        mult *= 128


subscribers = []
lock = threading.Lock()


def handle(conn):
    hdr = _read_exact(conn, 1)[0]
    rl = _read_remaining_len(conn)
    body = _read_exact(conn, rl)
    assert hdr >> 4 == 1, "expected CONNECT"
    conn.sendall(bytes([0x20, 0x02, 0x00, 0x00]))  # CONNACK ok
    is_sub = False
    while True:
        try:
            hdr_b = conn.recv(1)
        except Exception:
            break
        if not hdr_b:
            break
        hdr = hdr_b[0]
        ptype = hdr >> 4
        rl = _read_remaining_len(conn)
        body = _read_exact(conn, rl) if rl else b""
        if ptype == 8:  # SUBSCRIBE
            pid = body[:2]
            conn.sendall(bytes([0x90, 0x03]) + pid + bytes([0x00]))  # SUBACK qos0
            with lock:
                subscribers.append(conn)
            is_sub = True
        elif ptype == 3:  # PUBLISH from "device"
            with lock:
                targets = list(subscribers)
            pkt = bytes([0x30]) + _encode_len(len(body)) + body
            for t in targets:
                try:
                    t.sendall(pkt)
                except Exception:
                    pass
        elif ptype == 12:  # PINGREQ
            conn.sendall(bytes([0xD0, 0x00]))
        elif ptype == 14:  # DISCONNECT
            break


def serve(port, ready_evt):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(5)
    ready_evt.set()
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    import sys
    e = threading.Event()
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 18830, e)
