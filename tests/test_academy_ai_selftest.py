"""Akademi canlı öz-testi: sentetik veriyle çalışır, veritabanına yazmaz; sonuçları doğru raporlar."""
import json

import academy_ai_selftest


class FakeAI:
    def __init__(self, configured=True):
        self.configured, self.calls = configured, []

    def ai_configured(self):
        return self.configured

    def transcribe_recording(self, data, media_type, filename):
        self.calls.append(("transcribe", len(data), media_type))
        return "ERNASA academy synthetic test. The final hiring decision is always made by a human."

    def evaluate_training(self, prompt):
        self.calls.append(("evaluate", len(prompt)))
        assert "Sorumluluğu sözleşmede netleştiririz" in prompt
        return json.dumps({"areas": {"iletisim": {"score": 80, "comment": "Karar desteğini açık anlatıyor.",
                                                  "evidence": [{"source": "R:2:0", "quote": "nihai kararı kurumunuz verir"}]},
                                     "itiraz_karsilama": {"score": 90, "comment": "Kişiliği güvenilir.",
                                                          "evidence": [{"source": "W", "quote": "Fiyat itirazınızda"}]}},
                           "strengths": [], "development_areas": [], "recommended_trainings": [], "summary": "Özet."})


def test_selftest_reports_real_service_checks_without_database(monkeypatch):
    import database
    monkeypatch.setattr(database, "get_connection", lambda: (_ for _ in ()).throw(AssertionError("DB kullanılmamalı")))
    ai = FakeAI()
    result = academy_ai_selftest.run(ai)
    assert result["configured"] and result["pdf_ok"] and result["logo_embedded"] and result["pdf_bytes"] > 1000
    assert result["transcript_ok"] and result["transcript_mentions_ernasa"]
    assert result["evaluation_ok"] and result["scored_areas"] == 1 and result["dropped"] == 1
    assert result["forbidden_inference_present"] is False and result["every_score_has_evidence"] is True
    assert [c[0] for c in ai.calls] == ["transcribe", "evaluate"] and ai.calls[0][2] == "audio/webm"
    assert academy_ai_selftest.AUDIO.stat().st_size > 10000


def test_selftest_without_ai_configuration_only_checks_pdf():
    result = academy_ai_selftest.run(FakeAI(configured=False))
    assert result == {"configured": False, "pdf_bytes": result["pdf_bytes"], "pdf_ok": True, "logo_embedded": True}
