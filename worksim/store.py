"""WORKSIM pilotunun ayrı veri deposu.

Varsayılan dosya ``.worksim-pilot/worksim_pilot.db`` (``WORKSIM_DB_PATH`` ile değiştirilir).
Canlı ERNASA PostgreSQL/SQLite veritabanına bağlanılmaz; ``DATABASE_URL`` gibi canlı
bağlantı değişkenleri okunmaz. Bütün tablolar ``ws_`` önekiyle bu ayrı dosyada tutulur.
"""
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from . import content, engine

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / ".worksim-pilot" / "worksim_pilot.db"
LIVE_MARKERS = ("ernasa.db", "control.db")
_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS ws_candidates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  token_hash TEXT UNIQUE NOT NULL,
  seed TEXT NOT NULL,
  name TEXT NOT NULL,
  email TEXT,
  cohort TEXT NOT NULL,
  customer_mode TEXT NOT NULL,
  environment TEXT NOT NULL DEFAULT 'pilot',
  created_at REAL NOT NULL,
  created_by TEXT NOT NULL,
  revoked_at REAL
);
CREATE TABLE IF NOT EXISTS ws_module_progress (
  candidate_id INTEGER NOT NULL REFERENCES ws_candidates(id),
  module_id TEXT NOT NULL,
  listened_at REAL,
  summary_read_at REAL,
  quiz_submitted_at REAL,
  quiz_score INTEGER,
  quiz_result TEXT,
  PRIMARY KEY (candidate_id, module_id)
);
CREATE TABLE IF NOT EXISTS ws_simulations (
  candidate_id INTEGER PRIMARY KEY REFERENCES ws_candidates(id),
  started_at REAL NOT NULL,
  finished_at REAL,
  state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ws_reports (
  candidate_id INTEGER PRIMARY KEY REFERENCES ws_candidates(id),
  generated_at REAL NOT NULL,
  report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ws_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  candidate_id INTEGER,
  at REAL NOT NULL,
  actor TEXT NOT NULL,
  kind TEXT NOT NULL,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS ws_hr_sessions (
  token_hash TEXT PRIMARY KEY,
  csrf TEXT NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL
);
"""


class NotAllowed(Exception):
    pass


def db_path():
    path = Path(os.getenv("WORKSIM_DB_PATH") or DEFAULT_PATH)
    if path.name in LIVE_MARKERS:
        raise RuntimeError("WORKSIM pilotu canlı ERNASA veritabanı dosyasını kullanamaz.")
    return path


def connect(path=None):
    path = Path(path or db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    return db


def init(path=None):
    with closing(connect(path)) as db, db:
        db.executescript(SCHEMA)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path=None, clock=time.time):
        self.path = Path(path or db_path())
        self.clock = clock
        init(self.path)

    def _db(self):
        return closing(connect(self.path))

    def _event(self, db, candidate_id, actor, kind, detail=None):
        db.execute("INSERT INTO ws_events(candidate_id, at, actor, kind, detail) VALUES (?,?,?,?,?)",
                   (candidate_id, self.clock(), actor, kind, json.dumps(detail, ensure_ascii=False) if detail else None))

    # ----------------------------------------------------------------- atama (İK)
    def assign(self, name, email, cohort, actor, customer_mode):
        name = (name or "").strip()
        if not 2 <= len(name) <= 120:
            raise ValueError("Aday adı 2–120 karakter olmalı.")
        email = (email or "").strip() or None
        if email and ("@" not in email or len(email) > 200):
            raise ValueError("Geçerli bir e-posta girin veya boş bırakın.")
        token = secrets.token_urlsafe(24)
        with _LOCK, self._db() as db, db:
            cur = db.execute("""INSERT INTO ws_candidates(token_hash, seed, name, email, cohort, customer_mode, created_at, created_by)
                                VALUES (?,?,?,?,?,?,?,?)""",
                             (digest(token), secrets.token_hex(8), name, email, (cohort or "Pilot 5–6 Aralık 2026").strip()[:80],
                              customer_mode, self.clock(), actor))
            self._event(db, cur.lastrowid, actor, "assigned", {"cohort": cohort, "customer_mode": customer_mode})
        return cur.lastrowid, token

    def revoke(self, candidate_id, actor):
        with _LOCK, self._db() as db, db:
            db.execute("UPDATE ws_candidates SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (self.clock(), candidate_id))
            self._event(db, candidate_id, actor, "revoked")

    def candidate_by_token(self, token):
        if not token or len(token) > 100:
            return None
        with self._db() as db:
            row = db.execute("SELECT * FROM ws_candidates WHERE token_hash=? AND revoked_at IS NULL", (digest(token),)).fetchone()
        return dict(row) if row else None

    # ----------------------------------------------------------------- eğitim
    def progress(self, candidate_id):
        with self._db() as db:
            rows = {r["module_id"]: dict(r) for r in db.execute("SELECT * FROM ws_module_progress WHERE candidate_id=?", (candidate_id,))}
        out = []
        for mid in content.MODULE_IDS:
            r = rows.get(mid, {})
            out.append({"id": mid, "title": content.module(mid)["title"],
                        "listened": bool(r.get("listened_at")), "summary_read": bool(r.get("summary_read_at")),
                        "quiz_submitted": bool(r.get("quiz_submitted_at")), "quiz_score": r.get("quiz_score"),
                        "completed": bool(r.get("listened_at") and r.get("summary_read_at") and r.get("quiz_submitted_at")),
                        "quiz_result": json.loads(r["quiz_result"]) if r.get("quiz_result") else None})
        return out

    def training_complete(self, candidate_id):
        return all(m["completed"] for m in self.progress(candidate_id))

    def mark(self, candidate_id, module_id, what):
        if module_id not in content.MODULE_IDS or what not in ("listened", "summary_read"):
            raise ValueError("Geçersiz modül veya işlem.")
        col = "listened_at" if what == "listened" else "summary_read_at"
        with _LOCK, self._db() as db, db:
            db.execute("INSERT OR IGNORE INTO ws_module_progress(candidate_id, module_id) VALUES (?,?)", (candidate_id, module_id))
            db.execute(f"UPDATE ws_module_progress SET {col}=COALESCE({col}, ?) WHERE candidate_id=? AND module_id=?",
                       (self.clock(), candidate_id, module_id))
            self._event(db, candidate_id, "candidate", what, {"module": module_id})

    def submit_quiz(self, candidate_id, module_id, answers):
        if module_id not in content.MODULE_IDS:
            raise ValueError("Geçersiz modül.")
        with _LOCK, self._db() as db, db:
            row = db.execute("SELECT * FROM ws_module_progress WHERE candidate_id=? AND module_id=?", (candidate_id, module_id)).fetchone()
            if not row or not row["listened_at"] or not row["summary_read_at"]:
                raise NotAllowed("Sınavdan önce sesli anlatımı dinleyin ve yazılı özeti okuyun.")
            if row["quiz_submitted_at"]:
                raise NotAllowed("Bu modülün sınavı tek denemeliktir ve zaten gönderildi.")
            result = content.grade(module_id, answers)
            db.execute("UPDATE ws_module_progress SET quiz_submitted_at=?, quiz_score=?, quiz_result=? WHERE candidate_id=? AND module_id=?",
                       (self.clock(), result["score"], json.dumps(result, ensure_ascii=False), candidate_id, module_id))
            self._event(db, candidate_id, "candidate", "quiz_submitted", {"module": module_id, "score": result["score"]})
        return result

    # ----------------------------------------------------------------- simülasyon
    def simulation(self, candidate_id):
        with self._db() as db:
            row = db.execute("SELECT state FROM ws_simulations WHERE candidate_id=?", (candidate_id,)).fetchone()
        return json.loads(row["state"]) if row else None

    def start_simulation(self, candidate):
        if not self.training_complete(candidate["id"]):
            raise NotAllowed("WORKSIM, dört eğitim modülü tamamlanmadan açılmaz.")
        with _LOCK, self._db() as db, db:
            row = db.execute("SELECT state FROM ws_simulations WHERE candidate_id=?", (candidate["id"],)).fetchone()
            if row:
                return json.loads(row["state"])
            state = engine.new_state(self.clock(), candidate["customer_mode"])
            db.execute("INSERT INTO ws_simulations(candidate_id, started_at, state) VALUES (?,?,?)",
                       (candidate["id"], state["started_at"], json.dumps(state, ensure_ascii=False)))
            self._event(db, candidate["id"], "candidate", "simulation_started", {"mode": state["mode"]})
        return state

    def _save_sim(self, db, candidate_id, state):
        db.execute("UPDATE ws_simulations SET state=?, finished_at=? WHERE candidate_id=?",
                   (json.dumps(state, ensure_ascii=False), state.get("finished_at"), candidate_id))

    def act(self, candidate, case_id, action, payload, caller=None):
        with _LOCK:
            state = self.simulation(candidate["id"])
            if state is None:
                raise NotAllowed("Simülasyon başlatılmadı.")
            now = self.clock()
            engine.act(state, case_id, action, payload or {}, now, caller)
            with self._db() as db, db:
                self._save_sim(db, candidate["id"], state)
                self._event(db, candidate["id"], "candidate", f"sim_{action}", {"case": case_id})
            if state.get("finished_at"):
                self.ensure_report(candidate["id"])
        return state

    def refresh(self, candidate_id):
        """Süresi dolan simülasyonu kapatır ve raporu üretir (sayfa veya İK paneli açıldığında)."""
        with _LOCK:
            state = self.simulation(candidate_id)
            if state is None:
                return None
            now = self.clock()
            if not state.get("finished_at") and engine.is_finished(state, now):
                engine.finalize(state, now)
                with self._db() as db, db:
                    self._save_sim(db, candidate_id, state)
                    self._event(db, candidate_id, "system", "simulation_finalized")
            if state.get("finished_at"):
                self.ensure_report(candidate_id)
            return state

    def training_summary(self, candidate_id):
        prog = self.progress(candidate_id)
        scores = [m["quiz_score"] for m in prog if m["quiz_score"] is not None]
        return {"modules": [{"id": m["id"], "title": m["title"], "score": m["quiz_score"], "completed": m["completed"]} for m in prog],
                "average": round(sum(scores) / len(scores)) if scores else None}

    def ensure_report(self, candidate_id):
        with _LOCK, self._db() as db, db:
            row = db.execute("SELECT report FROM ws_reports WHERE candidate_id=?", (candidate_id,)).fetchone()
            if row:
                return json.loads(row["report"])
            sim = db.execute("SELECT state FROM ws_simulations WHERE candidate_id=?", (candidate_id,)).fetchone()
            state = json.loads(sim["state"])
            rep = engine.report(state, self.training_summary(candidate_id))
            db.execute("INSERT INTO ws_reports(candidate_id, generated_at, report) VALUES (?,?,?)",
                       (candidate_id, self.clock(), json.dumps(rep, ensure_ascii=False)))
            self._event(db, candidate_id, "system", "report_generated", {"overall": rep["overall"]})
        return rep

    def report(self, candidate_id):
        with self._db() as db:
            row = db.execute("SELECT generated_at, report FROM ws_reports WHERE candidate_id=?", (candidate_id,)).fetchone()
        if not row:
            return None
        rep = json.loads(row["report"])
        rep["generated_at"] = engine.iso(row["generated_at"])
        return rep

    # ----------------------------------------------------------------- İK görünümü
    def stages(self, candidate_id):
        prog = self.progress(candidate_id)
        state = self.refresh(candidate_id)
        rep = self.report(candidate_id)
        return {
            "training_done": all(m["completed"] for m in prog),
            "quizzes_scored": all(m["quiz_score"] is not None for m in prog),
            "simulation_done": bool(state and state.get("finished_at")),
            "report_ready": rep is not None,
            "modules_done": sum(m["completed"] for m in prog),
            "simulation_started": state is not None,
        }

    def candidates(self):
        with self._db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM ws_candidates ORDER BY id")]
        out = []
        for r in rows:
            item = {k: r[k] for k in ("id", "name", "email", "cohort", "customer_mode", "environment")}
            item.update(created_at=engine.iso(r["created_at"]), revoked=bool(r["revoked_at"]))
            if not r["revoked_at"]:
                item["stages"] = self.stages(r["id"])
                item["training"] = self.training_summary(r["id"])
                rep = self.report(r["id"])
                item["report"] = rep
            out.append(item)
        return out

    def events(self, candidate_id, limit=200):
        with self._db() as db:
            return [{"at": engine.iso(r["at"]), "actor": r["actor"], "kind": r["kind"],
                     "detail": json.loads(r["detail"]) if r["detail"] else None}
                    for r in db.execute("SELECT * FROM ws_events WHERE candidate_id=? ORDER BY id DESC LIMIT ?", (candidate_id, limit))]

    # ----------------------------------------------------------------- İK oturumu
    def hr_login(self, ttl=8 * 3600):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with _LOCK, self._db() as db, db:
            db.execute("DELETE FROM ws_hr_sessions WHERE expires_at < ?", (self.clock(),))
            db.execute("INSERT INTO ws_hr_sessions VALUES (?,?,?,?)", (digest(token), csrf, self.clock(), self.clock() + ttl))
            self._event(db, None, "hr", "hr_login")
        return token, csrf

    def hr_session(self, token):
        if not token:
            return None
        with self._db() as db:
            row = db.execute("SELECT csrf FROM ws_hr_sessions WHERE token_hash=? AND expires_at > ?", (digest(token), self.clock())).fetchone()
        return row["csrf"] if row else None

    def hr_logout(self, token):
        with _LOCK, self._db() as db, db:
            db.execute("DELETE FROM ws_hr_sessions WHERE token_hash=?", (digest(token or ""),))
