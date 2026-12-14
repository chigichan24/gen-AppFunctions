"""A client for gen-provider/1, as gen's kernel speaks it."""

import json
import socket


class Link:
    def __init__(self, path, timeout=30):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.f = self.sock.makefile("rwb")
        self.next_id = 1

    def request(self, req):
        req = dict(req, id=self.next_id)
        self.next_id += 1
        self.f.write((json.dumps(req) + "\n").encode())
        self.f.flush()
        while True:
            reply = json.loads(self.f.readline())
            if reply.get("id") == req["id"]:
                return reply

    def close(self):
        self.sock.close()
