"""ERNASA SIP köprüsü: Netgsm SIP hattı ↔ Asterisk (AudioSocket) ↔ OpenAI Realtime, araçlar NEXUS/LARA'da.

Aracı ses platformu (Vapi vb.) kullanmadan telefon görüşmesini doğrudan ERNASA'nın kendi sunucusundan yürütmek için.
Bu servis ana ERNASA uygulamasından AYRI bir sunucuda çalışır (Render web servisleri SIP/RTP UDP trafiği kabul etmez):

    Netgsm (sip.netgsm.com.tr, TCP 5060)  ──SIP/RTP──▶  Asterisk (pjsip, aynı sunucu)
    Asterisk ──AudioSocket (127.0.0.1:9092, 8 kHz slin)──▶ bu köprü ──WSS──▶ OpenAI Realtime (audio/pcmu)
    bu köprü ──HTTPS + HMAC──▶ https://ernasa.com/control/nexus/hook/bridge (oturum, araçlar, görüşme sonu)

Yalıtım: köprü yalnız NEXUS webhook'una konuşur; ERNASA veritabanı, aday verisi veya CONTROL oturumu görmez.
LARA'nın sistem istemi ve araç listesi her görüşmede CONTROL'den gelir; araç izinleri CONTROL'de denetlenir.
Ses kaydı tutulmaz. Bağımlılık: yalnız Python standart kütüphanesi (+ bu klasördeki ws.py, g711.py).

DURUM: Kod birim testleriyle sınandı; gerçek Netgsm hattı, Asterisk ve OpenAI Realtime ile UÇTAN UCA SINANMADI.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.request
import uuid
from urllib.parse import parse_qs, urlsplit

try:  # paket olarak veya doğrudan çalıştırma
    from . import g711, ws
except ImportError:  # pragma: no cover
    import g711
    import ws

log = logging.getLogger('ernasa.bridge')
FRAME = 320  # 20 ms, 8 kHz, 16 bit
KIND_HANGUP, KIND_UUID, KIND_AUDIO, KIND_ERROR = 0x00, 0x01, 0x10, 0xFF


def env(name, default=''):
    return os.getenv(name, default)


# --------------------------------------------------------------------------- CONTROL ile imzalı iletişim
def sign(body, timestamp, key):
    return hmac.new(key.encode(), f'{timestamp}.'.encode() + body, hashlib.sha256).hexdigest()


def verify(headers, body, key, now=None):
    stamp = str(headers.get('x-nexus-timestamp', ''))
    if len(key) < 32 or not stamp.isdigit() or abs((now or time.time()) - int(stamp)) > 300:
        return False
    return hmac.compare_digest(sign(body, stamp, key), str(headers.get('x-nexus-signature', '')))


def control(event, payload, *, url=None, key=None, opener=urllib.request.urlopen):
    url = url or env('ERNASA_BRIDGE_CONTROL_HOOK')
    key = key or env('ERNASA_NEXUS_BRIDGE_SECRET')
    if not url.startswith('https://') and not url.startswith('http://127.0.0.1'):
        raise RuntimeError('CONTROL webhook adresi HTTPS olmalı.')
    body = json.dumps({'event': event, **payload}, ensure_ascii=False).encode()
    stamp = str(int(time.time()))
    request = urllib.request.Request(url, data=body, method='POST', headers={
        'Content-Type': 'application/json', 'X-Nexus-Timestamp': stamp, 'X-Nexus-Signature': sign(body, stamp, key)})
    with opener(request, timeout=10) as response:
        return json.loads(response.read() or b'{}')


# --------------------------------------------------------------------------- maliyet (Realtime kullanım bilgisinden)
RATES = {  # USD / 1M token; ortam değişkeniyle güncellenebilir (gpt-realtime-2.1-mini, Kasım 2026 liste fiyatı)
    'audio_in': float(env('ERNASA_BRIDGE_RATE_AUDIO_IN', '10')), 'audio_out': float(env('ERNASA_BRIDGE_RATE_AUDIO_OUT', '20')),
    'text_in': float(env('ERNASA_BRIDGE_RATE_TEXT_IN', '0.6')), 'text_out': float(env('ERNASA_BRIDGE_RATE_TEXT_OUT', '2.4')),
}


def usage_cost(usage):
    inp, out = usage.get('input_token_details') or {}, usage.get('output_token_details') or {}
    return (inp.get('audio_tokens', 0) * RATES['audio_in'] + inp.get('text_tokens', 0) * RATES['text_in']
            + out.get('audio_tokens', 0) * RATES['audio_out'] + out.get('text_tokens', 0) * RATES['text_out']) / 1_000_000


# --------------------------------------------------------------------------- AudioSocket
async def read_frame(reader):
    header = await reader.readexactly(3)
    kind, size = header[0], int.from_bytes(header[1:3], 'big')
    return kind, (await reader.readexactly(size) if size else b'')


def frame(kind, payload=b''):
    return bytes([kind]) + len(payload).to_bytes(2, 'big') + payload


def session_update(config, model_voice):
    return {'type': 'session.update', 'session': {
        'type': 'realtime', 'instructions': config['instructions'],
        'audio': {'input': {'format': {'type': 'audio/pcmu'},
                            'turn_detection': {'type': 'server_vad', 'silence_duration_ms': 450, 'interrupt_response': True,
                                               'create_response': True}},
                  'output': {'format': {'type': 'audio/pcmu'}, 'voice': model_voice}},
        'tools': [dict(tool, type='function') for tool in config.get('tools', [])], 'tool_choice': 'auto'}}


class Call:
    """Tek telefon görüşmesi: Asterisk sesi ↔ Realtime; söz kesmede çalan ses kuyruğu anında boşaltılır."""

    def __init__(self, config, reader, writer, realtime, post=control):
        self.config, self.reader, self.writer, self.rt, self.post = config, reader, writer, realtime, post
        self.outgoing = asyncio.Queue()
        self.started = time.monotonic()
        self.cost = 0.0
        self.done = asyncio.Event()

    def flush(self):
        while not self.outgoing.empty():
            self.outgoing.get_nowait()

    async def from_phone(self):
        buffer = bytearray()
        while not self.done.is_set():
            kind, payload = await read_frame(self.reader)
            if kind == KIND_AUDIO:
                buffer += g711.lin2ulaw(payload)
                if len(buffer) >= 800:  # 100 ms
                    await self.rt.send(json.dumps({'type': 'input_audio_buffer.append',
                                                   'audio': base64.b64encode(bytes(buffer)).decode()}))
                    buffer.clear()
            elif kind in (KIND_HANGUP, KIND_ERROR):
                self.done.set()

    async def to_phone(self):
        silence = b'\x00' * FRAME
        while not self.done.is_set():
            try:
                chunk = await asyncio.wait_for(self.outgoing.get(), 0.02)
            except asyncio.TimeoutError:
                chunk = silence
            self.writer.write(frame(KIND_AUDIO, chunk))
            await self.writer.drain()
            await asyncio.sleep(0.018)

    async def handle_event(self, event):
        kind = event.get('type')
        if kind == 'response.output_audio.delta':
            pcm = g711.ulaw2lin(base64.b64decode(event.get('delta', '')))
            for i in range(0, len(pcm), FRAME):
                await self.outgoing.put(pcm[i:i + FRAME].ljust(FRAME, b'\x00'))
        elif kind == 'input_audio_buffer.speech_started':
            self.flush()  # söz kesme: LARA hemen susar
        elif kind == 'response.function_call_arguments.done':
            try:
                arguments = json.loads(event.get('arguments') or '{}')
            except ValueError:
                arguments = {}
            try:
                result = await asyncio.to_thread(self.post, 'tool', {'session_id': self.config['session_id'],
                                                                     'name': event.get('name'), 'arguments': arguments})
                output = result.get('result', result)
            except Exception as exc:
                output = {'hata': f'araç çağrısı başarısız ({type(exc).__name__})'}
            await self.rt.send(json.dumps({'type': 'conversation.item.create', 'item': {
                'type': 'function_call_output', 'call_id': event.get('call_id'), 'output': json.dumps(output, ensure_ascii=False)}}))
            await self.rt.send(json.dumps({'type': 'response.create'}))
        elif kind == 'response.done':
            self.cost += usage_cost(((event.get('response') or {}).get('usage')) or {})

    async def from_model(self):
        while not self.done.is_set():
            try:
                event = json.loads(await self.rt.recv())
            except ws.Closed:
                self.done.set()
                return
            await self.handle_event(event)

    async def run(self, voice):
        await self.rt.send(json.dumps(session_update(self.config, voice)))
        await self.rt.send(json.dumps({'type': 'response.create', 'response': {
            'instructions': 'Görüşmeyi tam olarak şu cümleyle aç: ' + self.config.get('opener', '')}}))
        tasks = [asyncio.create_task(t) for t in (self.from_phone(), self.to_phone(), self.from_model())]
        try:
            await asyncio.wait_for(self.done.wait(), timeout=int(self.config.get('max_seconds', 360)))
        except asyncio.TimeoutError:
            pass
        finally:
            self.done.set()
            for task in tasks:
                task.cancel()
            try:
                self.writer.write(frame(KIND_HANGUP))
                await self.writer.drain()
            except Exception:
                pass
            await self.rt.close()
            seconds = int(time.monotonic() - self.started)
            try:
                await asyncio.to_thread(self.post, 'end', {'session_id': self.config['session_id'], 'seconds': seconds,
                                                           'status': 'tamamlandi', 'model_cost_usd': round(self.cost, 6)})
            except Exception as exc:
                log.warning('Görüşme sonu CONTROL\'e iletilemedi: %s', type(exc).__name__)


# --------------------------------------------------------------------------- servis
class Bridge:
    def __init__(self):
        self.pending = {}  # uuid -> oturum yapılandırması

    async def realtime(self):
        model = env('ERNASA_BRIDGE_REALTIME_MODEL', 'gpt-realtime-2.1-mini')
        return await ws.connect(f'wss://api.openai.com/v1/realtime?model={model}',
                                {'Authorization': 'Bearer ' + env('OPENAI_API_KEY')})

    async def audiosocket(self, reader, writer):
        try:
            kind, payload = await read_frame(reader)
            if kind != KIND_UUID or len(payload) != 16:
                return
            key = str(uuid.UUID(bytes=payload))
            config = self.pending.pop(key, None)
            if not config:
                return
            if config.get('answered_event'):
                await asyncio.to_thread(control, 'answered', {'session_id': config['session_id']})
            call = Call(config, reader, writer, await self.realtime())
            await call.run(env('ERNASA_BRIDGE_VOICE', 'marin'))
        except (asyncio.IncompleteReadError, ConnectionError) as exc:
            log.info('AudioSocket bağlantısı kapandı: %s', type(exc).__name__)
        finally:
            writer.close()

    async def http(self, reader, writer):
        """Yalnız iki uç: POST /calls (CONTROL, HMAC) ve GET /asterisk/incoming (yalnız 127.0.0.1, Asterisk CURL)."""
        try:
            head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 10)
            lines = head.decode('latin-1').split('\r\n')
            method, target, _ = lines[0].split(' ', 2)
            headers = {k.strip().lower(): v.strip() for k, v in (l.split(':', 1) for l in lines[1:] if ':' in l)}
            size = int(headers.get('content-length', '0') or 0)
            if size > 262144:
                return self._reply(writer, 413, {'hata': 'çok büyük'})
            body = await reader.readexactly(size) if size else b''
            peer = (writer.get_extra_info('peername') or ('',))[0]
            path = urlsplit(target).path
            if method == 'POST' and path == '/calls':
                if not verify(headers, body, env('ERNASA_NEXUS_BRIDGE_SECRET')):
                    return self._reply(writer, 401, {'hata': 'yetkisiz'})
                data = json.loads(body)
                key = str(uuid.uuid4())
                self.pending[key] = {**data, 'answered_event': True}
                await asyncio.to_thread(ami_originate, data['to'], key)
                return self._reply(writer, 200, {'id': key})
            if method == 'GET' and path == '/asterisk/incoming' and peer == '127.0.0.1':
                caller = (parse_qs(urlsplit(target).query).get('from') or [''])[0]
                result = await asyncio.to_thread(control, 'incoming', {'from': caller, 'provider_call_id': str(uuid.uuid4())})
                if not result.get('accept'):
                    return self._reply(writer, 200, 'REJECT', text=True)
                key = str(uuid.uuid4())
                self.pending[key] = result
                return self._reply(writer, 200, key, text=True)
            return self._reply(writer, 404, {'hata': 'yok'})
        except Exception as exc:
            log.warning('HTTP isteği başarısız: %s', type(exc).__name__)
            return self._reply(writer, 400, {'hata': 'istek okunamadı'})

    @staticmethod
    def _reply(writer, status, value, text=False):
        body = value.encode() if text else json.dumps(value).encode()
        writer.write(f'HTTP/1.1 {status} OK\r\nContent-Type: {"text/plain" if text else "application/json"}\r\n'
                     f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n'.encode() + body)
        writer.close()


def ami_originate(number, key):
    """Asterisk Manager Interface (yalnız 127.0.0.1) ile giden arama: PJSIP/netgsm → AudioSocket(key)."""
    import socket
    digits = ''.join(ch for ch in number if ch.isdigit() or ch == '+')
    if not digits.startswith('+90') or len(digits) not in (12, 13):
        raise ValueError('Yalnız +90 numaralar aranır.')
    with socket.create_connection(('127.0.0.1', int(env('ERNASA_BRIDGE_AMI_PORT', '5038'))), timeout=5) as sock:
        sock.recv(256)
        message = (f"Action: Login\r\nUsername: {env('ERNASA_BRIDGE_AMI_USER')}\r\nSecret: {env('ERNASA_BRIDGE_AMI_SECRET')}\r\n\r\n"
                   f"Action: Originate\r\nChannel: PJSIP/0{digits[3:]}@netgsm\r\nApplication: AudioSocket\r\n"
                   f"Data: {key},127.0.0.1:{env('ERNASA_BRIDGE_AUDIOSOCKET_PORT', '9092')}\r\n"
                   f"CallerID: {env('ERNASA_BRIDGE_CALLER_ID', '')}\r\nTimeout: 45000\r\nAsync: true\r\n\r\n"
                   "Action: Logoff\r\n\r\n")
        sock.sendall(message.encode())


async def main():  # pragma: no cover - gerçek sunucuda çalışır
    logging.basicConfig(level=logging.INFO)
    for name in ('OPENAI_API_KEY', 'ERNASA_NEXUS_BRIDGE_SECRET', 'ERNASA_BRIDGE_CONTROL_HOOK', 'ERNASA_BRIDGE_AMI_SECRET'):
        if not env(name):
            raise SystemExit(f'{name} tanımlı değil.')
    bridge = Bridge()
    audio = await asyncio.start_server(bridge.audiosocket, '127.0.0.1', int(env('ERNASA_BRIDGE_AUDIOSOCKET_PORT', '9092')))
    api = await asyncio.start_server(bridge.http, env('ERNASA_BRIDGE_HTTP_HOST', '127.0.0.1'), int(env('ERNASA_BRIDGE_HTTP_PORT', '8090')))
    async with audio, api:
        await asyncio.gather(audio.serve_forever(), api.serve_forever())


if __name__ == '__main__':  # pragma: no cover
    asyncio.run(main())
