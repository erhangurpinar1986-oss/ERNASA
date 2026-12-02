"""CONTROL köprüsü · İK bildirim alıcıları: yalnız aynı firmanın aktif İK yöneticileri, yalnız güncel yetkiyle."""
from control import app as control_app
from control import ik_bridge


def test_hr_recipients_are_tenant_scoped_and_version_checked(tmp_path, monkeypatch):
    path = tmp_path / "control.db"
    control_app.init(path)
    db = control_app.connect(path)
    db.execute("INSERT INTO companies(id,name,status) VALUES(1,'Firma A','Aktif'),(2,'Firma B','Aktif')")
    users = [(10, "yonetici@a.test", "supervisor", 1, 1, "supervisor"), (11, "ik.mudur@a.test", "staff", 1, 1, "hr_manager"),
             (12, "personel@a.test", "staff", 1, 1, "hr_staff"), (13, "pasif@a.test", "staff", 1, 0, "hr_manager"),
             (20, "baska@b.test", "staff", 2, 1, "hr_manager")]
    for uid, email, role, company, active, ik_role in users:
        db.execute("INSERT INTO users(id,email,name,secret,role,company_id,active) VALUES(?,?,?,?,?,?,?)",
                   (uid, email, email, "x", role, company, active))
        db.execute("INSERT INTO ik_user_roles(user_id,role,version) VALUES(?,?,?)", (uid, ik_role, "v" + str(uid)))
    db.commit()
    monkeypatch.setattr(ik_bridge, "active_portal", lambda db, slug: {"id": 1, "name": "Firma A", "version": "p"})
    ok = ik_bridge.respond(db, {"operation": "hr_recipients", "slug": "a", "id": "11", "version": "pv11"}, None)
    assert sorted(u["email"] for u in ok["users"]) == ["ik.mudur@a.test", "yonetici@a.test"]
    assert ik_bridge.respond(db, {"operation": "hr_recipients", "slug": "a", "id": "11", "version": "eski"}, None) == {}
    assert ik_bridge.respond(db, {"operation": "hr_recipients", "slug": "a", "id": "12", "version": "pv12"}, None) == {}
    assert ik_bridge.respond(db, {"operation": "hr_recipients", "slug": "a", "id": "20", "version": "pv20"}, None) == {}
