"""NEXUS bulut model geçidi (Ollama veya yerel model YOK).

Mevcut `ai_providers` altyapısı kullanılır: aynı sağlayıcı zinciri (Gemini → Groq, OpenAI yalnız CONTROL'de açık ve
ücretli izinliyse), aynı veri sınıfı kuralları ve aynı kullanım defteri. Ek olarak:
- Her çağrı ajan adıyla NEXUS maliyet defterine yazılır (ücretsiz katmanda 0 TL, eşdeğer USD ayrıca).
- Ajan başına günlük çağrı sınırı (yetki matrisi) ve acil durdurma denetlenir.
- Veri sınıfı: 'internal' (kurucu sohbeti / ajan raporu; kişisel veri içermez) yalnız kurucu ayarı açıksa ücretsiz
  katmana gider; 'real' (müşteri görüşmesi) yalnız gerçek veri onayı olan sağlayıcıya gider; 'synthetic' benzetim.
"""
import json
import logging
import time

from . import agents, store

logger = logging.getLogger(__name__)


class Unavailable(RuntimeError):
    pass


_backend = {'fn': None}


def set_backend(fn):
    """Testler: fn(messages, tools, data_class) -> {'content', 'tool_calls', 'provider', 'model', 'usage'}"""
    _backend['fn'] = fn


def _provider_chain(data_class):
    import ai_providers
    config = ai_providers.settings()
    mapped = 'synthetic' if data_class in ('internal', 'synthetic') else 'real'
    chain = []
    for entry in ai_providers._chain('dialog', config):
        why = ai_providers.eligibility(entry['provider'], entry['model'], mapped, config)
        chain.append((entry, why))
    return chain, config


def available(db, agent, data_class='internal'):
    if _backend['fn']:
        return True
    config = store.settings(db)
    if config['emergency_stop']:
        return False
    if data_class == 'internal' and not config['allow_free_tier_internal']:
        data_class = 'real'
    try:
        chain, _ = _provider_chain(data_class)
    except Exception:
        return False
    return any(why is None for _, why in chain)


def complete(db, agent, messages, *, tools=None, data_class='internal', timeout=30):
    """Sohbet tamamlama (OpenAI uyumlu araç çağrısı destekli). Dönen: {'content','tool_calls','provider','model'}."""
    config = store.settings(db)
    if config['emergency_stop']:
        raise Unavailable('Acil durdurma açık.')
    limit = agents.agent_settings(db, agent)['llm_daily_calls']
    if store.llm_calls_today(db, agent) >= limit:
        raise Unavailable(f'{agents.name(agent)} günlük model çağrısı sınırına ({limit}) ulaştı.')
    if data_class == 'internal' and not config['allow_free_tier_internal']:
        data_class = 'real'
    if _backend['fn']:
        out = _backend['fn'](messages, tools, data_class)
        store.record_cost(db, agent, 'llm', out.get('provider', 'test'), out.get('model', ''), 0, units='test', paid=False)
        return out
    import ai_providers
    chain, _ = _provider_chain(data_class)
    reasons = []
    mapped = 'synthetic' if data_class in ('internal', 'synthetic') else 'real'
    for entry, why in chain:
        provider, model = entry['provider'], entry['model']
        if why:
            reasons.append(f'{provider}: {why}')
            continue
        paid = ai_providers.PROVIDERS[provider]['paid']
        if paid and config.get('paid_lock'):
            reasons.append(f'{provider}: ücretli model kilitli (limit 0 TL; ücretli modele otomatik geçilmez)')
            continue
        if paid:
            try:
                store.check_budget(db, 1, config)
            except store.LimitReached as exc:
                reasons.append(f'{provider}: {exc}')
                continue
        options = {'model': model, 'messages': messages}
        if tools:
            options['tools'] = tools
        if entry.get('reasoning'):
            options['reasoning_effort'] = entry['reasoning']
        started = time.monotonic()
        try:
            with ai_providers.context(data_class=mapped, purpose=f'nexus:{agent}'):
                raw = ai_providers._client(provider).with_options(timeout=timeout).chat.completions.with_raw_response.create(**options)
                response = raw.parse()
                usage = getattr(response, 'usage', None)
                tokens_in = getattr(usage, 'prompt_tokens', 0) or 0
                tokens_out = getattr(usage, 'completion_tokens', 0) or 0
                ai_providers._record(provider, model, 'ok', input_tokens=tokens_in, output_tokens=tokens_out,
                                     latency_ms=int((time.monotonic() - started) * 1000))
                ai_providers._observe_quota(provider, model, getattr(raw, 'headers', None))
        except Exception as exc:
            status = ai_providers._status(exc)
            if status == 429:
                ai_providers._observe_quota(provider, model, None, ai_providers._quota_block_seconds(exc))
                ai_providers._record(provider, model, 'quota', error='429')
                reasons.append(f'{provider}: ücretsiz kota doldu')
            else:
                ai_providers._record(provider, model, 'error', error=type(exc).__name__)
                reasons.append(f'{provider}: bağlantı hatası ({type(exc).__name__})')
            logger.warning('NEXUS LLM %s/%s failed: %s', provider, model, type(exc).__name__)
            continue
        cost = ai_providers.estimate_cost(model, tokens_in, tokens_out) or 0
        store.record_cost(db, agent, 'llm', provider, model, cost, units=f'{tokens_in}+{tokens_out} token', paid=paid)
        message = response.choices[0].message
        calls = []
        for call in getattr(message, 'tool_calls', None) or []:
            try:
                arguments = json.loads(call.function.arguments or '{}')
            except ValueError:
                arguments = {}
            calls.append({'id': call.id, 'name': call.function.name, 'arguments': arguments})
        return {'content': (message.content or '').strip(), 'tool_calls': calls, 'provider': provider, 'model': model,
                'fallback': [r for r in reasons]}
    # Render kayıtlarında teşhis için (gerekçeler anahtar değeri veya içerik içermez)
    print(f"NEXUS_LLM_UNAVAILABLE agent={agent} reasons={'; '.join(reasons) or 'zincir boş'}", flush=True)
    raise Unavailable('; '.join(reasons) or 'Uygun model sağlayıcısı yok.')


KEY_PREFIX = {'groq': 'gsk_', 'gemini': 'AIza', 'openai': 'sk-'}


def key_report():
    """Ortam değişkeni teşhisi — değer asla gösterilmez. Dönen: sağlayıcı → {'durum', 'benzer'}.
    Benzer adlı değişkenler (ör. 'GROQ_KEY', 'groq_api_key') yanlış adlandırmayı ortaya çıkarır."""
    import os
    import ai_providers
    out = {}
    for provider, meta in ai_providers.PROVIDERS.items():
        name = meta['env']
        raw = os.environ.get(name)
        stem = provider.upper()
        similar = sorted(k for k in os.environ if stem in k.upper() and k != name)
        if raw is None:
            state = f'{name} bu sunucu sürecinde tanımlı değil'
        elif not raw.strip():
            state = f'{name} tanımlı ama boş'
        elif raw != raw.strip():
            state = f'{name} tanımlı; başında/sonunda boşluk var (kodda temizlenir)'
        elif not raw.startswith(KEY_PREFIX[provider]):
            state = f'{name} tanımlı ama beklenen biçimde değil ({KEY_PREFIX[provider]}… ile başlamıyor)'
        else:
            state = f'{name} tanımlı ({len(raw)} karakter)'
        out[provider] = {'durum': state, 'benzer': similar}
    return out
