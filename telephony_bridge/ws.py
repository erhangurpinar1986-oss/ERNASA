"""Asgari RFC 6455 WebSocket istemcisi (asyncio + ssl, yalnız standart kütüphane).

Köprü yeni bir üçüncü taraf bağımlılık kurmadan OpenAI Realtime'a bağlanabilsin diye yazıldı. Yalnız metin
çerçeveleri (JSON olaylar), parçalı ileti birleştirme, ping/pong ve kapanış desteklenir. TLS sertifikası her zaman
doğrulanır (ssl.create_default_context).
"""
import asyncio
import base64
import hashlib
import os
import ssl
import struct
from urllib.parse import urlsplit

GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


class Closed(Exception):
    pass


class Client:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.closed = False

    async def send(self, text):
        await self._frame(0x1, text.encode())

    async def _frame(self, opcode, payload):
        if self.closed:
            raise Closed()
        header = bytearray([0x80 | opcode])
        size = len(payload)
        if size < 126:
            header.append(0x80 | size)
        elif size < 65536:
            header.append(0x80 | 126)
            header += struct.pack('!H', size)
        else:
            header.append(0x80 | 127)
            header += struct.pack('!Q', size)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.writer.write(bytes(header) + mask + masked)
        await self.writer.drain()

    async def recv(self):
        """Bir sonraki metin iletisini döndürür; bağlantı kapanırsa Closed."""
        chunks = []
        while True:
            try:
                first, second = await self.reader.readexactly(2)
            except asyncio.IncompleteReadError:
                self.closed = True
                raise Closed()
            fin, opcode = first & 0x80, first & 0x0F
            size = second & 0x7F
            if size == 126:
                size = struct.unpack('!H', await self.reader.readexactly(2))[0]
            elif size == 127:
                size = struct.unpack('!Q', await self.reader.readexactly(8))[0]
            mask = await self.reader.readexactly(4) if second & 0x80 else None
            payload = await self.reader.readexactly(size)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                self.closed = True
                raise Closed()
            if opcode == 0x9:
                await self._frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            chunks.append(payload)
            if fin:
                return b''.join(chunks).decode()

    async def close(self):
        if not self.closed:
            try:
                await self._frame(0x8, struct.pack('!H', 1000))
            except Exception:
                pass
            self.closed = True
        self.writer.close()


async def connect(url, headers=None, *, ssl_context=None, timeout=15):
    parts = urlsplit(url)
    secure = parts.scheme == 'wss'
    port = parts.port or (443 if secure else 80)
    context = (ssl_context or ssl.create_default_context()) if secure else None
    reader, writer = await asyncio.wait_for(asyncio.open_connection(parts.hostname, port, ssl=context,
                                                                    server_hostname=parts.hostname if secure else None), timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    path = (parts.path or '/') + (('?' + parts.query) if parts.query else '')
    lines = [f'GET {path} HTTP/1.1', f'Host: {parts.hostname}', 'Upgrade: websocket', 'Connection: Upgrade',
             f'Sec-WebSocket-Key: {key}', 'Sec-WebSocket-Version: 13']
    lines += [f'{k}: {v}' for k, v in (headers or {}).items()]
    writer.write(('\r\n'.join(lines) + '\r\n\r\n').encode())
    await writer.drain()
    response = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout)
    status = response.split(b'\r\n', 1)[0]
    if b' 101 ' not in status + b' ':
        writer.close()
        raise ConnectionError(f'WebSocket el sıkışması reddedildi: {status.decode(errors="replace")[:60]}')
    expected = base64.b64encode(hashlib.sha1(key.encode() + GUID).digest())
    if expected.lower() not in response.lower():
        writer.close()
        raise ConnectionError('WebSocket kabul anahtarı doğrulanamadı.')
    return Client(reader, writer)
