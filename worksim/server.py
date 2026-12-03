"""WORKSIM pilot HTTP sunucusu (yalnız standart kütüphane, CONTROL ile aynı yaklaşım).

Çalıştırma:  WORKSIM_HR_PASSWORD='...' python3 -m worksim.server --port 8090
Varsayılan olarak yalnız 127.0.0.1 dinlenir. Canlı ERNASA uygulamasına (backend/main.py) bağlanmaz;
canlıya geçiş ayrı ve açık kurucu onayı gerektirir (docs/worksim-pilot-plan.md).
"""
import argparse
import csv
import hmac
import io
import json
import os
import re
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import PILOT_ID, ai, catalog, content, engine
from .cases import CASES, SIM_MINUTES
from .store import NotAllowed, Store

STATIC = Path(__file__).resolve().parent / "static"
LOGO = Path(__file__).resolve().parents[1] / "control" / "ernasalogo.png"
ASSETS = {
    "/static/worksim.css": ("worksim.css", "text/css; charset=utf-8"),
    "/static/candidate.js": ("candidate.js", "text/javascript; charset=utf-8"),
    "/static/hr.js": ("hr.js", "text/javascript; charset=utf-8"),
}
PAGES = {"candidate": "candidate.html", "hr": "hr.html"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "media-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
TOKEN = r"([A-Za-z0-9_-]{20,64})"
MAX_BODY = 64 * 1024
STAGE_PLAN = [
    {"id": "training_done", "label": "1. Eğitim modüllerinin tamamlanması",
     "window": "5 Aralık Cumartesi 10:00–13:00", "check": "4/4 modülde sesli anlatım + yazılı özet + sınav"},
    {"id": "quizzes_scored", "label": "2. Sınavların puanlanması",
     "window": "5 Aralık Cumartesi 13:00'a kadar (otomatik, anında)", "check": "Her modülde puan kaydı"},
    {"id": "simulation_done", "label": "3. Simülasyonların tamamlanması",
     "window": f"5 Aralık 14:00–17:00 (aday başına {SIM_MINUTES} dk)", "check": "3 vakada 6 adım veya süre sonu"},
    {"id": "report_ready", "label": "4. Raporların İK paneline düşmesi",
     "window": "6 Aralık Pazar 10:00–12:00 İK incelemesi", "check": "Yetkinlik raporu + özetler İK panelinde"},
]


class Limiter:
    def __init__(self, attempts=5, window=600):
        self.attempts, self.window, self.hits, self.lock = attempts, window, {}, threading.Lock()

    def blocked(self, key):
        with self.lock:
            now = time.time()
            self.hits[key] = [t for t in self.hits.get(key, []) if now - t < self.window]
            return len(self.hits[key]) >= self.attempts

    def fail(self, key):
        with self.lock:
            self.hits.setdefault(key, []).append(time.time())


class App:
    def __init__(self, store=None, hr_password=None, ai_caller=None, secure_cookie=None):
        self.store = store or Store()
        self.hr_password = hr_password if hr_password is not None else os.getenv("WORKSIM_HR_PASSWORD", "")
        self.ai_caller = ai_caller
        self.secure_cookie = (os.getenv("WORKSIM_SECURE_COOKIE", "0") == "1") if secure_cookie is None else secure_cookie
        self.limiter = Limiter()


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "WORKSIM"
        sys_version = ""

        def log_message(self, fmt, *args):  # tokenlı yolları loglama
            path = re.sub(r"/aday/[^/]+", "/aday/***", self.path)
            print(f"{self.log_date_time_string()} {self.command} {path} -> {args[1] if len(args) > 1 else ''}")

        # ---------------------------------------------------------- yanıt yardımcıları
        def _headers(self, status, ctype, length, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def json(self, data, status=200, extra=None):
            body = json.dumps(data, ensure_ascii=False).encode()
            self._headers(status, "application/json; charset=utf-8", len(body), extra)
            self.wfile.write(body)

        def error(self, status, message):
            self.json({"error": message}, status)

        def file(self, path, ctype):
            body = path.read_bytes()
            self._headers(200, ctype, len(body))
            self.wfile.write(body)

        def body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("İstek çok büyük.")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode() or "{}")
            if not isinstance(data, dict):
                raise ValueError("Geçersiz istek.")
            return data

        def same_origin(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True
            return urlsplit(origin).netloc == self.headers.get("Host")

        def cookie(self, name):
            jar = SimpleCookie(self.headers.get("Cookie") or "")
            return jar[name].value if name in jar else None

        def hr_csrf(self):
            return app.store.hr_session(self.cookie("ws_hr"))

        def require_hr(self, write=False):
            csrf = self.hr_csrf()
            if not csrf:
                self.error(401, "İK oturumu gerekli.")
                return False
            if write and not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf):
                self.error(403, "Güvenlik doğrulaması başarısız. Sayfayı yenileyin.")
                return False
            return True

        # ---------------------------------------------------------- yönlendirme
        def do_GET(self):
            try:
                self.route_get(urlsplit(self.path).path)
            except Exception as exc:  # pragma: no cover - beklenmeyen hata
                print("WORKSIM GET error:", type(exc).__name__)
                self.error(500, "Beklenmeyen bir hata oluştu.")

        def do_POST(self):
            if not self.same_origin():
                return self.error(403, "İstek kaynağı doğrulanamadı.")
            try:
                self.route_post(urlsplit(self.path).path)
            except (ValueError, json.JSONDecodeError, engine.SimError) as exc:
                self.error(400, str(exc) or "Geçersiz istek.")
            except NotAllowed as exc:
                self.error(409, str(exc))
            except Exception as exc:  # pragma: no cover
                print("WORKSIM POST error:", type(exc).__name__)
                self.error(500, "Beklenmeyen bir hata oluştu.")

        def route_get(self, path):
            if path in ("/", ""):
                self.send_response(302)
                self.send_header("Location", "/ik")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if path in ASSETS:
                name, ctype = ASSETS[path]
                return self.file(STATIC / name, ctype)
            if path == "/static/ernasalogo.png" and LOGO.exists():
                return self.file(LOGO, "image/png")
            if path == "/ik":
                return self.file(STATIC / PAGES["hr"], "text/html; charset=utf-8")
            if re.fullmatch(r"/aday/" + TOKEN, path):
                return self.file(STATIC / PAGES["candidate"], "text/html; charset=utf-8")
            if path == "/api/saglik":
                return self.json({"ok": True, "pilot": PILOT_ID, "environment": "pilot"})
            if path == "/api/katalog":
                return self.json(catalog.catalog_payload())
            m = re.fullmatch(r"/api/aday/" + TOKEN + r"/(durum|modul/(\w+))", path)
            if m:
                cand = app.store.candidate_by_token(m.group(1))
                if not cand:
                    return self.error(404, "Bağlantı geçersiz veya iptal edilmiş.")
                if m.group(3):
                    if m.group(3) not in content.MODULE_IDS:
                        return self.error(404, "Modül bulunamadı.")
                    return self.json(content.public_module(m.group(3), cand["seed"]))
                return self.json(self.candidate_view(cand))
            if path == "/api/ik/oturum":
                csrf = self.hr_csrf()
                return self.json({"authenticated": bool(csrf), "csrf": csrf, "login_enabled": len(app.hr_password) >= 12,
                                  "pilot": PILOT_ID, "ai_mode_default": ai.configured_mode()})
            if path == "/api/ik/adaylar":
                if not self.require_hr():
                    return
                cands = app.store.candidates()
                return self.json({"candidates": cands, "stage_plan": STAGE_PLAN, "summary": self.stage_summary(cands)})
            m = re.fullmatch(r"/api/ik/aday/(\d+)/detay", path)
            if m:
                if not self.require_hr():
                    return
                cid = int(m.group(1))
                app.store.refresh(cid)
                sim = app.store.simulation(cid)
                transcripts = None
                if sim:
                    transcripts = {k: [{"from": x["from"], "kind": x["kind"], "text": x["text"], "at": engine.iso(x["at"]),
                                        "mode": x.get("mode")} for x in v["messages"]] for k, v in sim["cases"].items()}
                return self.json({"report": app.store.report(cid), "progress": app.store.progress(cid),
                                  "transcripts": transcripts, "events": app.store.events(cid)})
            if path == "/api/ik/rapor.csv":
                if not self.require_hr():
                    return
                return self.csv_export()
            self.error(404, "Bulunamadı.")

        def route_post(self, path):
            m = re.fullmatch(r"/api/aday/" + TOKEN + r"/(.+)", path)
            if m:
                cand = app.store.candidate_by_token(m.group(1))
                if not cand:
                    return self.error(404, "Bağlantı geçersiz veya iptal edilmiş.")
                return self.candidate_post(cand, m.group(2), self.body())
            if path == "/api/ik/giris":
                ip = self.client_address[0]
                if len(app.hr_password) < 12:
                    return self.error(503, "İK girişi yapılandırılmadı (WORKSIM_HR_PASSWORD en az 12 karakter).")
                if app.limiter.blocked(ip):
                    return self.error(429, "Çok fazla deneme. 10 dakika sonra tekrar deneyin.")
                if not hmac.compare_digest(str(self.body().get("password", "")).encode(), app.hr_password.encode()):
                    app.limiter.fail(ip)
                    return self.error(401, "Parola hatalı.")
                token, csrf = app.store.hr_login()
                flags = "; Secure" if app.secure_cookie else ""
                return self.json({"ok": True, "csrf": csrf},
                                 extra={"Set-Cookie": f"ws_hr={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800{flags}"})
            if path == "/api/ik/cikis":
                app.store.hr_logout(self.cookie("ws_hr"))
                return self.json({"ok": True}, extra={"Set-Cookie": "ws_hr=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
            if path == "/api/ik/atama":
                if not self.require_hr(write=True):
                    return
                data = self.body()
                cid, token = app.store.assign(data.get("name"), data.get("email"), data.get("cohort"), "hr", ai.configured_mode())
                return self.json({"id": cid, "link": f"/aday/{token}"}, 201)
            m = re.fullmatch(r"/api/ik/aday/(\d+)/iptal", path)
            if m:
                if not self.require_hr(write=True):
                    return
                app.store.revoke(int(m.group(1)), "hr")
                return self.json({"ok": True})
            self.error(404, "Bulunamadı.")

        # ---------------------------------------------------------- aday
        def candidate_view(self, cand):
            state = app.store.refresh(cand["id"])
            now = app.store.clock()
            prog = app.store.progress(cand["id"])
            for m in prog:
                if m["quiz_result"]:
                    m["quiz_result"] = {"score": m["quiz_result"]["score"], "correct": m["quiz_result"]["correct"],
                                        "total": m["quiz_result"]["total"], "detail": m["quiz_result"]["detail"]}
            rep = app.store.report(cand["id"])
            return {"name": cand["name"], "cohort": cand["cohort"], "pilot": PILOT_ID,
                    "modules": prog, "training_complete": all(m["completed"] for m in prog),
                    "simulation": engine.public_state(state, now) if state else None,
                    "simulation_minutes": SIM_MINUTES, "case_count": len(CASES),
                    "feedback": engine.candidate_feedback(rep) if rep else None,
                    "catalog": catalog.catalog_payload()}

        def candidate_post(self, cand, sub, data):
            m = re.fullmatch(r"modul/(\w+)/(isaret|sinav)", sub)
            if m:
                mid = m.group(1)
                if m.group(2) == "isaret":
                    app.store.mark(cand["id"], mid, str(data.get("what")))
                    return self.json({"ok": True})
                answers = data.get("answers")
                if not isinstance(answers, dict):
                    raise ValueError("Cevaplar eksik.")
                clean = {str(k): v for k, v in answers.items() if isinstance(v, int) and not isinstance(v, bool)}
                result = app.store.submit_quiz(cand["id"], mid, clean)
                return self.json(result)
            if sub == "simulasyon/baslat":
                app.store.start_simulation(cand)
                return self.json(self.candidate_view(cand))
            m = re.fullmatch(r"simulasyon/([ABC])/(open|question|need|package|offer|objection_reply|closing)", sub)
            if m:
                app.store.act(cand, m.group(1), m.group(2), data, app.ai_caller)
                return self.json(self.candidate_view(cand))
            self.error(404, "Bulunamadı.")

        # ---------------------------------------------------------- İK
        def stage_summary(self, cands):
            active = [c for c in cands if not c["revoked"]]
            return {"total": len(active), **{s["id"]: sum(c["stages"][s["id"]] for c in active) for s in STAGE_PLAN}}

        def csv_export(self):
            out = io.StringIO()
            w = csv.writer(out, delimiter=";")
            labels = list(engine.COMPETENCIES.values())
            w.writerow(["Aday", "Kohort", "Eğitim ort.", *[f"Sınav: {m}" for m in content.MODULE_IDS], *labels, "Genel", "Uyum uyarıları"])
            for c in app.store.candidates():
                if c["revoked"]:
                    continue
                rep = c.get("report") or {}
                comps = rep.get("competencies", {})
                w.writerow([c["name"], c["cohort"], c["training"]["average"],
                            *[m["score"] for m in c["training"]["modules"]],
                            *[comps.get(k, {}).get("score") for k in engine.COMPETENCIES], rep.get("overall"),
                            " | ".join(rep.get("compliance_flags", []))])
            body = ("﻿" + out.getvalue()).encode()
            self._headers(200, "text/csv; charset=utf-8", len(body),
                          {"Content-Disposition": 'attachment; filename="worksim-pilot-rapor.csv"'})
            self.wfile.write(body)

    return Handler


def serve(host="127.0.0.1", port=8090, app=None):
    app = app or App()
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    return httpd


def main():
    parser = argparse.ArgumentParser(description="ERNASA WORKSIM pilot sunucusu")
    parser.add_argument("--host", default=os.getenv("WORKSIM_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8090")))
    args = parser.parse_args()
    app = App()
    if len(app.hr_password) < 12:
        print("UYARI: WORKSIM_HR_PASSWORD en az 12 karakter değil; İK paneline giriş kapalı.")
    print(f"WORKSIM pilot · veri: {app.store.path} · müşteri modu: {ai.configured_mode()} · http://{args.host}:{args.port}/ik")
    serve(args.host, args.port, app).serve_forever()


if __name__ == "__main__":
    main()
