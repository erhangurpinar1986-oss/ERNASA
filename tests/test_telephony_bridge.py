"""ERNASA SIP köprüsü birim testleri (gerçek Netgsm/Asterisk/OpenAI bağlantısı YOK)."""
import asyncio
import base64
import hashlib
import json
import time

import pytest

from control.nexus import telephony
from telephony_bridge import bridge, g711, ws


def test_g711_known_values_and_roundtrip():
    assert g711.ENCODE[0 + 32768] == 0xFF and g711.DECODE[0xFF] == 0
    samples = [0, 100, -100, 1000, -1000, 8000, -8000, 32000, -32000]
    pcm = b''.join(s.to_bytes(2, 'little', signed=True) for s in samples)
    back = g711.ulaw2lin(g711.lin2ulaw(pcm))
    decoded = [int.from_bytes(back[i:i + 2], 'little', signed=True) for i in range(0, len(back), 2)]
    for original, value in zip(samples, decoded):
        assert abs(original - value) <= max(8, abs(original) * 0.07)


def test_signature_compatible_with_control():
    secret = 's' * 40
    body = b'{"event":"end"}'
    stamp = str(int(time.time()))
    signature = bridge.sign(body, stamp, secret)
    assert signature == telephony.bridge_sign(body, stamp, secret)
    assert bridge.verify({'x-nexus-timestamp': stamp, 'x-nexus-signature': signature}, body, secret)
    assert not bridge.verify({'x-nexus-timestamp': stamp, 'x-nexus-signature': signature}, body + b' ', secret)
    assert not bridge.verify({'x-nexus-timestamp': str(int(time.time()) - 900), 'x-nexus-signature': signature}, body, secret)


async def _ws_server(reader, writer):
    head = await reader.readuntil(b'\r\n\r\n')
    key = [l.split(b':', 1)[1].strip() for l in head.split(b'\r\n') if l.lower().startswith(b'sec-websocket-key')][0]
    accept = base64.b64encode(hashlib.sha1(key + ws.GUID).digest())
    writer.write(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + b'\r\n\r\n')
    first, second = await reader.readexactly(2)
    size = second & 0x7F
    if size == 126:
        size = int.from_bytes(await reader.readexactly(2), 'big')
    mask = await reader.readexactly(4)
    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(await reader.readexactly(size)))
    # ping, sonra parçalı yanıt (iki çerçeve), sonra kapanış
    writer.write(bytes([0x89, 2]) + b'hi')
    part1, part2 = payload[:3], payload[3:]
    def header(opcode, data):
        return bytes([opcode, len(data)]) if len(data) < 126 else bytes([opcode, 126]) + len(data).to_bytes(2, 'big')
    writer.write(header(0x01, part1) + part1 + header(0x80, part2) + part2)
    writer.write(bytes([0x88, 2]) + (1000).to_bytes(2, 'big'))
    await writer.drain()
    await asyncio.sleep(0.05)
    writer.close()


