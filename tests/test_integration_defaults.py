"""Nihai entegrasyon: riskli özellikler varsayılan olarak kapalıdır (V10, BÖRÜ API'leri, BÖRÜ demo borusu)."""


def test_boru_and_v10_are_off_by_default(monkeypatch):
    for name in ("ERNASA_BORU_API_ENABLED", "ERNASA_ACADEMY_V10", "ERNASA_DEMO_BORU_KEY"):
        monkeypatch.delenv(name, raising=False)
    from control import boru_api
    import boru_product_api
    import ai_providers
    assert boru_api.enabled() is False
    assert boru_product_api.enabled() is False
    assert ai_providers.DEFAULTS["v10_enabled"] is False
    monkeypatch.setattr(ai_providers, "settings", lambda: (_ for _ in ()).throw(RuntimeError("db yok")))
    assert ai_providers.v10_enabled() is False                          # ayar okunamazsa da kapalı

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import demo_requests
    app = FastAPI()
    app.include_router(demo_requests.router)
    app.include_router(boru_product_api.router)
    client = TestClient(app)
    assert client.get("/api/demo/boru").status_code == 404
    path = boru_product_api.PREFIX + "ozet"
    assert client.get(path, headers={"Authorization": "Bearer x"}).status_code == 404
