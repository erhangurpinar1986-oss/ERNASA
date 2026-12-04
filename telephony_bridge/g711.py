"""G.711 µ-law ↔ 16 bit doğrusal PCM (ITU-T G.711). Python 3.13'te audioop kaldırıldığı için saf Python.

Asterisk AudioSocket 8 kHz slin16 (küçük uçlu) gönderir; OpenAI Realtime 'audio/pcmu' (8 kHz µ-law) kabul eder.
Böylece yeniden örnekleme gerekmez ve telefon hattının doğal biçimi korunur.
"""
BIAS = 0x84
CLIP = 32635


def _encode(sample):
    sign = 0x80 if sample < 0 else 0
    if sample < 0:
        sample = -sample
    sample = min(sample, CLIP) + BIAS
    exponent, mask = 7, 0x4000
    while exponent > 0 and not sample & mask:
        exponent -= 1
        mask >>= 1
    mantissa = (sample >> (exponent + 3)) & 0x0F
    return ~(sign | (exponent << 4) | mantissa) & 0xFF


def _decode(byte):
    byte = ~byte & 0xFF
    sign, exponent, mantissa = byte & 0x80, (byte >> 4) & 0x07, byte & 0x0F
    sample = (((mantissa << 3) + BIAS) << exponent) - BIAS
    return -sample if sign else sample


ENCODE = bytes(_encode(s - 32768) for s in range(65536))  # indeks: örnek + 32768
DECODE = tuple(_decode(b) for b in range(256))


def lin2ulaw(pcm: bytes) -> bytes:
    """slin16 LE → µ-law"""
    out = bytearray(len(pcm) // 2)
    for i in range(len(out)):
        sample = int.from_bytes(pcm[2 * i:2 * i + 2], 'little', signed=True)
        out[i] = ENCODE[sample + 32768]
    return bytes(out)


def ulaw2lin(data: bytes) -> bytes:
    """µ-law → slin16 LE"""
    out = bytearray(len(data) * 2)
    for i, byte in enumerate(data):
        out[2 * i:2 * i + 2] = DECODE[byte].to_bytes(2, 'little', signed=True)
    return bytes(out)