def test_minimal_websocket_client_handshake_fragments_ping_close():
    async def scenario():
        server = await asyncio.start_server(_ws_server, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        client = await ws.connect(f'ws://127.0.0.1:{port}/v1/realtime?model=x', {'Authorization': 'Bearer t'})
        await client.send(json.dumps({'type': 'ping', 'x': 'ü' * 200}))
        echoed = json.loads(await client.recv())
        assert echoed['type'] == 'ping' and len(echoed['x']) == 200
        with pytest.raises(ws.Closed):
            await client.recv()
        server.close()
    asyncio.run(scenario())


class FakeRealtime:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(json.loads(text))


def test_call_events_barge_in_tool_and_cost():
    async def scenario():
        posted = []

        def post(event, payload):
            posted.append((event, payload))
            return {'result': {'olusturuldu': True}}
        call = bridge.Call({'session_id': 'S1', 'instructions': 'x', 'tools': []}, None, None, FakeRealtime(), post=post)
        audio = base64.b64encode(g711.lin2ulaw(b'\x10\x00' * 800)).decode()
        await call.handle_event({'type': 'response.output_audio.delta', 'delta': audio})
        assert call.outgoing.qsize() == 5  # 800 örnek = 5 × 20 ms
        await call.handle_event({'type': 'input_audio_buffer.speech_started'})
        assert call.outgoing.qsize() == 0  # söz kesme: kuyruk boşaldı
        await call.handle_event({'type': 'response.function_call_arguments.done', 'name': 'create_demo_request',
                                 'call_id': 'fc1', 'arguments': '{"product":"hr_flow"}'})
        assert posted == [('tool', {'session_id': 'S1', 'name': 'create_demo_request', 'arguments': {'product': 'hr_flow'}})]
        assert call.rt.sent[0]['item']['call_id'] == 'fc1' and call.rt.sent[1]['type'] == 'response.create'
        await call.handle_event({'type': 'response.done', 'response': {'usage': {
            'input_token_details': {'audio_tokens': 600, 'text_tokens': 1000}, 'output_token_details': {'audio_tokens': 1200}}}})
        assert round(call.cost, 6) == round((600 * 10 + 1000 * 0.6 + 1200 * 20) / 1e6, 6)
    asyncio.run(scenario())


def test_session_update_uses_telephony_codec_and_interruptions():
    update = bridge.session_update({'instructions': 'LARA', 'tools': [{'name': 'get_prices', 'parameters': {}}]}, 'marin')
    audio = update['session']['audio']
    assert audio['input']['format']['type'] == 'audio/pcmu' and audio['output']['format']['type'] == 'audio/pcmu'
    assert audio['input']['turn_detection']['interrupt_response'] is True
    assert update['session']['tools'][0] == {'name': 'get_prices', 'parameters': {}, 'type': 'function'}


def test_http_endpoints_require_signature_and_localhost(monkeypatch):
    secret = 'b' * 40
    monkeypatch.setenv('ERNASA_NEXUS_BRIDGE_SECRET', secret)
    dialed = []
    monkeypatch.setattr(bridge, 'ami_originate', lambda number, key: dialed.append((number, key)))
    monkeypatch.setattr(bridge, 'control', lambda event, payload: {'accept': True, 'session_id': 'S9', 'instructions': 'x', 'tools': []})

    async def scenario():
        service = bridge.Bridge()
        server = await asyncio.start_server(service.http, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]

        async def request(raw):
            reader, writer = await asyncio.open_connection('127.0.0.1', port)
            writer.write(raw)
            await writer.drain()
            data = await reader.read()
            writer.close()
            return data
        body = json.dumps({'to': '+902625551010', 'session_id': 'S1', 'instructions': 'x', 'tools': []}).encode()
        bad = await request(b'POST /calls HTTP/1.1\r\nContent-Length: %d\r\nX-Nexus-Timestamp: 1\r\nX-Nexus-Signature: x\r\n\r\n' % len(body) + body)
        assert b' 401 ' in bad and not dialed
        stamp = str(int(time.time()))
        good = await request(b'POST /calls HTTP/1.1\r\nContent-Length: %d\r\nX-Nexus-Timestamp: %s\r\nX-Nexus-Signature: %s\r\n\r\n'
                             % (len(body), stamp.encode(), bridge.sign(body, stamp, secret).encode()) + body)
        key = json.loads(good.split(b'\r\n\r\n', 1)[1])['id']
        assert dialed == [('+902625551010', key)] and service.pending[key]['answered_event']
        incoming = await request(b'GET /asterisk/incoming?from=02125550000 HTTP/1.1\r\n\r\n')
        session_key = incoming.split(b'\r\n\r\n', 1)[1].decode()
        assert service.pending[session_key]['session_id'] == 'S9'
        server.close()
    asyncio.run(scenario())


def test_ami_refuses_non_turkish_numbers():
    with pytest.raises(ValueError):
        bridge.ami_originate('+12025550100', 'k')
