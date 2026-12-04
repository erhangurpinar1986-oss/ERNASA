from services import parser
import control_integration as portal_access
import recruitment
import portal_interviews
import partner_interview
import academy_audio
import academy_assignments
import academy_video
import academy_results
import boru_product_api
import ernasa_training
import candidate_experience
import ats
import ats_candidate_delete
import ats_candidate_contact
import flow_delivery_log
import hr_flow_cancellations
import ats_cv_import
import ik_cv_invites
from services import invite_email
import interview_assessments
import selin_workflow
import hr_flow_evidence
import hr_flow_contacts
import hr_flow_booking
import hr_flow_screening
import hr_flow_decisions
import hr_flow_automation
import ats_public_cv
import ats_workflow
import ats_upload_queue
import ats_matching
import demo_requests
import bulk_messages
from contextlib import asynccontextmanager, closing, nullcontext
import asyncio
from control import render_gateway
from control.interview_templates import PARTNER_INTRODUCTION_LIMIT, snapshot_question_count
from base64 import b64encode
from xml.sax.saxutils import escape
from pathlib import Path
from uuid import uuid4
from services.cv_service import extract_text
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from fastapi import FastAPI, File, HTTPException, UploadFile,Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse,RedirectResponse,JSONResponse,Response,HTMLResponse
from database import initialize_database, get_connection
from services.candidate_service import create_interview_identity
from fastapi.staticfiles import StaticFiles
from services.ai_service import AIBusyError, generate_interview_question, generate_job_fit_analysis
import os
import json
import secrets
import hmac
import hashlib
from fastapi import Depends
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi import Request, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from fastapi.responses import StreamingResponse
from reportlab.platypus import Spacer
import recruitment_pdf
from io import BytesIO


from starlette.middleware.base import BaseHTTPMiddleware

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        from fastapi.responses import Response
        from urllib.parse import unquote

        protected_html = {
            "aday-takip.html",
            "ernasa_1_1_panel.html",
            "ernasa_1_1_panel_duzeltilmis.html",
            "ernasa_v5_hazir.html",
            "ernasa_v5_ik.html",
            "ernasa_v5_ik_shield_backup.html",
            "ik.html",
            "ik_yedek.html",
            "index_yedek.html",
            "ik_yedek.css",
            "ik_yedek.js",
            "script_yedek.js",
            "style_yedek.css",
        }

        request_path = unquote(request.scope.get("path", ""))

        if request_path.startswith(("/platform", "/api/platform")):
            try:
                if portal_access.portal_for(request):
                    return JSONResponse({"detail": "Adres bulunamadı."}, status_code=404)
            except HTTPException as error:
                return JSONResponse({"detail": error.detail}, status_code=error.status_code)

        if request_path.lower().startswith("/static/"):
            filename = request_path.rsplit("/", 1)[-1].lower()

            if (
                filename in protected_html
                or ".bak" in filename
            ):
                return Response(
                    status_code=403,
                    headers={
                        "X-Content-Type-Options": "nosniff",
                        "X-Frame-Options": "DENY",
                        "Referrer-Policy": "strict-origin-when-cross-origin",
                    }
                )

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), payment=(), usb=()")
        forwarded_proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        if os.getenv("RENDER") == "true" and forwarded_proto == "https":
            # One year, this host only: no includeSubDomains/preload until every subdomain is HTTPS-verified.
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if os.getenv("ERNASA_IK_LOCAL_PREVIEW") == "1":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
            )
        if request_path.startswith(("/api/", "/ik", "/aday-takip", "/interview/")):
            response.headers["Cache-Control"] = "private, no-store"
        return response


@asynccontextmanager
async def lifespan(_app):
    # Isolated training schemas: do not modify existing candidate/interview data.
    ernasa_training.initialize_schema()
    candidate_experience.initialize_schema()
    academy_audio.initialize_schema()
    academy_assignments.initialize_schema()
    academy_video.initialize_schema()
    academy_results.initialize_schema()
    selin_workflow.initialize_schema()
    ats_public_cv.initialize_schema()
    hr_flow_contacts.initialize_schema()
    hr_flow_screening.initialize_schema()
    hr_flow_decisions.initialize_schema()
    hr_flow_automation.initialize_schema()
    bulk_messages.initialize_schema()  # Toplu aday iletişimi: yalnız ek tablolar (idempotent)
    # 02.12.2026: geçmiş aday randevu iptallerinin süreç kaydı + Kaan Sert adaylıktan çekilme (idempotent).
    import hr_flow_datafix_20261202
    datafix = await asyncio.to_thread(hr_flow_datafix_20261202.apply)
    print("ERNASA_FLOW_DATAFIX_20261202 " + json.dumps(datafix, ensure_ascii=True, sort_keys=True), flush=True)
    # Explicit, one-time ERNASA education demo cleanup. Never enabled by default.
    if os.getenv("ERNASA_TRAINING_DEMO_CLEANUP") == "keep-merve-20261120":
        import training_demo_cleanup_20261120
        cleanup_result = await asyncio.to_thread(training_demo_cleanup_20261120.cleanup)
        print("ERNASA_TRAINING_DEMO_CLEANUP " + json.dumps(cleanup_result,ensure_ascii=True,sort_keys=True),flush=True)
    if os.getenv("ERNASA_ATS_DEMO_CLEANUP") == "four-demo-applicants-20261120":
        import ats_demo_cleanup_20261120
        result = await asyncio.to_thread(ats_demo_cleanup_20261120.cleanup)
        print("ERNASA_ATS_DEMO_CLEANUP " + json.dumps(result,ensure_ascii=True,sort_keys=True),flush=True)
    # Explicit, one-time live cleanup. The fixed snapshot and archive guards
    # abort without deleting if the targeted company data have changed.
    if os.getenv("ERNASA_IK_DEMO_CLEANUP") == "keep-merve-20261120":
        import ik_demo_cleanup_20261120
        outcome = await asyncio.to_thread(ik_demo_cleanup_20261120.cleanup)
        print("ERNASA_IK_DEMO_CLEANUP " + json.dumps(outcome,ensure_ascii=True,sort_keys=True),flush=True)
    # Read-only sender-domain diagnostic where supported; never send email at startup.
    # A restricted sending-only Resend API key may disallow domain listing.
    try:
        domain_diagnostic = await asyncio.to_thread(invite_email.inspect_sender_domain)
        print("ERNASA_EMAIL_PROVIDER_DIAGNOSTIC " + json.dumps(
            domain_diagnostic,ensure_ascii=True,sort_keys=True), flush=True)
    except Exception:
        print("ERNASA_EMAIL_PROVIDER_DIAGNOSTIC probe_unavailable",flush=True)
    stop = asyncio.Event()
    selftest = None
    if os.getenv("ERNASA_ACADEMY_AI_SELFTEST") in ("synthetic-v10-free-20261203", "synthetic-v10-20261202"):
        # Akademi V10 (adaylara kapalı): gerçek OpenAI + Türkçe döküm doğrulaması YALNIZ sentetik veriyle.
        import academy_v10_selftest

        async def _academy_v10_selftest():
            try:
                result = await asyncio.to_thread(academy_v10_selftest.run)
            except Exception as error:
                result = {"error": type(error).__name__}
            print("ERNASA_ACADEMY_V10_SELFTEST " + json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
        selftest = asyncio.create_task(_academy_v10_selftest())
    if os.getenv("ERNASA_ACADEMY_AI_SELFTEST") == "synthetic-20261202":
        # Akademi V9 canlıya geçiş: gerçek AI servislerinin SENTETİK veriyle tek seferlik doğrulaması
        # (veritabanına yazmaz, e-posta göndermez; açılışı bekletmez).
        import academy_ai_selftest

        async def _academy_selftest():
            try:
                result = await asyncio.to_thread(academy_ai_selftest.run)
            except Exception as error:
                result = {"error": type(error).__name__}
            print("ERNASA_ACADEMY_AI_SELFTEST " + json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
        selftest = asyncio.create_task(_academy_selftest())
    with render_gateway.start_control() as control_server:
        _app.state.control_server = control_server
        workers = [
            asyncio.create_task(ats_upload_queue.worker(UPLOAD_DIRECTORY,stop)),
            asyncio.create_task(hr_flow_screening.worker(UPLOAD_DIRECTORY,stop)),
            asyncio.create_task(hr_flow_booking.worker(start_booked_flow,stop)),
            asyncio.create_task(interview_assessments.worker(generate_job_fit_analysis,stop)),
            asyncio.create_task(selin_workflow.worker(stop)),
            asyncio.create_task(hr_flow_automation.worker(stop)),
            asyncio.create_task(bulk_messages.worker(stop)),
            asyncio.create_task(academy_results.worker(stop)),
        ]
        try:
            yield
        finally:
            stop.set()
            await asyncio.gather(*workers)


app = FastAPI(
    title="ERNASA API",
    description="Yapay Zekâ Destekli İnsan Kaynakları Asistanı",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(SecurityHeadersMiddleware)
app.include_router(ernasa_training.router)
app.include_router(candidate_experience.router)
app.include_router(academy_audio.router)
app.include_router(demo_requests.router)
app.include_router(academy_assignments.router)
app.include_router(academy_video.router)
app.include_router(academy_results.router)
import academy_v10  # noqa: E402  V10: bayrak kapalıyken uç noktalar 404 döner
import academy_v10_lab
app.include_router(academy_v10_lab.router)  # /v10/lab ve /v10/plan, genel /v10/{kind} yolundan önce
app.include_router(academy_v10.router)
if boru_product_api.router is not None:  # BÖRÜ salt okunur toplam API'si (varsayılan kapalı)
    app.include_router(boru_product_api.router)


@app.exception_handler(AIBusyError)
async def ai_busy_handler(request, error):
    """Eşzamanlı AI çağrı sınırı doluysa açık 503 (mülakat durumu korunur; aday tekrar deneyebilir)."""
    return JSONResponse(status_code=503, content={"detail": str(error)}, headers={"Retry-After": "30"})

@app.middleware("http")
async def route_control(request: Request, call_next):
    server = getattr(app.state,"control_server",None)
    path = request.scope["path"]
    if server and (path == "/control" or path.startswith("/control/")):
        return await render_gateway.forward(request,server)
    return await call_next(request)

security = HTTPBasic()
IK_SESSION_SECRET = os.getenv("IK_SESSION_SECRET", "")

from shield_sessions import (
    create_ik_session,
    verify_ik_session,
    revoke_ik_session
)
from shield_rate_limit import get_login_identity, hash_login_identity, check_login_limit, register_failed_login_atomically


def require_ik_session(request: Request) -> portal_access.Actor:
    """Require a valid HR session and protect state-changing requests."""
    portal = portal_access.portal_for(request)
    if portal:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            portal_access.check_origin(request, portal)
        actor = portal_access.session_actor(request, portal)
        if not actor:
            raise HTTPException(401, "Firma oturumu gerekli.")
        return actor
    session_value = request.cookies.get("ernasa_ik_session", "")

    if not verify_ik_session(session_value):
        raise HTTPException(
            status_code=401,
            detail="IK oturumu gerekli. Lutfen yeniden giris yapin."
        )

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin", "")
        allowed_origins = {
            "https://ernasa.com",
            "https://www.ernasa.com",
            "http://127.0.0.1:8081",
            "http://localhost:8081",
        }
        allowed_origins.add(legacy_ik_origin())

        if origin not in allowed_origins:
            raise HTTPException(
                status_code=403,
                detail="Guvenlik kontrolu: Gecersiz istek kaynagi."
            )

    return portal_access.Actor()



def verify_ik_login(
    credentials: HTTPBasicCredentials = Depends(security)
):
    correct_username = os.getenv("IK_USERNAME", "")
    correct_password = os.getenv("IK_PASSWORD", "")

    username_ok = secrets.compare_digest(
        credentials.username,
        correct_username
    )

    password_ok = secrets.compare_digest(
        credentials.password,
        correct_password
    )

    if not (username_ok and password_ok):
        raise HTTPException(
            status_code=401,
            detail="Kullanıcı adı veya şifre hatalı.",
            headers={"WWW-Authenticate": "Basic"},
        )

    return credentials.username
initialize_database()
app.add_middleware(
    CORSMiddleware,
allow_origins=[
    "http://localhost:5500",
    "http://127.0.0.1:5500",
    "https://ernasa.com",
    "https://www.ernasa.com",
],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app.mount(
    "/assets",
    StaticFiles(directory=FRONTEND_DIR / "assets"),
    name="assets"
)

app.mount(
    "/static",
    StaticFiles(directory=FRONTEND_DIR),
    name="static"
)
app.mount(
    "/corporate",
    StaticFiles(directory=FRONTEND_DIR / "corporate", html=True),
    name="corporate"
)

UPLOAD_DIRECTORY = Path(os.getenv("ERNASA_IK_UPLOAD_DIRECTORY") or "uploads")
UPLOAD_DIRECTORY.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx"}
MAX_FILE_SIZE = 10 * 1024 * 1024

@app.get("/ik-giris")
def open_hr_login(request: Request):
    portal = portal_access.portal_for(request)
    if portal and not portal_access.control_call(portal, 'resolve'):
        raise HTTPException(403, "Firma portalı şu anda kullanıma kapalı.")
    return FileResponse(FRONTEND_DIR / "login.html")


def legacy_ik_origin():
    if os.getenv("ERNASA_IK_LOCAL_PREVIEW") == "1":
        port = os.getenv("ERNASA_IK_PORTAL_PORT")
        if port:
            return f"http://127.0.0.1:{port}"
    return 'http://127.0.0.1:8081' if os.getenv('RENDER') is None else 'https://ernasa.com'

@app.post("/api/ik-login")
def ik_login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    new_password: str = Form(default=""),
):
    portal = portal_access.portal_for(request)
    if portal:
        portal_access.check_origin(request, portal)
        ip_hash = hash_login_identity(f"{portal.slug}:{get_login_identity(request)}")
        if check_login_limit(ip_hash):
            raise HTTPException(429, "Çok fazla giriş denemesi.")
        identity = {}
        if len(new_password) > 128:
            raise HTTPException(400, "Yeni parola 12–128 karakter olmalıdır.")
        if len(username) <= 254 and len(password) <= 128:
            identity = portal_access.control_call(portal, 'login', email=username.strip().lower(),
                                                  password=password, new_password=new_password)
        if identity.get('role') not in portal_access.STAFF_ROLES:
            register_failed_login_atomically(ip_hash)
            raise HTTPException(401, "Firma hesabı veya erişim bilgileri geçersiz.")
        if identity.get('must_change_password'):
            return JSONResponse({"success": False, "password_change_required": True})
        response = JSONResponse({"success": True})
        response.set_cookie(portal_access.COOKIE, portal_access.new_session(portal, identity),
                            httponly=True, secure=portal.origin.startswith('https://'), samesite='strict', max_age=28800)
        return response
    allowed_origins = {
        "https://ernasa.com",
        "https://www.ernasa.com",
        "http://127.0.0.1:8081",
        "http://localhost:8081",
    }
    allowed_origins.add(legacy_ik_origin())

    origin = request.headers.get("origin", "")

    if origin not in allowed_origins:
        raise HTTPException(
            status_code=403,
            detail="Guvenlik kontrolu: Gecersiz giris kaynagi."
        )

    correct_username = os.getenv("IK_USERNAME", "")
    correct_password = os.getenv("IK_PASSWORD", "")

    if not correct_username or not correct_password:
        raise HTTPException(
            status_code=503,
            detail="IK giris sistemi yapilandirilmamis."
        )

    username_ok = secrets.compare_digest(
        username,
        correct_username
    )

    password_ok = secrets.compare_digest(
        password,
        correct_password
    )

    ip_hash = hash_login_identity(get_login_identity(request))

    if check_login_limit(ip_hash):
        raise HTTPException(
            status_code=429,
            detail="Cok fazla hatali giris. 15 dakika sonra tekrar deneyin."
        )

    if not (username_ok and password_ok):
        if register_failed_login_atomically(ip_hash):
            raise HTTPException(
                status_code=429,
                detail="Cok fazla hatali giris. 15 dakika sonra tekrar deneyin."
            )
        raise HTTPException(
            status_code=401,
            detail="Kullanici adi veya sifre hatali."
        )

    response = JSONResponse(
        content={"success": True}
    )

    response.set_cookie(
        key="ernasa_ik_session",
        value=create_ik_session(username),
        httponly=True,
        secure=(os.getenv("RENDER") == "true" or request.url.scheme == "https"),
        samesite="lax"
    )

    return response


@app.post("/api/ik-logout")
def ik_logout(request: Request):
    portal = portal_access.portal_for(request)
    if portal:
        portal_access.check_origin(request, portal)
        token = request.cookies.get(portal_access.COOKIE, '')
        if token:
            portal_access.revoke_session(portal, token)
        response = JSONResponse({"success": True})
        response.delete_cookie(portal_access.COOKIE, httponly=True,
                               secure=portal.origin.startswith('https://'), samesite='strict')
        return response
    token = request.cookies.get("ernasa_ik_session", "")

    if token:
        revoke_ik_session(token)

    response = JSONResponse(content={"success": True})
    response.delete_cookie(
        key="ernasa_ik_session",
        path="/",
        samesite="lax",
        secure=(os.getenv("RENDER") == "true" or request.url.scheme == "https"),
        httponly=True
    )
    return response


def has_hr_panel_session(request):
    portal = portal_access.portal_for(request)
    if portal:
        return portal_access.session_actor(request, portal) is not None
    return verify_ik_session(request.cookies.get("ernasa_ik_session"))


@app.get("/api/ik/portal")
def portal_metadata(actor: portal_access.Actor = Depends(require_ik_session)):
    return {"company_portal": bool(actor.portal), "can_pdf": actor.role != 'hr_staff' and (not actor.portal or 'ai' in actor.products),
            "can_manage_personnel": bool(actor.portal and actor.role == 'supervisor'),
            "company_name": actor.company_name, "user_name": actor.user_name, "role": actor.role,
            "products": actor.products, "permissions": actor.permissions, "user_id": actor.user_id,
            "portal_slug": actor.portal.slug if actor.portal else None}


@app.get("/api/ik/ui-revision", include_in_schema=False)
def ui_revision(request: Request):
    if os.getenv("ERNASA_IK_LOCAL_PREVIEW") != "1" or not portal_access.portal_for(request):
        raise HTTPException(404)
    return {"revision":"commercial-polish"}


def require_ai(actor: portal_access.Actor = Depends(require_ik_session)):
    if actor.portal and 'ai' not in actor.products:
        raise HTTPException(403, "AI İK aboneliği gerekiyor.")
    return actor


def require_company(actor: portal_access.Actor = Depends(require_ik_session)):
    if not actor.portal:
        raise HTTPException(403, "Firma portalı oturumu gerekiyor.")
    return actor


def require_manager(actor: portal_access.Actor = Depends(require_company)):
    if actor.role not in recruitment.MANAGERS:
        raise HTTPException(403, "Firma yöneticisi yetkisi gerekiyor.")
    return actor


def require_ats(actor: portal_access.Actor = Depends(require_company)):
    if 'ats' not in actor.products:
        raise HTTPException(403, "ATS aboneliği gerekiyor.")
    return actor


def require_ats_manager(actor: portal_access.Actor = Depends(require_ats)):
    return require_manager(actor)


@app.get("/api/ik/usage")
def company_usage(actor: portal_access.Actor = Depends(require_manager)):
    usage = portal_access.control_call(actor.portal, 'usage', id=str(actor.user_id), version=actor.access_version)
    if not usage:
        raise HTTPException(403, "Paket bilgisi erişilebilir değil.")
    with closing(get_connection()) as connection:
        usage['monthly_interviews'] = recruitment.monthly_usage(connection.cursor(), actor)
    usage['interview_month'] = actor.month_bounds[1][:7] if len(actor.month_bounds) == 2 else None
    return usage


@app.get("/api/ik/positions")
def list_positions(actor: portal_access.Actor = Depends(require_ats)):
    return {"positions": recruitment.positions(actor)}


@app.post("/api/ik/positions", status_code=201)
def create_position(fields: recruitment.Position, actor: portal_access.Actor = Depends(require_ats_manager)):
    return recruitment.save_position(actor, fields)


@app.patch("/api/ik/positions/{position_id}")
def update_position(position_id: str, fields: recruitment.Position, actor: portal_access.Actor = Depends(require_ats_manager)):
    return recruitment.save_position(actor, fields, position_id)


@app.post("/api/ik/positions/{position_id}/close")
def close_managed_position(position_id: str, actor: portal_access.Actor = Depends(require_ats_manager)):
    return recruitment.close_position(actor,position_id)


@app.post("/api/ik/candidates", status_code=201)
def add_ats_candidate(fields: recruitment.AtsCandidate, actor: portal_access.Actor = Depends(require_ats)):
    return recruitment.create_ats_candidate(actor, fields)


def eligible_assignees(actor):
    result = portal_access.control_call(actor.portal, 'assignees', id=str(actor.user_id), version=actor.access_version)
    if 'users' not in result:
        raise HTTPException(403, "Aday atama yetkisi gerekiyor.")
    return result


@app.get("/api/ik/assignees")
def list_assignees(actor: portal_access.Actor = Depends(require_manager)):
    return eligible_assignees(actor)


@app.patch("/api/ik/candidates/{token}/assignment")
def assign_candidate(token: str, fields: recruitment.Assignment, actor: portal_access.Actor = Depends(require_manager)):
    if fields.assigned_user_id is not None and not any(
            user['id'] == fields.assigned_user_id for user in eligible_assignees(actor)['users']):
        raise HTTPException(404, "Firma personeli bulunamadı.")
    return recruitment.change_candidate(actor, token, fields)


@app.patch("/api/ik/candidates/{token}/evaluation")
def evaluate_candidate(token: str, fields: recruitment.Evaluation, actor: portal_access.Actor = Depends(require_manager)):
    return recruitment.change_candidate(actor, token, fields)


@app.get("/api/ik/ats/applications")
def list_ats_applications(search: str = Query("", max_length=160), position_id: str = Query("", max_length=64),
                          stage: str = Query("", max_length=30), limit: int = Query(25, ge=1, le=100),
                          offset: int = Query(0, ge=0), assignee: str = Query("",max_length=18),
                          name_order: str = Query("",pattern="^(|asc|desc)$"),
                          classification: str = Query("",pattern="^(|suitable|development|review)$"),
                          actor: portal_access.Actor = Depends(require_ats)):
    return ats.list_applications(actor, search, position_id, stage, limit, offset, assignee, name_order, classification)


@app.post("/api/ik/ats/applications", status_code=201)
def create_ats_application(fields: ats.ApplicationCreate, actor: portal_access.Actor = Depends(require_ats)):
    return ats.create_application(actor, fields)


@app.get("/api/ik/ats/candidates/{candidate_id}/removal-preflight")
def ats_candidate_removal_preflight(candidate_id: str,
                                   actor: portal_access.Actor = Depends(require_ats_manager)):
    import ats_candidate_admin
    return ats_candidate_admin.candidate_removal_preflight(actor, candidate_id)


@app.post("/api/ik/ats/candidates/{candidate_id}/archive")
def archive_ats_candidate(candidate_id: str,
                          actor: portal_access.Actor = Depends(require_ats_manager)):
    import ats_candidate_admin
    return ats_candidate_admin.set_candidate_archive(actor, candidate_id, True)


@app.post("/api/ik/ats/candidates/{candidate_id}/restore")
def restore_ats_candidate(candidate_id: str,
                          actor: portal_access.Actor = Depends(require_ats_manager)):
    import ats_candidate_admin
    return ats_candidate_admin.set_candidate_archive(actor, candidate_id, False)


class CandidateDeleteConfirmation(BaseModel):
    confirmed_name: str = Field(min_length=1, max_length=200)


@app.post("/api/ik/ats/candidates/{candidate_id}/permanent-delete")
def delete_ats_candidate(candidate_id: str, fields: CandidateDeleteConfirmation,
                         actor: portal_access.Actor = Depends(require_ats_manager)):
    import ats_candidate_admin
    return ats_candidate_admin.permanently_delete_candidate(actor, candidate_id, fields.confirmed_name)


@app.get("/api/ik/ats/applications/{application_id}")
def get_ats_application(application_id: str, actor: portal_access.Actor = Depends(require_ats)):
    return ats.details(actor, application_id)


class CandidateDeleteConfirmation(BaseModel):
    confirmation: str


@app.post("/api/ik/ats/applications/{application_id}/permanent-delete")
def permanent_delete_ats_candidate(application_id: str, fields: CandidateDeleteConfirmation,
                                   actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_candidate_delete.delete_candidate(actor,application_id,fields.confirmation)


@app.patch("/api/ik/ats/applications/{application_id}/candidate-name")
def update_ats_candidate_name(application_id: str, fields: ats.CandidateName,
                              actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats.update_candidate_name(actor, application_id, fields)


class CandidateVerifiedEmail(BaseModel):
    email: str = Field(min_length=3,max_length=254)


@app.patch("/api/ik/ats/applications/{application_id}/verified-email")
def verify_ats_candidate_email(application_id: str, fields: CandidateVerifiedEmail,
                               actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats.resolve_candidate_email(actor,application_id,fields.email)


# ---- Toplu Aday İletişim Modülü: gönderim yetkisi ve firma izolasyonu sunucu tarafında doğrulanır.
@app.get("/api/ik/ats/application-ids")
def ats_filtered_application_ids(search: str = Query("", max_length=160), position_id: str = Query("", max_length=64),
                                 stage: str = Query("", max_length=30), assignee: str = Query("", max_length=18),
                                 classification: str = Query("", pattern="^(|suitable|development|review)$"),
                                 actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.filtered_ids(actor, search, position_id, stage, assignee, classification)


@app.get("/api/ik/ats/message-templates")
def list_message_templates(actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.list_templates(actor)


@app.post("/api/ik/ats/message-templates", status_code=201)
def create_message_template(fields: bulk_messages.TemplateBody, actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.create_template(actor, fields)


@app.put("/api/ik/ats/message-templates/{template_id}")
def update_message_template(template_id: str, fields: bulk_messages.TemplateBody,
                            actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.update_template(actor, template_id[:80], fields)


@app.delete("/api/ik/ats/message-templates/{template_id}")
def delete_message_template(template_id: str, actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.delete_template(actor, template_id[:80])


@app.post("/api/ik/ats/bulk-messages/preview")
def preview_bulk_message(fields: bulk_messages.Selection, actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.preview(actor, fields)


@app.post("/api/ik/ats/bulk-messages", status_code=202)
def send_bulk_message(fields: bulk_messages.SendRequest, actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.send(actor, fields)


@app.get("/api/ik/ats/bulk-messages")
def list_bulk_messages(actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.list_campaigns(actor)


@app.get("/api/ik/ats/bulk-messages/{campaign_id}")
def get_bulk_message(campaign_id: str, actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.get_campaign(actor, campaign_id[:64])


@app.post("/api/ik/ats/bulk-messages/{campaign_id}/retry")
def retry_bulk_message(campaign_id: str, fields: bulk_messages.RetryRequest,
                       actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.retry(actor, campaign_id[:64], fields)


@app.get("/api/ik/ats/applications/{application_id}/communications")
def candidate_communications(application_id: str, actor: portal_access.Actor = Depends(require_ats)):
    return bulk_messages.communication_history(actor, application_id[:64])


@app.post("/api/webhooks/brevo/email-events", include_in_schema=False)
async def brevo_email_events(request: Request):
    """Brevo teslim olayları (isteğe bağlı). ERNASA_BREVO_WEBHOOK_TOKEN tanımlı değilse uç nokta kapalıdır."""
    authorization = request.headers.get("authorization", "")
    presented = authorization[7:] if authorization.lower().startswith("bearer ") else \
        request.headers.get("x-ernasa-webhook-token", "")
    if not bulk_messages.webhook_token_valid(presented):
        raise HTTPException(404)
    raw = await request.body()
    if len(raw) > 256 * 1024:
        raise HTTPException(413)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "Geçersiz olay gövdesi.")
    return await asyncio.to_thread(bulk_messages.apply_provider_event, payload)


@app.post("/api/ik/ats/cv-import/preview")
def preview_ats_cv(cv: UploadFile = File(...), actor: portal_access.Actor = Depends(require_ats)):
    return ats_cv_import.preview(cv.filename or 'cv', cv.file.read(ats.MAX_DOCUMENT + 1), actor)


@app.get("/api/ik/ats/applications/{application_id}/documents/{document_id}/screening")
def get_import_screening(application_id: str, document_id: str,
                         actor: portal_access.Actor = Depends(require_ats)):
    return ats_cv_import.screening_status(actor, application_id, document_id)


@app.post("/api/ik/ats/cv-import/save")
def save_ats_cv(selection: str = Form(..., max_length=4096), cv: UploadFile = File(...),
                actor: portal_access.Actor = Depends(require_ats)):
    try:
        fields = ats_cv_import.Selection.model_validate_json(selection)
    except ValidationError as error:
        raise HTTPException(422, 'Önizleme alanlarını kontrol edin.') from error
    try:
        return ats_cv_import.save(UPLOAD_DIRECTORY, actor, fields, cv.filename or 'cv',
                                  cv.file.read(ats.MAX_DOCUMENT + 1),
                                  on_saved=lambda approved_actor,app_id,doc_id: selin_workflow.auto_start(
                                      approved_actor,app_id,doc_id,UPLOAD_DIRECTORY,
                                      save_interview_link,send_interview_invitation_email))
    except HTTPException as error:
        if error.status_code == 409:
            return {'status': 'skipped', 'message': error.detail}
        raise


@app.patch("/api/ik/ats/applications/{application_id}/assignment")
def assign_ats_application(application_id: str, fields: recruitment.Assignment,
                           actor: portal_access.Actor = Depends(require_ats_manager)):
    validate_assignee(actor, fields.assigned_user_id)
    return ats.assign_application(actor, application_id, fields.assigned_user_id)


def validate_assignee(actor, user_id):
    if user_id is not None and not any(user['id'] == user_id for user in eligible_assignees(actor)['users']):
        raise HTTPException(404, "Firma personeli bulunamadı.")


@app.put("/api/ik/ats/positions/{position_id}/members/{user_id}")
def change_position_member(position_id: str, user_id: int, enabled: bool,
                           actor: portal_access.Actor = Depends(require_ats_manager)):
    if enabled:
        validate_assignee(actor, user_id)
    return ats.set_position_member(actor, position_id, user_id, enabled)


@app.get("/api/ik/ats/positions/{position_id}/members")
def get_position_members(position_id: str, actor: portal_access.Actor = Depends(require_ats_manager)):
    return {"users":eligible_assignees(actor)['users'], "members":ats.position_members(actor,position_id)}


@app.post("/api/ik/ats/applications/{application_id}/notes", status_code=201)
def add_ats_note(application_id: str, fields: ats.Note, actor: portal_access.Actor = Depends(require_ats)):
    return ats.add_note(actor, application_id, fields)


@app.post("/api/ik/ats/applications/{application_id}/documents", status_code=201)
async def attach_ats_document(application_id: str, cv: UploadFile = File(...),
                              actor: portal_access.Actor = Depends(require_ats)):
    content = await cv.read(ats.MAX_DOCUMENT + 1)
    return ats.upload_document(UPLOAD_DIRECTORY, actor, application_id, cv.filename or 'cv', content)


@app.get("/api/ik/ats/applications/{application_id}/document-availability")
def ats_document_availability(application_id: str, actor: portal_access.Actor = Depends(require_ats)):
    return ats.document_availability(UPLOAD_DIRECTORY, actor, application_id)


@app.get("/api/ik/ats/applications/{application_id}/documents/{document_id}")
def read_ats_document(application_id: str, document_id: str, actor: portal_access.Actor = Depends(require_ats)):
    path, name, media = ats.get_document(UPLOAD_DIRECTORY, actor, application_id, document_id)
    return FileResponse(path, media_type=media, filename=name)


@app.post("/api/ik/ats/applications/{application_id}/upload-jobs", status_code=202)
def enqueue_ats_document(application_id: str, cv: UploadFile = File(...),
                         actor: portal_access.Actor = Depends(require_ats)):
    return ats_upload_queue.enqueue(actor,application_id,cv.filename or "cv",cv.file.read(ats.MAX_DOCUMENT+1))


@app.get("/api/ik/ats/applications/{application_id}/upload-jobs")
def ats_upload_status(application_id: str, actor: portal_access.Actor = Depends(require_ats)):
    return {"jobs":ats_upload_queue.jobs(actor,application_id)}


@app.get("/api/ik/ats/jobs")
def list_ats_jobs(actor: portal_access.Actor = Depends(require_ats_manager)):
    return {"jobs": ats.list_jobs(actor)}


@app.post("/api/ik/ats/jobs")
def save_ats_job(fields: ats.Job, actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats.save_job(actor, fields)


def public_ats_company(request: Request):
    portal = portal_access.portal_for(request)
    if portal is None:
        raise HTTPException(404, "Başvuru bağlantısı bulunamadı.")
    if request.method == 'POST':
        portal_access.check_origin(request, portal)
    profile = portal_access.control_call(portal, 'resolve')
    if not profile or 'ats' not in profile['products']:
        raise HTTPException(404, "Başvuru bağlantısı bulunamadı.")
    return profile


@app.get("/api/ats/jobs/{job_id}")
def get_public_ats_job(job_id: str, profile: dict = Depends(public_ats_company)):
    with closing(get_connection()) as connection:
        return {**ats.public_job(connection.cursor(), profile['company_id'], job_id),
                "company_name": profile['name'],
                "cv_upload_enabled": ats_public_cv.enabled()}


@app.get("/basvuru/{job_id}")
def open_public_ats_job(job_id: str, profile: dict = Depends(public_ats_company)):
    get_public_ats_job(job_id, profile)
    return FileResponse(FRONTEND_DIR / 'ats_application.html', headers={"Cache-Control": "private, no-store"})


@app.post("/api/ats/jobs/{job_id}/apply", status_code=201)
def send_ats_application(job_id: str, fields: ats.PublicApplication, profile: dict = Depends(public_ats_company)):
    try:
        return ats.public_application(profile['company_id'], job_id, fields)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return {"success":True}


# A published ERNASA HR job can accept a PDF/DOCX resume directly.
# Each request is tenant-scoped and protected by the same candidate notice.
@app.post("/api/ats/jobs/{job_id}/apply-with-cv",status_code=201)
def send_ats_application_cv(
    job_id: str,
    name: str = Form(...,min_length=1,max_length=160),
    email: str = Form(...,min_length=3,max_length=254),
    phone: str = Form(default="",max_length=50),
    notice_version: str = Form(...,min_length=1,max_length=40),
    acknowledge: bool = Form(...),
    source: str = Form(default="direct",max_length=32),
    cv: UploadFile = File(...),
    request: Request = None,
    profile: dict = Depends(public_ats_company)
):
    if not ats_public_cv.enabled():
        raise HTTPException(404,"CV başvurusu etkin değil.")
    # Do not trust proxy headers. Use only the ASGI connection peer for rate limiting.
    client_ip=request.client.host if request and request.client else ""
    fields=ats.PublicApplication(name=name,email=email,phone=phone,
                                 acknowledge=acknowledge,notice_version=notice_version)
    result=ats_public_cv.submit(profile["company_id"],job_id,fields,
                                cv.filename or "cv",cv.file.read(ats.MAX_DOCUMENT+1),
                                source,client_ip)
    # The public response never exposes internal tenant or candidate identifiers.
    return {"success":True,"message":"Başvurunuz ve CV dosyanız kaydedildi."}


@app.patch("/api/ik/ats/applications/{application_id}/stage")
def move_ats_card(application_id: str, fields: ats_workflow.Move,
                  actor: portal_access.Actor = Depends(require_ats)):
    return ats_workflow.move(actor, application_id, fields)


def reviewer_roster(actor):
    response = portal_access.control_call(actor.portal, 'assignees', id=str(actor.user_id),
                                          version=actor.access_version, scope='reviewers')
    if 'users' not in response:
        raise HTTPException(403, "Firma yöneticisi yetkisi gerekiyor.")
    return response


@app.get("/api/ik/ats/reviewers")
def list_ats_reviewers(actor: portal_access.Actor = Depends(require_ats_manager)):
    return reviewer_roster(actor)


def validate_interviewer(actor, user_id):
    if actor.role != 'hr_staff':
        if not any(member['id']==user_id for member in reviewer_roster(actor)['users']):
            raise HTTPException(404, "Firma görüşmecisi bulunamadı.")
    elif actor.user_id != user_id or 'ats_schedule' not in actor.permissions:
        raise HTTPException(403, "Görüşme planlama yetkiniz yok.")


@app.get("/api/ik/ats/calendar")
def get_ats_calendar(actor: portal_access.Actor = Depends(require_ats)):
    return {"schedules":ats_workflow.list_schedules(actor)}


@app.get("/api/ik/ats/metrics")
def get_ats_metrics(actor: portal_access.Actor = Depends(require_ats)):
    return ats_workflow.metrics(actor)


@app.post("/api/ik/ats/applications/{application_id}/schedules", status_code=201)
def schedule_ats_interview(application_id: str, fields: ats_workflow.Schedule,
                           actor: portal_access.Actor = Depends(require_ats)):
    validate_interviewer(actor, fields.interviewer_id)
    return ats_workflow.save_schedule(actor, application_id, fields)


@app.patch("/api/ik/ats/applications/{application_id}/schedules/{schedule_id}")
def update_ats_interview(application_id: str, schedule_id: str, fields: ats_workflow.Schedule,
                         actor: portal_access.Actor = Depends(require_ats)):
    validate_interviewer(actor, fields.interviewer_id)
    return ats_workflow.save_schedule(actor, application_id, fields, schedule_id)


@app.put("/api/ik/ats/positions/{position_id}/criteria")
def set_ats_criteria(position_id: str, fields: ats_workflow.Criteria,
                     actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.save_criteria(actor, position_id, fields)


@app.get("/api/ik/ats/applications/{application_id}/evaluations")
def list_ats_evaluations(application_id: str, actor: portal_access.Actor = Depends(require_ats)):
    return ats_workflow.list_reviews(actor, application_id)


@app.put("/api/ik/ats/applications/{application_id}/evaluations")
def save_ats_evaluation(application_id: str, fields: ats_workflow.Review,
                        actor: portal_access.Actor = Depends(require_ats)):
    return ats_workflow.review(actor, application_id, fields)


@app.patch("/api/ik/ats/applications/{application_id}/evaluations/{evaluation_id}/decision")
def review_ats_evaluation(application_id: str,evaluation_id: str,fields: ats_workflow.ReviewDecision,
                          actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.decide_review(actor,application_id,evaluation_id,fields)


@app.get("/api/ik/ats/applications/{application_id}/offers")
def list_ats_offers(application_id: str, actor: portal_access.Actor = Depends(require_ats_manager)):
    return {"offers":ats_workflow.offers(actor, application_id)}


@app.post("/api/ik/ats/applications/{application_id}/offers", status_code=201)
def create_ats_offer(application_id: str, fields: ats_workflow.OfferCreate,
                     actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.create_offer(actor, application_id, fields)


@app.patch("/api/ik/ats/applications/{application_id}/offers/{offer_id}")
def update_ats_offer(application_id: str, offer_id: str, fields: ats_workflow.OfferChange,
                     actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.change_offer(actor, application_id, offer_id, fields)


@app.get("/api/ik/ats/applications/{application_id}/offers/{offer_id}/document")
def read_offer_document(application_id: str, offer_id: str, actor: portal_access.Actor = Depends(require_ats_manager)):
    candidate, offer = ats_workflow.offer_document(actor, application_id, offer_id)
    title = "İş Teklifi"
    buffer, document, styles, story = recruitment_pdf.layout(
        title, FRONTEND_DIR / "assets" / "ernasalogo.png", portal_access.logo(actor.portal, actor.company_id))
    missing = "Belirtilmedi"
    basis = {"gross": "Brüt", "net": "Net"}.get(offer["pay_basis"], missing)
    states = {"draft":"Taslak","approved":"Onaylandı","ready":"Gönderime hazır","sent":"Gönderildi",
              "accepted":"Kabul edildi","rejected":"Reddedildi","withdrawn":"Geri çekildi"}
    for heading, fields in (
        ("Teklif bilgileri", (("Firma", actor.company_name), ("Aday", candidate["name"]),
            ("Pozisyon", candidate["position"]), ("İş tanımı", offer["description"]))),
        ("Ücret ve koşullar", (("Ücret", f'{offer["amount_minor"] / 100:.2f} {offer["currency"]}'),
            ("Ücret türü", basis), ("Yan haklar", offer["benefits"]), ("Başlangıç", offer["starts"]),
            ("Son geçerlilik tarihi", offer["valid_until"]), ("Çalışma koşulları", offer["terms"]))),
        ("Onay", (("Kayıt durumu", states.get(offer["status"])),
                  ("Firma yetkilisi", "Ad, tarih ve imza: ____________________"),
                  ("Aday", "Tarih ve imza: ____________________"))),
    ):
        story.append(recruitment_pdf.paragraph(heading, styles["Heading2"]))
        for label, value in fields:
            story.append(recruitment_pdf.paragraph(f"{label}: {value or missing}", styles["BodyText"]))
    document.build(story)
    buffer.seek(0)
    return StreamingResponse(buffer, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="ERNASA_Teklif_{offer_id}.pdf"',
        "Cache-Control": "private, no-store",
    })


@app.get("/api/ik/history")
def company_history(actor: portal_access.Actor = Depends(require_manager)):
    control_data = portal_access.control_call(actor.portal,'history',id=str(actor.user_id),version=actor.access_version)
    if 'events' not in control_data:
        raise HTTPException(403, "İşlem geçmişi erişilebilir değil.")
    with closing(get_connection()) as connection:
        cursor = connection.cursor()
        cursor.execute('''SELECT r.user_id,r.event,r.target,r.recorded_at,COALESCE(c.name,p.name,d.name) AS record_name
            FROM recruitment_audit r
            LEFT JOIN ats_applications a ON r.target=a.id AND r.company_id=a.company_id
            LEFT JOIN ats_candidates c ON c.id=a.candidate_id AND c.company_id=a.company_id
            LEFT JOIN company_positions p ON r.target=p.id AND r.company_id=p.company_id
            LEFT JOIN ats_departments d ON r.target=d.id AND r.company_id=d.company_id
            WHERE r.company_id=? ORDER BY r.recorded_at DESC LIMIT 100''',(actor.company_id,))
        names = control_data.get('actors',{})
        return {'control':control_data['events'],'recruitment':[
            dict(row,actor_name=names.get(str(row['user_id']))) for row in cursor.fetchall()]}


@app.get("/api/ik/ats/privacy")
def privacy_settings(actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.privacy(actor)


@app.put("/api/ik/ats/privacy")
def set_privacy_settings(fields: ats_workflow.Retention, actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.privacy(actor, fields.retention_days)


@app.post("/api/ik/ats/applications/{application_id}/privacy-requests", status_code=201)
def request_candidate_privacy(application_id: str, fields: ats_workflow.PrivacyRequest,
                              actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.request_privacy(actor, application_id, fields)


@app.patch("/api/ik/ats/privacy/requests/{request_id}")
def review_privacy_request(request_id: str, fields: ats_workflow.PrivacyDecision,
                           actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.decide_privacy(actor, request_id, fields)


@app.get("/api/ik/ats/applications/{application_id}/export")
def export_candidate(application_id: str, actor: portal_access.Actor = Depends(require_ats_manager)):
    return ats_workflow.export_application(actor, application_id)


def require_supervisor(actor: portal_access.Actor = Depends(require_ik_session)):
    if not actor.portal or actor.role != 'supervisor':
        raise HTTPException(403, "Bu işlem firma süpervizörü yetkisi gerektirir.")
    return actor


class OwnPassword(BaseModel):
    current_password: SecretStr
    new_password: SecretStr
    confirm_password: SecretStr


async def read_own_password(request: Request):
    try:
        return OwnPassword.model_validate(await request.json())
    except ValueError:
        raise HTTPException(422,"Parola alanları gerekli.") from None


@app.get("/api/ik/profile")
def profile_details(actor: portal_access.Actor = Depends(require_company)):
    return portal_access.personnel_call(actor,'self')


@app.put("/api/ik/profile/password")
def change_own_password(request: Request, actor: portal_access.Actor = Depends(require_company),
                        fields: OwnPassword = Depends(read_own_password)):
    current, new = fields.current_password.get_secret_value(), fields.new_password.get_secret_value()
    if new != fields.confirm_password.get_secret_value():
        raise HTTPException(400,"Yeni parolalar eşleşmiyor.")
    if not 1 <= len(current) <= 128 or not 12 <= len(new) <= 128 or current == new:
        raise HTTPException(400,"Farklı ve 12–128 karakterlik yeni bir parola girin.")
    ip_hash = hash_login_identity(f"password:{actor.portal.slug}:{actor.user_id}:{get_login_identity(request)}")
    if check_login_limit(ip_hash):
        raise HTTPException(429,"Çok fazla parola denemesi.")
    try:
        return portal_access.personnel_call(actor,'change_own_password',password=current,new_password=new)
    except HTTPException as error:
        if error.status_code == 400:
            register_failed_login_atomically(ip_hash)
        raise


class CompanySector(BaseModel):
    sector: str = Field(min_length=1,max_length=100)


@app.get("/api/ik/company-settings")
def company_settings(actor: portal_access.Actor = Depends(require_manager)):
    return portal_access.personnel_call(actor,'company_settings')


@app.put("/api/ik/company-settings/sector")
def update_company_sector(fields: CompanySector, actor: portal_access.Actor = Depends(require_supervisor)):
    return portal_access.personnel_call(actor,'company_sector',sector=fields.sector)


@app.put("/api/ik/company-settings/logo")
async def update_company_logo(logo: UploadFile = File(...), actor: portal_access.Actor = Depends(require_supervisor)):
    image = await logo.read(512001)
    if not 0 < len(image) <= 512000:
        raise HTTPException(400,"En fazla 500 KB PNG veya JPEG yükleyin.")
    return portal_access.personnel_call(actor,'company_logo',image=b64encode(image).decode('ascii'))


class Department(BaseModel):
    name: str = Field(min_length=1,max_length=120)


@app.get("/api/ik/departments")
def list_departments(actor: portal_access.Actor = Depends(require_ats)):
    return {"departments":recruitment.departments(actor)}


@app.post("/api/ik/departments", status_code=201)
def create_department(fields: Department, actor: portal_access.Actor = Depends(require_ats_manager)):
    return recruitment.add_department(actor,fields.name)


@app.patch("/api/ik/departments/{department_id}")
def update_department(department_id: str,fields: Department,actor: portal_access.Actor = Depends(require_ats_manager)):
    return recruitment.rename_department(actor,department_id,fields.name)


class PersonnelDetails(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=1, max_length=254)
    role: str = Field(min_length=1, max_length=20)


class PersonnelUpdate(PersonnelDetails):
    active: bool


async def read_personnel_create(request: Request) -> PersonnelDetails:
    try:
        return PersonnelDetails.model_validate(await request.json())
    except (ValueError, ValidationError):
        raise HTTPException(422, "Personel formundaki alanları kontrol edin.") from None


@app.get("/api/ik/personnel")
def list_personnel(actor: portal_access.Actor = Depends(require_supervisor)):
    return portal_access.personnel_call(actor, 'personnel_list')


@app.post("/api/ik/personnel", status_code=201)
def create_personnel(actor: portal_access.Actor = Depends(require_supervisor),
                     details: PersonnelDetails = Depends(read_personnel_create)):
    return portal_access.personnel_call(actor, 'personnel_create', name=details.name, email=details.email,
                                        role=details.role)


@app.post("/api/ik/personnel/{user_id}/password-reset")
def reset_personnel_password(user_id: int, actor: portal_access.Actor = Depends(require_supervisor)):
    return portal_access.personnel_call(actor, 'personnel_reset', id=str(user_id))


class PersonnelGrants(BaseModel):
    permissions: list[str] = Field(max_length=2)


@app.patch("/api/ik/personnel/{user_id}/permissions")
def update_personnel_grants(user_id: int, fields: PersonnelGrants, actor: portal_access.Actor = Depends(require_supervisor)):
    if any(code not in ('ats_schedule','ats_stage') for code in fields.permissions):
        raise HTTPException(400, "Geçersiz ATS izni.")
    return portal_access.personnel_call(actor, 'personnel_grants', id=str(user_id),
                                        permissions=','.join(fields.permissions))


@app.patch("/api/ik/personnel/{user_id}")
def update_personnel(user_id: int, details: PersonnelUpdate, actor: portal_access.Actor = Depends(require_supervisor)):
    return portal_access.personnel_call(
        actor, 'personnel_update', id=str(user_id), name=details.name, email=details.email,
        role=details.role, active='1' if details.active else '0',
    )


def logo_response(content):
    if content is None:
        raise HTTPException(404, "Firma logosu bulunamadı.")
    return Response(content, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@app.get("/api/ik/company-logo")
def hr_company_logo(actor: portal_access.Actor = Depends(require_ik_session)):
    return logo_response(portal_access.logo(actor.portal, actor.company_id))


@app.get("/ik")
def open_hr_panel(request: Request):
    if not has_hr_panel_session(request):
        return RedirectResponse(url="/ik-giris", status_code=302)

    return RedirectResponse(url="/ik-v5", status_code=302)
@app.get("/ik-v5")
def open_hr_panel_v5(request: Request):
    if not has_hr_panel_session(request):
        return RedirectResponse(
            url="/ik-giris",
            status_code=302
        )

    return FileResponse(FRONTEND_DIR / "ernasa_v5_ik.html")
@app.get("/ik/selin")
def open_selin_queue(request: Request):
    if not has_hr_panel_session(request):
        return RedirectResponse(url="/ik-giris",status_code=302)
    actor=require_combined(require_ik_session(request))
    require_manager(actor)
    return FileResponse(FRONTEND_DIR / "selin_intake.html",
                        headers={"Cache-Control":"private, no-store"})


@app.get("/aday-takip")
def open_candidate_tracking(request: Request):
    if not has_hr_panel_session(request):
        return RedirectResponse(url="/ik-giris", status_code=302)

    return FileResponse(FRONTEND_DIR / "aday-takip.html")



@app.get("/robots.txt", include_in_schema=False)
def seo_robots():
    content = (FRONTEND_DIR / "corporate" / "robots.txt").read_text(encoding="utf-8-sig")
    return Response(content=content, media_type="text/plain")

@app.get("/sitemap.xml", include_in_schema=False)
def seo_sitemap():
    content = (FRONTEND_DIR / "corporate" / "sitemap.xml").read_text(encoding="utf-8")
    return Response(content=content, media_type="application/xml")


# ERNASA_LEGAL_ROUTES_START — tek merkezden yasal sayfalar
@app.get("/kvkk", include_in_schema=False)
@app.get("/kvkk.html", include_in_schema=False)
def ernasa_public_kvkk():
    return FileResponse(FRONTEND_DIR / "kvkk.html", media_type="text/html; charset=utf-8")

@app.get("/gizlilik", include_in_schema=False)
@app.get("/gizlilik.html", include_in_schema=False)
def ernasa_public_privacy():
    return FileResponse(FRONTEND_DIR / "gizlilik.html", media_type="text/html; charset=utf-8")
# ERNASA_LEGAL_ROUTES_END

@app.get("/")
def home(request: Request):
    if portal_access.portal_for(request):
        return RedirectResponse("/ik", status_code=302, headers={"Cache-Control": "private, no-store"})
    from fastapi.responses import HTMLResponse
    html = (FRONTEND_DIR / "corporate" / "index.html").read_text(encoding="utf-8")
    html = html.replace('="assets/', '="/corporate/assets/')
    html = html.replace('="detay/', '="/corporate/detay/')
    html = html.replace('="style.css"', '="/corporate/style.css"')
    html = html.replace('="script.js"', '="/corporate/script.js"')
    html = html.replace('data-href="detay/', 'data-href="/corporate/detay/')
    html = html.replace('data-fallback="assets/', 'data-fallback="/corporate/assets/')
    return HTMLResponse(content=html)


interview_links = {}

@app.post("/api/cv/upload")
async def upload_cv(cv: UploadFile = File(...), _ik: portal_access.Actor = Depends(require_ai)):
    original_name = cv.filename or "cv"

    extension = Path(original_name).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Yalnızca PDF, DOC veya DOCX dosyaları yüklenebilir."
        )

    content = await cv.read(MAX_FILE_SIZE + 1)

    if not content:
        raise HTTPException(
            status_code=400,
            detail="Yüklenen dosya boş."
        )

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail="Dosya boyutu en fazla 10 MB olabilir."
        )

    safe_name = f"{uuid4().hex}{extension}"
    upload_directory = UPLOAD_DIRECTORY
    if _ik.company_id is not None:
        upload_directory = UPLOAD_DIRECTORY / "companies" / str(_ik.company_id)
        upload_directory.mkdir(parents=True, exist_ok=True)
    target_path = upload_directory / safe_name

    target_path.write_bytes(content)

    try:
        text = extract_text(str(target_path))
    except Exception:
        if _ik.company_id is not None:
            target_path.unlink(missing_ok=True)
        raise

    contact = parser.parse_candidate(text)

    return {
        "success": True,
        "original_name": original_name,
        "stored_name": safe_name,
        "text": text,
        "size": len(content),
        "contact": contact,
        "message": "CV başarıyla yüklendi ve analiz edildi."
    }
@app.post("/api/interview-links")
def create_interview_link(candidate: dict, _ik: portal_access.Actor = Depends(require_ai)):
    return save_interview_link(candidate, _ik)


def require_company_ai(actor: portal_access.Actor = Depends(require_company)):
    return require_ai(actor)


@app.get("/api/ik/ai/cv/positions")
def interview_cv_positions(actor: portal_access.Actor = Depends(require_company_ai)):
    return {"positions": [
        {"id": row["id"], "name": row["name"]} for row in recruitment.positions(actor) if row["open"]
    ]}


@app.post("/api/ik/ai/cv/preview")
def preview_interview_cv(cv: UploadFile = File(...), actor: portal_access.Actor = Depends(require_company_ai)):
    return ats_cv_import.preview(cv.filename or 'cv', cv.file.read(ats.MAX_DOCUMENT + 1))


@app.post("/api/ik/ai/cv/invite")
def invite_from_cv(selection: str = Form(..., max_length=4096), cv: UploadFile = File(...),
                   actor: portal_access.Actor = Depends(require_company_ai)):
    try:
        fields = ik_cv_invites.Selection.model_validate_json(selection)
    except ValidationError as error:
        raise HTTPException(422, 'Aday bilgilerini ve pozisyonu kontrol edin.') from error
    return ik_cv_invites.save(UPLOAD_DIRECTORY, actor, fields, cv.filename or 'cv',
                              cv.file.read(ats.MAX_DOCUMENT + 1), save_interview_link)


class LinkedInterview(BaseModel):
    document_id: str | None = Field(default=None,max_length=64)


def require_combined(actor: portal_access.Actor = Depends(require_ats)):
    return require_ai(actor)


@app.post("/api/ik/interviews/{token}/send-email")
def send_interview_invitation_email(
    token: str, actor: portal_access.Actor = Depends(require_ai)
):
    return _dispatch_interview_email(token,actor)


def _dispatch_interview_email(token, actor, *, scheduled_at=None):
    """Dispatch an existing invitation using the verified ERNASA sender.

    Recipient and URL are read from the tenant-scoped stored invitation; the
    browser cannot provide an arbitrary address, message or destination.
    """
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise HTTPException(404, "Mülakat daveti bulunamadı.")
    try:
        invite_email.configured_sender()
    except invite_email.EmailConfigurationError as error:
        raise HTTPException(503, str(error)) from error

    now = datetime.now(timezone.utc)
    scope, parameters = recruitment.scope(actor)
    with recruitment.write(actor.company_id) as cursor:
        cursor.execute(f"""SELECT token,name,email,company,position,expires_at,status,application_id
            FROM interview_links WHERE token=? AND {scope}""", (token, *parameters))
        record = cursor.fetchone()
        if record is None:
            raise HTTPException(404, "Mülakat daveti bulunamadı.")
        candidate = dict(record)
        window = portal_interviews.availability(cursor, candidate, actor.company_id)
        if window and window["state"] == "unavailable":
            raise HTTPException(409,"Davet göndermeden önce görüşme takvimini doğrulayın.")
        if window:
            candidate["scheduled_at"] = window["starts_at"]
            candidate["expires_at"] = window["expires_at"]
        elif scheduled_at:
            candidate["scheduled_at"] = scheduled_at
        if candidate["status"] not in ("waiting", "created", "opened"):
            raise HTTPException(409, "Bu mülakat için yeni davet gönderilemez.")
        if not candidate.get("expires_at") or datetime.fromisoformat(candidate["expires_at"]) <= now:
            raise HTTPException(410, "Mülakat bağlantısının süresi dolmuş.")
        try:
            invite_email.invitation_message(candidate, "")
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

        cursor.execute("SELECT status, initiated_at FROM ik_invitation_email_sends WHERE token=?", (token,))
        previous = cursor.fetchone()
        if previous and previous["status"] == "sent":
            return {"success": True, "already_sent": True,
                    "message": "Bu davet daha önce kurumsal e-postadan gönderildi."}
        if previous and previous["status"] == "pending":
            try:
                recent = (now - datetime.fromisoformat(previous["initiated_at"])).total_seconds() < 120
            except (TypeError, ValueError):
                recent = True
            if recent:
                raise HTTPException(409, "E-posta gönderimi sürüyor. Lütfen yeniden göndermeyin.")
        cursor.execute("""INSERT INTO ik_invitation_email_sends
            (token,company_id,status,initiated_at,sent_at,provider_message_id)
            VALUES (?,?,?, ?,NULL,NULL)
            ON CONFLICT (token) DO UPDATE SET status='pending', initiated_at=excluded.initiated_at,
                sent_at=NULL,provider_message_id=NULL""",
            (token,actor.company_id,"pending",now.isoformat()))

    origin = actor.portal.origin if actor.portal else legacy_ik_origin()
    url = f"{origin}/interview/{token}"
    try:
        provider_id = invite_email.send_invitation(
            candidate, url, idempotency_key="ernasa-interview-" + token)
    except invite_email.EmailDeliveryError as error:
        with recruitment.write(actor.company_id) as cursor:
            cursor.execute("""UPDATE ik_invitation_email_sends SET status='failed'
                WHERE token=? AND status='pending'""", (token,))
            if actor.company_id is not None and candidate.get("application_id"):
                flow_delivery_log.record(cursor, actor.company_id, candidate["application_id"], "invitation",
                                         error, recipient=candidate.get("email"))
        raise HTTPException(502, str(error)) from error

    with recruitment.write(actor.company_id) as cursor:
        cursor.execute("""UPDATE ik_invitation_email_sends
            SET status='sent',sent_at=?,provider_message_id=?
            WHERE token=? AND status='pending'""",
            (datetime.now(timezone.utc).isoformat(),provider_id,token))
        if actor.company_id is not None:
            recruitment.record(cursor, actor, "interview_invitation_email_sent", token)
        if actor.company_id is not None and candidate.get("application_id"):
            flow_delivery_log.resolve(cursor, actor.company_id, candidate["application_id"], "invitation")
    return {"success":True, "already_sent":False,
            "message":"Mülakat daveti kurumsal e-posta servisine teslim edildi."}


class InterviewLinkRefresh(BaseModel):
    # Karar Merkezi jetonu göstermez; ekrandaki bağlantının SHA-256 referansı ile eşzamanlılık kontrolü.
    expected_reference: str = Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")
    starts_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
    send_email: bool = True


@app.post("/api/ik/ats/applications/{application_id}/interview-link/refresh", status_code=201)
def refresh_interview_link(application_id: str, body: InterviewLinkRefresh,
                           actor: portal_access.Actor = Depends(require_combined)):
    """Mülakat bağlantısını yeniler: eski bağlantı geçersiz ('superseded') olur ama SİLİNMEZ;
    yeni ve tahmin edilemez bir bağlantı üretilir; isteğe bağlı yeni gün/saat (AI mülakatı,
    8 saatlik pencere) belirlenir ve bağlantı adayın kayıtlı e-postasına mevcut servisle gönderilir.
    ATS puanı, CV, başvuru ve önceki mülakat kayıtları değişmez. Başlamış veya tamamlanmış
    mülakat yenilenemez (yanlışlıkla sıfırlama koruması)."""
    require_manager(actor)
    zone = ZoneInfo("Europe/Istanbul")
    start = None
    if body.starts_at:
        try:
            start = datetime.strptime(body.starts_at, "%Y-%m-%dT%H:%M").replace(tzinfo=zone)
        except ValueError:
            raise HTTPException(422, "Geçerli bir gün ve saat girin.") from None
        now_local = datetime.now(timezone.utc)
        if start < now_local - timedelta(minutes=5) or start > now_local + timedelta(days=60):
            raise HTTPException(422, "Mülakat saati şimdiden itibaren en fazla 60 gün içinde olmalıdır.")
    with recruitment.write(actor.company_id) as cursor:
        if ats.application(cursor, actor, application_id)["closure"]:
            raise HTTPException(409, "Başvuru kapatılmış (ör. aday adaylıktan çekilmiş); yeni mülakat bağlantısı oluşturulmaz.")
        cursor.execute("""SELECT token,status,cv_text FROM interview_links
            WHERE company_id=? AND application_id=? ORDER BY created_at DESC LIMIT 1""",
            (actor.company_id, application_id))
        old = cursor.fetchone()
        if old is None:
            raise HTTPException(404, "Bu aday için yenilenecek mülakat bağlantısı yok.")
        if hr_flow_decisions.subject_ref(old["token"]) != body.expected_reference:
            raise HTTPException(409, "Mülakat bağlantısı başka bir işlemle değişti. Ekranı yenileyin.")
        cursor.execute("""SELECT 1 FROM interview_links WHERE company_id=? AND application_id=?
            AND status IN ('started','completed') LIMIT 1""", (actor.company_id, application_id))
        if old["status"] in ("started", "completed") or cursor.fetchone():
            raise HTTPException(409, "Başlamış veya tamamlanmış mülakat yenilenemez; mülakat kayıtları korunur.")
        cursor.execute("""SELECT f.schedule_id,s.starts_at FROM flow_scheduled_interviews f
            JOIN ats_schedules s ON s.id=f.schedule_id AND s.company_id=f.company_id
            WHERE f.company_id=? AND f.token=? AND s.status='planned'""", (actor.company_id, old["token"]))
        mapped = cursor.fetchone()
        if start is None and mapped and (datetime.fromisoformat(mapped["starts_at"]) + timedelta(hours=8)
                                         <= datetime.now(timezone.utc)):
            raise HTTPException(409, "Mevcut randevunun 8 saatlik mülakat süresi geçmiş; yeni gün ve saat seçin.")
        cursor.execute("SELECT document_id FROM ats_interview_cv_sources WHERE company_id=? AND token=?",
                       (actor.company_id, old["token"]))
        source = cursor.fetchone()
        # 1) Eski bağlantı geçersiz (kayıt korunur, kota iadesi için 'superseded').
        cursor.execute("""UPDATE interview_links SET status='superseded' WHERE token=? AND company_id=?
            AND status IN ('waiting','created','opened','expired','cancelled')""", (old["token"], actor.company_id))
        if cursor.rowcount != 1:
            raise HTTPException(409, "Mülakat bağlantısı durumu değişti. Ekranı yenileyin.")
        # 2) Yeni gün/saat (AI mülakatı: görüşmeci takvimini meşgul etmez; aynı aday için çakışma engellenir).
        schedule_id = mapped["schedule_id"] if mapped else None
        if start is not None:
            if schedule_id:
                cursor.execute("""UPDATE ats_schedules SET status='cancelled',revision=revision+1
                    WHERE company_id=? AND id=? AND status='planned'""", (actor.company_id, schedule_id))
            schedule_id = ats_workflow.save_schedule(actor, application_id, ats_workflow.Schedule(
                interviewer_id=actor.user_id, starts_at=start.isoformat(),
                ends_at=(start + timedelta(minutes=30)).isoformat(), kind="ai",
                notes="Mülakat bağlantısı İK tarafından yenilenirken belirlendi (aday teyidi değil)."),
                active_cursor=cursor)["id"]
            cursor.execute("""UPDATE flow_booking_jobs SET schedule_id=?,updated_at=?
                WHERE company_id=? AND application_id=?""", (schedule_id, ats.now(), actor.company_id, application_id))
        # 3) Yeni güvenli bağlantı (mevcut oluşturma akışı; CV metni ve kaynağı korunur).
        created = save_interview_link({"cv_text": old["cv_text"] or ""}, actor, application_id,
                                      cv_document_id=source["document_id"] if source else None,
                                      active_cursor=cursor)
        token = created["interview_id"]
        if schedule_id:
            cursor.execute("SELECT starts_at FROM ats_schedules WHERE company_id=? AND id=?",
                           (actor.company_id, schedule_id))
            window_start = datetime.fromisoformat(cursor.fetchone()["starts_at"])
            created["expires_at"] = (window_start + timedelta(hours=8)).isoformat()
            cursor.execute("UPDATE interview_links SET expires_at=? WHERE token=?", (created["expires_at"], token))
            cursor.execute("INSERT INTO flow_scheduled_interviews VALUES(?,?,?)",
                           (token, actor.company_id, schedule_id))
            created["starts_at"] = window_start.isoformat()
        recruitment.record(cursor, actor, "interview_link_refreshed", application_id)
    email = {"status": "not_requested"}
    if body.send_email:
        try:
            result = _dispatch_interview_email(token, actor)
            email = {"status": "provider_accepted", "message": result.get("message")}
        except HTTPException as error:
            email = {"status": "failed", "message": str(error.detail)}
    return {"interview_id": token, "interview_url": created["interview_url"],
            "starts_at": created.get("starts_at"), "expires_at": created["expires_at"],
            "previous_token_status": "superseded", "email": email,
            "notice": "Eski bağlantı geçersiz kılındı; kayıtları silinmedi. Yeni bağlantıyı yalnızca adayla paylaşın."}


class CandidateContactUpdate(ats_candidate_contact.CandidateContact):
    resend_starts_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


class InvitationResend(BaseModel):
    model_config = ConfigDict(extra="forbid")
    starts_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
    send_email: bool = True


def _resend_invitation(actor, application_id, starts_at=None, send_email=True):
    """Adayın güncel e-posta adresine davet bağlantısını tekrar gönderir; eski bağlantı geçersiz olur.
    Mülakat bağlantısı varsa yenilenir (başlamış/tamamlanmış mülakat korunur); yoksa ve aday henüz
    gün/saat seçmediyse uygunluk (gün/saat seçimi) bağlantısı yeni belirteçle gönderilir."""
    if "ai" not in actor.products:
        raise HTTPException(403, "Mülakat bağlantısı için AI mülakat aboneliği gerekiyor.")
    with closing(get_connection()) as connection:
        cursor = connection.cursor()
        ats.application(cursor, actor, application_id)
        cursor.execute("""SELECT token FROM interview_links WHERE company_id=? AND application_id=?
            ORDER BY created_at DESC LIMIT 1""", (actor.company_id, application_id))
        latest = cursor.fetchone()
    if latest:
        result = refresh_interview_link(application_id, InterviewLinkRefresh(
            expected_reference=hr_flow_decisions.subject_ref(latest["token"]), starts_at=starts_at,
            send_email=send_email), actor)
        return {"kind": "interview", "url": result["interview_url"], "expires_at": result["expires_at"],
                "starts_at": result.get("starts_at"), "email": result["email"], "notice": result["notice"]}
    if starts_at:
        raise HTTPException(409, "Aday henüz mülakat saatini seçmedi; gün/saat seçimi bağlantısı gönderilir. "
                                 "Saat alanını boş bırakın.")
    return hr_flow_booking.resend_availability(actor, application_id, send_email=send_email)


@app.put("/api/ik/ats/applications/{application_id}/candidate-contact")
def update_candidate_contact(application_id: str, body: CandidateContactUpdate,
                             actor: portal_access.Actor = Depends(require_ats_manager)):
    """Aday Bilgilerini Düzenle: aynı aday kaydı güncellenir (yeni kayıt oluşmaz); CV, ATS ve
    mülakat geçmişi korunur. İstenirse sonrasında davet bağlantısı yeni adrese tekrar gönderilir."""
    result = ats_candidate_contact.update_contact(actor, application_id, body)
    if body.resend_invitation:
        try:
            resend = _resend_invitation(actor, application_id, body.resend_starts_at)
            resend["status"] = "done"
        except HTTPException as error:
            resend = {"status": "not_sent", "message": str(error.detail)}
        if resend.get("status") == "done":
            if result.get("change_id"):
                ats_candidate_contact.mark_resend(actor, result["change_id"], resend)
            else:
                ats_candidate_contact.record_standalone_resend(actor, application_id, resend)
        result["resend"] = resend
    result.pop("change_id", None)
    return result


@app.post("/api/ik/ats/applications/{application_id}/invitation/resend")
def resend_candidate_invitation(application_id: str, body: InvitationResend,
                                actor: portal_access.Actor = Depends(require_ats_manager)):
    """Mülakat Bağlantısını Tekrar Gönder (bilgi değişikliği olmadan)."""
    result = _resend_invitation(actor, application_id, body.starts_at, body.send_email)
    ats_candidate_contact.record_standalone_resend(actor, application_id, result)
    return result


@app.post("/api/ik/ats/applications/{application_id}/ai-interview", status_code=201)
def create_linked_ai_interview(application_id: str, fields: LinkedInterview,
                               actor: portal_access.Actor = Depends(require_combined)):
    text = ats_matching.source_text(UPLOAD_DIRECTORY,actor,application_id,fields.document_id) if fields.document_id else ''
    return save_interview_link({'cv_text':text}, actor, application_id,cv_document_id=fields.document_id)



# SELİN automated candidate-to-training case flow (tenant-scoped and opt-in).
# Existing ATS, interview, PDF and Academy routes remain unchanged.
class SelinStart(BaseModel):
    document_id: str = Field(min_length=1,max_length=64)


@app.post("/api/ik/selin/applications/{application_id}/start",status_code=201)
def selin_start(application_id: str,body: SelinStart,
                actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return selin_workflow.begin(actor,application_id,body.document_id,UPLOAD_DIRECTORY,
                                save_interview_link,send_interview_invitation_email)


class SelinAutomationOption(BaseModel):
    enabled: bool


@app.get("/api/ik/selin/automation")
def selin_automation_get(actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return selin_workflow.automation_settings(actor)


@app.put("/api/ik/selin/automation")
def selin_automation_put(body: SelinAutomationOption,
                         actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return selin_workflow.configure_automation(actor,body.enabled)


class SelinIntakeDecision(BaseModel):
    action: str = Field(pattern="^(start|skip)$")


# FLOW is a job-specific, evidence-grounded ATS pre-screening workflow.
# These operations do not create interviews, reject applicants, or send messages.
class FlowPermissionDecision(BaseModel):
    decision: str = Field(pattern="^(approved|declined)$")


class FlowPermissionRequest(BaseModel):
    document_id: str = Field(min_length=1,max_length=64)


@app.post("/api/ik/flow/positions/{position_id}/screen")
def flow_screen_position(position_id: str,offset: int = 0,
                         actor: portal_access.Actor = Depends(require_ats)):
    return hr_flow_screening.screen_position(actor,position_id,UPLOAD_DIRECTORY,offset=offset)


@app.post("/api/ik/flow/applications/{application_id}/permission")
def flow_request_interview_permission(application_id: str,body: FlowPermissionRequest,
                                      actor: portal_access.Actor = Depends(require_ats)):
    return hr_flow_screening.request_permission(actor,application_id,body.document_id)


@app.post("/api/ik/flow/permissions/{request_id}/decision")
def flow_decide_interview_permission(request_id: str,body: FlowPermissionDecision,
                                     actor: portal_access.Actor = Depends(require_ats_manager)):
    return hr_flow_screening.decide_permission(actor,request_id,body.decision,
                                              on_approved=hr_flow_booking.enqueue)


@app.post("/api/ik/flow/applications/{application_id}/booking/retry")
def flow_retry_booking(application_id: str, actor: portal_access.Actor = Depends(require_ats_manager)):
    """Başarısız uygunluk/davet işini İK yöneticisinin açık kararıyla yeniden kuyruğa alır.
    Sağlayıcının kabul ettiği e-posta veya mevcut mülakat bağlantısı varsa reddedilir (mükerrer koruma)."""
    return hr_flow_booking.retry_failed(actor, application_id)


def start_booked_flow(actor, application_id, document_id):
    def create(candidate, approved_actor, app_id, *, cv_document_id):
        return save_interview_link(candidate, approved_actor, app_id, cv_document_id=cv_document_id,
                                   flow_booking=True)

    def send(token, approved_actor):
        with closing(get_connection()) as db:
            cursor = db.cursor()
            cursor.execute("""SELECT s.starts_at FROM flow_booking_jobs b JOIN ats_schedules s
                ON s.company_id=b.company_id AND s.application_id=b.application_id AND s.id=b.schedule_id
                WHERE b.company_id=? AND b.application_id=? AND s.status='planned'""",
                (approved_actor.company_id,application_id))
            appointment = cursor.fetchone()
        if not appointment:
            raise HTTPException(409,"Görüşme takvimi değişmiş.")
        return _dispatch_interview_email(token,approved_actor,scheduled_at=appointment["starts_at"])

    reissued = _reissue_after_cancellation(actor, application_id, create, send)
    if reissued is not None:
        return reissued
    return selin_workflow.begin(actor, application_id, document_id, UPLOAD_DIRECTORY,
                                create, send, booked=True)


def _reissue_after_cancellation(actor, application_id, create, send):
    """Aday randevuyu iptal edip yeniden saat seçtiyse: iptal edilen bağlantı yeniden AÇILMAZ; yeni seçilen
    randevuya bağlı YENİ bir mülakat bağlantısı üretilir ve gönderilir (CV kaynağı ve geçmiş korunur)."""
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("SELECT id FROM selin_cases WHERE company_id=? AND application_id=?",
                       (actor.company_id, application_id))
        case = cursor.fetchone()
        cursor.execute("""SELECT token,status,cv_text FROM interview_links WHERE company_id=? AND application_id=?
            ORDER BY created_at DESC LIMIT 1""", (actor.company_id, application_id))
        latest = cursor.fetchone()
        if not case or not latest or latest["status"] != "cancelled":
            return None
        cursor.execute("SELECT document_id FROM ats_interview_cv_sources WHERE company_id=? AND token=?",
                       (actor.company_id, latest["token"]))
        source = cursor.fetchone()
    result = create({"cv_text": latest["cv_text"] or ""}, actor, application_id,
                    cv_document_id=source["document_id"] if source else None)
    send(result["interview_id"], actor)
    return selin_workflow.get_case(actor.company_id, case["id"])


WINDOW_NOTICE = (
    '<section class="info" aria-labelledby="window-title"><h2 id="window-title">Mülakatınız Hakkında Önemli Bilgi</h2>'
    '<p>Seçeceğiniz gün ve saatten itibaren mülakat bağlantınız <strong>8 saat</strong> boyunca kullanıma açık olacaktır.</p>'
    '<p>Bu 8 saatlik süre içerisinde size uygun olan herhangi bir zamanda mülakatınızı başlatabilirsiniz.</p>'
    '<p>Lütfen mülakatınızı tamamlayabileceğiniz bir gün ve saat seçiniz. Süre dolduğunda mülakat bağlantınız '
    'otomatik olarak kapanacaktır.</p></section>')
CANDIDATE_PAGE_CSS = (
    "body{margin:0;font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1d2733;background:#f4f7fb}"
    "main{max-width:640px;margin:0 auto;padding:20px 16px 48px}h1{font-size:1.45rem;color:#0b2e73;margin:.2em 0 .6em}"
    "h2{font-size:1.1rem;color:#0b2e73;margin:0 0 .4em}.card,.info{background:#fff;border:1px solid #d9e1ea;"
    "border-radius:12px;padding:14px 16px;margin:12px 0}.info{border-color:#f2c94c;background:#fffaeb}"
    "label{display:block;font-weight:600;margin:.4em 0}select,input,textarea,button{font:inherit;width:100%;"
    "box-sizing:border-box;min-height:44px;border-radius:8px;border:1px solid #9aa9bb;padding:8px 10px}"
    "button{background:#0b2e73;color:#fff;border:0;font-weight:700;cursor:pointer;margin-top:10px}"
    "button.secondary{background:#fff;color:#b42318;border:1px solid #b42318}"
    ":focus-visible{outline:3px solid #f59e0b;outline-offset:2px}.muted{color:#5f6b7a;font-size:.92rem}"
    "ul{padding-left:1.1em}.ok{color:#1f7a45;font-weight:700}.wait{color:#92400e;font-weight:700}")


def _local(value):
    return datetime.fromisoformat(value).astimezone(hr_flow_automation.LOCAL_ZONE) if isinstance(value, str) \
        else value.astimezone(hr_flow_automation.LOCAL_ZONE)


def candidate_page(title, body, *, status=200):
    return HTMLResponse(
        '<!doctype html><html lang="tr"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>ERNASA · {escape(title)}</title><style>{CANDIDATE_PAGE_CSS}</style></head>'
        f'<body><main id="main"><h1>{escape(title)}</h1>{body}</main></body></html>',
        status_code=status, headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})


TR_DAYS = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")


def _slot_label(slot):
    value = datetime.strptime(slot, "%Y-%m-%dT%H:%M")
    return f"{value:%d.%m.%Y} {TR_DAYS[value.weekday()]} {value:%H:%M}"


def _slot_select(slots, name="starts_at", keep=None):
    if not slots:
        return '<p class="wait">Şu anda uygun saat kalmadı. Lütfen daha sonra tekrar deneyin.</p>'
    options = "".join(
        f'<option value="{escape(slot)}"{" selected" if slot == keep else ""}>'
        f'{_slot_label(slot)}'
        '</option>' for slot in slots)
    return (f'<label for="{name}">Gün ve saat (Türkiye saati)</label>'
            f'<select id="{name}" name="{name}" required>{options}</select>')


def booking_page(message, *, form=False, status=200, view=None):
    if view and view["automated"]:
        parts = [f'<p role="status">{escape(message)}</p>']
        current = view.get("current")
        if current:
            begin, end = hr_flow_automation.window_for(current)
            parts.append('<section class="card" aria-labelledby="current-title"><h2 id="current-title">Mevcut randevunuz</h2>'
                         f'<p>Mülakat bağlantısı erişim başlangıcı: <strong>{_local(begin):%d.%m.%Y %H:%M}</strong><br>'
                         f'Erişim bitişi: <strong>{_local(end):%d.%m.%Y %H:%M}</strong> (8 saat, Türkiye saati)</p></section>')
        parts.append(WINDOW_NOTICE)
        if form or (view["changeable"] and current):
            action = "Randevuyu değiştir" if current else "Gün ve saati onayla"
            parts.append('<form method="post" class="card">' + _slot_select(view["slots"], keep=view.get("keep"))
                         + f'<button type="submit">{action}</button></form>')
            if current:
                parts.append('<form method="post" class="card" aria-labelledby="cancel-title"><input type="hidden" name="cancel" value="1">'
                             '<h2 id="cancel-title">Randevuyu iptal et</h2>'
                             '<p class="muted">Randevunuzu iptal ederseniz mevcut mülakat bağlantınız geçersiz olur. Uygunluk bağlantınız '
                             'geçerli olduğu sürece yeni bir saat seçebilirsiniz; yeni saat seçerseniz size yeni bağlantı gönderilir. '
                             'Randevu iptali adaylıktan çekilme anlamına gelmez.</p>'
                             '<label for="reason">İptal gerekçesi (isteğe bağlı)</label>'
                             '<textarea id="reason" name="reason" maxlength="500" rows="2"></textarea>'
                             '<button type="submit" class="secondary">Randevuyu iptal et</button></form>')
        return candidate_page("Mülakat için gün ve saat seçimi", "".join(parts), status=status)
    fields = (
        '<form method="post"><label>Görüşme saati (Türkiye saati) '
        '<input type="datetime-local" name="starts_at" required></label>'
        '<p><button type="submit">Görüşme saatini onayla</button></p></form>'
    ) if form else ""
    return HTMLResponse(
        '<!doctype html><html lang="tr"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>ERNASA · Mülakat Uygunluğu</title>'
        '<main><h1>Mülakat için uygun gün ve saat</h1>'
        f'<p>{escape(message)}</p>{fields}</main></html>',
        status_code=status, headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})


# ERNASA HR FLOW · İK Karar Merkezi. Mevcut ATS, takvim ve Akademi V9 kayıtlarını kullanır.
# Bu uçlar adaya e-posta göndermez; nihai karar yalnızca firma yöneticisine aittir.
@app.get("/api/ik/flow/decision-center")
def flow_decision_center(actor: portal_access.Actor = Depends(require_combined)):
    return hr_flow_decisions.list_center(actor)


@app.get("/api/ik/flow/decision-center/{application_id}")
def flow_decision_center_detail(application_id: str, actor: portal_access.Actor = Depends(require_combined)):
    return hr_flow_decisions.detail(actor, application_id)


@app.post("/api/ik/flow/decision-center/{application_id}/decision")
def flow_decision_center_decide(application_id: str, body: hr_flow_decisions.Decision,
                                actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return hr_flow_decisions.decide(actor, application_id, body)


@app.post("/api/ik/flow/decision-center/{application_id}/report/regenerate")
def flow_decision_center_regenerate_report(application_id: str, actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return hr_flow_decisions.regenerate_report(actor, application_id)


@app.get("/mulakat-uygunluk/{token}")
def flow_booking_page(token: str, request: Request):
    portal = portal_access.portal_for(request)
    if not portal or not __import__("re").fullmatch(r"[A-Za-z0-9_-]{43}",token):
        raise HTTPException(404)
    view = hr_flow_automation.booking_view(token,portal.slug)
    job = view["job"]
    if job["status"] != "waiting":
        if view["automated"]:
            return booking_page("Randevunuz kaydedildi. Mülakat bağlantınız e-postayla iletilir ve seçtiğiniz saatte "
                                "erişime açılır." if view["changeable"] else
                                "Mülakatınız başladığı veya tamamlandığı için randevu değiştirilemez.", view=view)
        return booking_page("Görüşme saatiniz kaydedildi. Davet e-postası hazırlandığında gönderilecek.")
    # HR FLOW İK Karar Merkezi: adayın bağlantıyı ilk açtığı an (en iyi çaba, sayfayı bozmaz).
    hr_flow_decisions.record_candidate_event_now(job["company_id"],job["application_id"],token,
                                                 "availability_link_opened")
    if view["automated"]:
        return booking_page("Şirketin sunduğu uygun gün ve saatlerden birini seçin.", form=True, view=view)
    return booking_page("Önümüzdeki 30 gün içinde 30 dakikalık görüşme için uygun bir saat seçin.",form=True)


@app.post("/mulakat-uygunluk/{token}")
def flow_confirm_booking(token: str, request: Request, starts_at: str = Form("", max_length=16),
                         cancel: str = Form("", max_length=1), reason: str = Form("", max_length=500)):
    portal = portal_access.portal_for(request)
    if not portal or not __import__("re").fullmatch(r"[A-Za-z0-9_-]{43}",token):
        raise HTTPException(404)
    try:
        if cancel == "1":
            hr_flow_automation.change(token,portal.slug,cancel=True,reason=reason)
        elif not starts_at:
            raise HTTPException(422,"Geçerli bir gün ve saat seçin.")
        else:
            hr_flow_automation.change(token,portal.slug,starts_at)
    except HTTPException as error:
        try:
            view = hr_flow_automation.booking_view(token,portal.slug)
        except HTTPException:
            view = None
        return booking_page(str(error.detail),form=error.status_code in (409,422),status=error.status_code,view=view)
    return RedirectResponse(url=request.url.path,status_code=303,headers={"Referrer-Policy":"no-referrer"})


@app.get("/basvuru-takip/{token}")
def flow_tracking_page(token: str):
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{43}",token):
        raise HTTPException(404)
    data = hr_flow_automation.tracking(token)
    parts = [f'<section class="card" aria-labelledby="st"><h2 id="st">Güncel durum</h2>'
             f'<p><strong>{escape(data["position"])}</strong></p><p class="ok" role="status">{escape(data["label"])}</p></section>']
    if data["window"]:
        parts.append('<section class="card"><h2>Mülakat erişim penceresi</h2>'
                     f'<p>Başlangıç: <strong>{_local(data["window"]["starts_at"]):%d.%m.%Y %H:%M}</strong><br>'
                     f'Bitiş: <strong>{_local(data["window"]["ends_at"]):%d.%m.%Y %H:%M}</strong> (8 saat, Türkiye saati)</p></section>')
    items = "".join(f'<li>{escape(m["title"])} — '
                    f'{"gönderildi" if m["sent"] else "henüz gönderilmedi" if m["status"] in ("prepared","retry","sending") else "gönderilemedi"}'
                    f' <span class="muted">({_local(m["created_at"]):%d.%m.%Y %H:%M})</span></li>' for m in data["messages"])
    parts.append(f'<section class="card"><h2>Bilgilendirmeler</h2><ul>{items or "<li>Henüz bilgilendirme yok.</li>"}</ul></section>')
    options = "".join(f'<option value="{k}">{escape(v)}</option>' for k, v in hr_flow_automation.REQUEST_KINDS.items())
    parts.append('<form method="post" class="card" aria-labelledby="rq"><h2 id="rq">Talep, KVKK başvurusu veya teknik sorun</h2>'
                 f'<label for="kind">Talep türü</label><select id="kind" name="kind">{options}</select>'
                 '<label for="message">Açıklama (isteğe bağlı)</label><textarea id="message" name="message" maxlength="1000" rows="3"></textarea>'
                 '<button type="submit">Talebi gönder</button>'
                 '<p class="muted">Teknik bir sorun yaşarsanız alternatif katılım için bu formu kullanabilirsiniz. '
                 'Talepleriniz işe alım kararını etkilemez. İşe alım kararlarını yapay zekâ vermez.</p></form>')
    if data["state"] != "withdrawn":
        parts.append(f'<form method="post" action="/basvuru-takip/{escape(token)}/cekil" class="card" aria-labelledby="wd">'
                     '<h2 id="wd">Adaylık sürecinden çekil</h2>'
                     '<p class="muted">Bu işlem yalnızca randevunuzu değil, bu pozisyondaki başvurunuzu sonlandırır. '
                     'Yalnızca randevu saatinizi değiştirmek veya iptal etmek istiyorsanız mülakat saat seçim sayfanızı kullanın.</p>'
                     '<label for="wd-reason">Gerekçe (isteğe bağlı)</label>'
                     '<textarea id="wd-reason" name="reason" maxlength="1000" rows="2"></textarea>'
                     '<label><input type="checkbox" name="confirm" value="1" required style="width:auto;min-height:0"> '
                     'Bu pozisyon için adaylık sürecinden çekilmek istediğimi onaylıyorum.</label>'
                     '<button type="submit" class="secondary">Adaylıktan çekil</button></form>')
    return candidate_page("Başvuru takibi", "".join(parts))


@app.post("/basvuru-takip/{token}/cekil")
def flow_tracking_withdraw(token: str, reason: str = Form("", max_length=1000), confirm: str = Form("", max_length=1)):
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{43}",token):
        raise HTTPException(404)
    try:
        hr_flow_cancellations.candidate_withdraw(token, reason, confirm)
    except HTTPException as error:
        return candidate_page("Başvuru takibi", f'<p role="alert">{escape(str(error.detail))}</p>'
                              f'<p><a href="/basvuru-takip/{escape(token)}">Takip sayfasına dön</a></p>', status=error.status_code)
    return candidate_page("Başvuru takibi", '<p role="status" class="ok">Adaylık sürecinden çekildiniz. Bilginiz İK ekibine '
                          'iletildi. Başvuru kayıtlarınız KVKK kapsamındaki saklama süresince korunur.</p>'
                          f'<p><a href="/basvuru-takip/{escape(token)}">Takip sayfasına dön</a></p>')


@app.post("/basvuru-takip/{token}")
def flow_tracking_request(token: str, request: Request, kind: str = Form(..., max_length=20),
                          message: str = Form("", max_length=1000)):
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{43}",token):
        raise HTTPException(404)
    try:
        result = hr_flow_automation.submit_request(token, hr_flow_automation.CandidateRequest(kind=kind, message=message))
    except HTTPException as error:
        return candidate_page("Başvuru takibi", f'<p role="alert">{escape(str(error.detail))}</p>', status=error.status_code)
    return candidate_page("Başvuru takibi", f'<p role="status" class="ok">{escape(result["notice"])}</p>'
                          f'<p><a href="/basvuru-takip/{escape(token)}">Takip sayfasına dön</a></p>')


@app.get("/api/ik/flow/hr-notifications")
def flow_hr_notifications(actor: portal_access.Actor = Depends(require_combined)):
    return hr_flow_cancellations.list_notifications(actor)


@app.post("/api/ik/flow/hr-notifications/{notification_id}/read")
def flow_hr_notification_read(notification_id: str, actor: portal_access.Actor = Depends(require_combined)):
    if not __import__("re").fullmatch(r"[a-f0-9]{32}", notification_id):
        raise HTTPException(404, "Bildirim bulunamadı.")
    return hr_flow_cancellations.mark_read(actor, notification_id)


@app.post("/api/ik/flow/applications/{application_id}/withdraw")
def flow_application_withdraw(application_id: str, body: hr_flow_cancellations.WithdrawRequest,
                              actor: portal_access.Actor = Depends(require_combined)):
    """Adayın (e-posta/telefon gibi başka kanaldan) adaylıktan çekildiğini İK kaydeder. CV/ATS/mülakat korunur."""
    require_manager(actor)
    return hr_flow_cancellations.hr_withdraw(actor, application_id, body)


@app.get("/api/ik/flow/positions/{position_id}/automation")
def flow_position_automation(position_id: str, actor: portal_access.Actor = Depends(require_combined)):
    return hr_flow_automation.get_config(actor, position_id)


@app.put("/api/ik/flow/positions/{position_id}/automation")
def flow_position_automation_set(position_id: str, body: hr_flow_automation.AutomationConfig,
                                 actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return hr_flow_automation.configure(actor, position_id, body)


@app.get("/api/ik/flow/reports")
def flow_reports(actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return hr_flow_automation.reports(actor)


@app.get("/api/ik/selin/intake/{application_id}/contact-status")
def flow_application_contact_status(application_id: str,
                                    actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    with closing(get_connection()) as db:
        ats.application(db.cursor(),actor,application_id)
    return hr_flow_contacts.contact_status(actor.company_id,application_id)


@app.get("/api/ik/selin/intake")
def selin_intake_list(actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return {"applications":ats_public_cv.list_intake(actor.company_id)}


@app.post("/api/ik/selin/intake/{application_id}/decision")
def selin_intake_decide(application_id: str,body: SelinIntakeDecision,
                        actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return ats_public_cv.decide_intake(actor,application_id,body.action,
                                       UPLOAD_DIRECTORY,save_interview_link,
                                       send_interview_invitation_email)


@app.get("/api/ik/selin/cases")
def selin_cases(actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return {"cases":selin_workflow.list_cases(actor.company_id)}


@app.get("/api/ik/selin/cases/{case_id}")
def selin_case(case_id: str,actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return selin_workflow.get_case(actor.company_id,case_id)


@app.get("/api/ik/selin/cases/{case_id}/evidence")
def hr_flow_case_evidence(case_id: str,
                          actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return hr_flow_evidence.case_evidence(actor.company_id,case_id)


@app.get("/api/ik/selin/cases/{case_id}/report.pdf")
def selin_case_pdf(case_id: str,actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    data=selin_workflow.archived_pdf(actor.company_id,case_id)
    return Response(data,media_type="application/pdf",
                    headers={"Content-Disposition":'attachment; filename="ERNASA_SELIN_Mulakat_Raporu.pdf"'})


@app.get("/api/ik/selin/cases/{case_id}/evaluation")
def selin_case_evaluation(case_id: str,actor: portal_access.Actor = Depends(require_combined)):
    require_manager(actor)
    return selin_workflow.evaluation(actor.company_id,case_id)


@app.get("/api/ik/ats/applications/{application_id}/documents/{document_id}/match")
def match_ats_document(application_id: str, document_id: str,
                       actor: portal_access.Actor = Depends(require_ats)):
    return ats_matching.evidence_match(UPLOAD_DIRECTORY, actor, application_id, document_id)

def _ocr_service_extract(pdf_bytes: bytes):
    """Call a separate authenticated Render OCR process; never log CV contents."""
    import httpx
    from urllib.parse import urlparse

    url = os.getenv("ERNASA_OCR_SERVICE_URL", "").strip().rstrip("/")
    key = os.getenv("ERNASA_OCR_SHARED_KEY", "")
    if not url or len(key) < 32:
        raise HTTPException(503, "OCR servisi henüz yapılandırılmadı.")
    endpoint = urlparse(url)
    if (endpoint.scheme != "https" or not endpoint.hostname or
            not endpoint.hostname.endswith(".onrender.com") or endpoint.username or
            endpoint.password or endpoint.query or endpoint.fragment or endpoint.path not in ("", "/")):
        raise HTTPException(503, "OCR servis adresi güvenli yapılandırılmadı.")
    try:
        with httpx.Client(timeout=httpx.Timeout(80.0, connect=8.0), follow_redirects=False) as client:
            response = client.post(url + "/extract", content=pdf_bytes,
                headers={"content-type": "application/pdf", "x-ernasa-ocr-key": key})
        if response.status_code != 200:
            # Map only allowlisted machine error codes; never forward raw provider
            # responses or disclose document text to the candidate-facing UI.
            error_codes = {
                "encrypted_pdf": "PDF şifreli; şifresiz belge gereklidir.",
                "unsupported_pdf": "PDF sayfa sayısı desteklenen sınırın dışında.",
                "invalid_pdf": "PDF yapısı okunamadı; belgeyi yeniden PDF olarak kaydedin.",
                "invalid_page_dimensions": "PDF sayfa boyutları OCR için uygun değil.",
                "image_too_large": "PDF sayfası OCR sınırını aşıyor.",
                "ocr_engine_failed": "OCR motoru bu PDF sayfasını işleyemedi.",
                "no_text_detected": "OCR görüntüde yeterli okunabilir metin bulamadı.",
                "ocr_timeout": "OCR zaman aşımına uğradı; daha sade PDF ile tekrar deneyin.",
            }
            try:
                code = str(response.json().get("detail") or "")
            except (ValueError, TypeError, AttributeError):
                code = ""
            import logging
            logging.getLogger(__name__).warning(
                "ATS OCR service returned status=%d reason=%s",
                response.status_code, code if code in error_codes else "unknown"
            )
            if response.status_code in (401, 403):
                raise HTTPException(503, "OCR servisi yetkilendirme hatası; sistem yöneticisi kontrol etmeli.")
            raise HTTPException(422, error_codes.get(
                code, "OCR bu PDF'yi işleyemedi; orijinal belgeyi kontrol edin."))
        result = response.json()
        text = str(result.get("text") or "")[:16000]
        if len(text.strip()) < 35 or not result.get("review_required"):
            raise HTTPException(422, "OCR yeterli metin çıkaramadı; manuel inceleme gerekiyor.")
        return {"text": text, "pages_read": int(result.get("pages_read") or 0),
                "review_required": True,
                "notice": "OCR çıktısı hatalı olabilir. Yalnızca CV'deki mesleki bilgileri doğruladıktan sonra ATS karşılaştırmasını başlatın."}
    except httpx.TimeoutException:
        raise HTTPException(504, "OCR süresi doldu. Lütfen daha sonra tekrar deneyin.") from None
    except httpx.HTTPError:
        raise HTTPException(503, "OCR servisine ulaşılamadı. Başvurunun mevcut durumu korundu.") from None
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(502, "OCR servisinden geçerli sonuç alınamadı.") from None


@app.post("/api/ik/ats/applications/{application_id}/documents/{document_id}/ocr-preview")
def ocr_ats_document_preview(application_id: str, document_id: str,
                             actor: portal_access.Actor = Depends(require_ats_manager)):
    """Private, on-demand extraction. No ATS writes, automatic mails or hiring decisions."""
    from pathlib import Path
    from ats import get_document

    path, _, _ = get_document(UPLOAD_DIRECTORY, actor, application_id, document_id)
    if Path(path).suffix.lower() != ".pdf":
        raise HTTPException(422, "OCR yalnızca PDF belgelerine uygulanabilir.")
    if Path(path).stat().st_size > 8 * 1024 * 1024:
        raise HTTPException(413, "OCR için PDF en fazla 8 MB olabilir.")
    with Path(path).open("rb") as source:
        pdf_bytes = source.read(8 * 1024 * 1024 + 1)
    if len(pdf_bytes) > 8 * 1024 * 1024 or not pdf_bytes.startswith(b"%PDF-"):
        raise HTTPException(422, "Geçerli PDF belgesi bulunamadı.")
    response = _ocr_service_extract(pdf_bytes)
    return JSONResponse(response, headers={"Cache-Control": "no-store"})


class ATSManualCVText(BaseModel):
    text: str = Field(min_length=10,max_length=40000)


@app.post("/api/ik/ats/applications/{application_id}/documents/{document_id}/match-text")
def match_ats_document_supplied_text(
        application_id: str, document_id: str, body: ATSManualCVText,
        actor: portal_access.Actor = Depends(require_ats)):
    # No persistence: reviewer-entered evidence is scored only for this request.
    # The original CV, completed interviews, answers and reports remain untouched.
    return ats_matching.evidence_match(
        UPLOAD_DIRECTORY,actor,application_id,document_id,override_text=body.text)


def save_interview_link(candidate, _ik, application_id=None, *, ernasa_invite=False, partner_questions=None,
                        partner_template=None, draft_id=None, cv_evidence=(), cv_document_id=None,
                        active_cursor=None, introduction=None, flow_booking=False):
    company_name = _ik.company_name if _ik.portal else candidate.get("company", "")
    if _ik.portal and not company_name:
        raise HTTPException(503, "Doğrulanmış firma unvanı alınamadı.")
    if _ik.portal and "company" in candidate and candidate["company"] != company_name:
        raise HTTPException(422, "Firma bilgisi doğrulanmış portal unvanıyla eşleşmiyor.")
    interview_id = secrets.token_urlsafe(32)

    created_at = datetime.now(timezone.utc)
    expires_at = created_at + timedelta(hours=8)

    position_id = candidate.get("position_id") if _ik.portal else None
    position = candidate.get("position", "")
    transaction = recruitment.write(_ik.company_id) if active_cursor is None else nullcontext(active_cursor)
    with transaction as cursor:
        if _ik.portal:
            if application_id is not None:
                application = ats.application(cursor,_ik,application_id)
                if application['closure']:
                    raise HTTPException(409, 'Kapalı başvuruda mülakat oluşturulamaz.')
                candidate = {**{key:application[key] for key in ('name','phone','email')}, **candidate}
                candidate["name"] = ats.validate_candidate_name(candidate["name"])
                position_id, position = application['position_id'], application['position']
            elif position_id is not None:
                if 'ats' not in _ik.products:
                    raise HTTPException(403, "ATS aboneliği gerekiyor.")
                if not isinstance(position_id, str) or len(position_id) > 64:
                    raise HTTPException(400, "Geçersiz pozisyon.")
                position = recruitment.position_name(cursor, _ik.company_id, position_id)
                recruitment.staff_position(cursor, _ik, position_id)
            if flow_booking:
                hr_flow_contacts.require_fresh_approval(cursor,_ik.company_id,application_id,cv_document_id)
                cursor.execute("""SELECT s.id,s.starts_at FROM flow_booking_jobs b
                    JOIN ats_schedules s ON s.company_id=b.company_id
                        AND s.application_id=b.application_id AND s.id=b.schedule_id
                    WHERE b.company_id=? AND b.application_id=? AND s.status='planned'""",
                    (_ik.company_id,application_id))
                appointment = cursor.fetchone()
                if not appointment:
                    raise HTTPException(409,"Onaylı görüşme saati bulunamadı.")
                expires_at = datetime.fromisoformat(appointment["starts_at"]) + timedelta(hours=8)
            recruitment.enforce_interview_quota(cursor, _ik)
            template = (partner_template if partner_questions else portal_access.control_call(
                _ik.portal,"interview_template",id=str(_ik.company_id),position_id=position_id or ""))
            if draft_id:
                cursor.execute("""DELETE FROM ik_partner_drafts WHERE id=? AND company_id=?
                    AND created_by=? AND expires_at>?""",(draft_id,_ik.company_id,_ik.user_id,created_at.isoformat()))
                if cursor.rowcount != 1:
                    raise HTTPException(409,"CV soru taslağı kullanılmış veya süresi dolmuş.")
        identity = create_interview_identity(cursor)
        cursor.execute("""
            INSERT INTO interview_links (
                token, name, phone, email, company, position, expires_at,
                created_at, status, cv_text, company_id, position_id, created_by, application_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (interview_id, candidate.get("name", ""), candidate.get("phone", ""),
              candidate.get("email", ""), company_name, position, expires_at.isoformat(),
              created_at.isoformat(), "waiting", candidate.get("cv_text", ""),
              _ik.company_id, position_id, _ik.user_id, application_id))
        if _ik.portal:
            if flow_booking:
                cursor.execute("INSERT INTO flow_scheduled_interviews VALUES(?,?,?)",
                               (interview_id,_ik.company_id,appointment["id"]))
            if cv_document_id:
                cursor.execute("INSERT INTO ats_interview_cv_sources VALUES (?,?,?)",
                               (interview_id,_ik.company_id,cv_document_id))
            if ernasa_invite:
                cursor.execute("INSERT INTO ik_ernasa_invites VALUES (?,?,?)",
                               (interview_id,_ik.company_id,_ik.user_id))
            if partner_questions:
                cursor.execute("INSERT INTO ik_partner_interviews(token,company_id,question_count) VALUES (?,?,?)",
                               (interview_id,_ik.company_id,len(partner_questions)))
                if introduction is not None:
                    cursor.execute("INSERT INTO ik_partner_introductions(token,company_id,question) VALUES (?,?,?)",
                                   (interview_id,_ik.company_id,introduction))
                if cv_evidence:
                    cursor.execute("INSERT INTO ik_partner_cv_evidence VALUES (?,?,?)",
                                   (interview_id,_ik.company_id,json.dumps(cv_evidence,ensure_ascii=False)))
                for number, question in enumerate(partner_questions,1):
                    if number <= 10:
                        cursor.execute("INSERT INTO interview_questions VALUES (?,?,?)",(interview_id,number,question))
                    else:
                        cursor.execute("INSERT INTO ik_partner_extra_questions(token,question_number,question) VALUES (?,?,?)",
                                       (interview_id,number,question))
            if template:
                cursor.execute("INSERT INTO ik_interview_template_snapshots VALUES (?,?,?,?,?)",
                    (interview_id,_ik.company_id,template["name"],template["language"],
                     json.dumps(template["questions"],ensure_ascii=False)))
                if not partner_questions:
                    for number, question in enumerate(template["questions"],1):
                        cursor.execute("INSERT INTO interview_questions VALUES (?,?,?)",
                                       (interview_id,number,question["text"]))
            recruitment.record(cursor, _ik, "interview_link_created", interview_id)

    origin = _ik.portal.origin if _ik.portal else legacy_ik_origin()
    return {
        "success": True,
        "candidate_number": identity["candidate_number"],
        "security_code": identity["security_code"],
        "interview_id": interview_id,
        "expires_at": expires_at.isoformat(),
        "created_at": created_at.isoformat(),
        "validity_hours": 8,
        "status": "waiting",
        "name": candidate.get("name",""),
        "email": candidate.get("email",""),
        "phone": candidate.get("phone",""),
        "company": company_name,
        "position": position,
        "interview_url": f"{origin}/interview/{interview_id}"
    }


def ernasa_invite_service(tenant, slug, port, runtime, evaluator=None):
    """An in-process adapter installed only by the isolated CONTROL launcher."""
    portal = portal_access.Portal(slug, f"http://{slug}.ernasa.com:{port}")

    def invoke(operation, founder_id, profile, *, name="", email="", token="", filename="", cv=b"",
               extras=(), introduction=None, template=None):
        if profile['id'] != tenant or profile['name'] != 'ERNASA' or not profile['ai_allowed']:
            raise HTTPException(403,"ERNASA davet hesabı etkin değil.")
        if operation == "prepare":
            review = partner_interview.analyze_cv(runtime,filename,cv)
            token = secrets.token_hex(16)
            now = datetime.now(timezone.utc)
            with recruitment.write(tenant) as cursor:
                cursor.execute("DELETE FROM ik_partner_drafts WHERE company_id=? AND expires_at<=?",(tenant,now.isoformat()))
                cursor.execute("INSERT INTO ik_partner_drafts VALUES (?,?,?,?,?,?,?)",
                    (token,tenant,founder_id,name,email,json.dumps(review,ensure_ascii=False),(now+timedelta(hours=1)).isoformat()))
            return token
        if operation in ("draft","create"):
            with closing(get_connection()) as db:
                cursor = db.cursor()
                cursor.execute("""SELECT name,email,suggestions FROM ik_partner_drafts
                    WHERE id=? AND company_id=? AND created_by=? AND expires_at>?""",
                    (token,tenant,founder_id,datetime.now(timezone.utc).isoformat()))
                draft = cursor.fetchone()
            if draft is None:
                raise HTTPException(404,"CV soru taslağı bulunamadı.")
            review = json.loads(draft["suggestions"])
            if isinstance(review,list):
                review = {"suggestions":review,"cv_evidence":[]}
            locked = partner_interview.first_round_questions(template)
            if operation == "draft":
                return {"name":draft["name"],"locked":locked,**review}
            if locked is None:
                raise HTTPException(409,"Onaylı 10 Türkçe soru yapılandırılmadı.")
            if not 2 <= len(extras) <= 3 or any(not question or len(question)>700 for question in extras):
                raise HTTPException(400,"İki veya üç geçerli ek soru girin.")
            if introduction is not None:
                introduction = introduction.strip()
                if not 1 <= len(introduction) <= PARTNER_INTRODUCTION_LIMIT:
                    raise HTTPException(400,"Tanışma sorusu 1–700 karakter olmalıdır.")
            actor = portal_access.Actor(company_id=tenant, role='founder', portal=portal, user_id=founder_id,
                company_name=profile['name'], products=('ai',),
                interview_quota=profile['interview_quota'], month_bounds=tuple(profile['month_bounds']))
            result = save_interview_link({"name":draft["name"],"email":draft["email"],"position":"ERNASA Satış Ortağı"},
                                         actor,ernasa_invite=True,partner_questions=locked+list(extras),
                                         partner_template=template,draft_id=token,
                                         cv_evidence=review["cv_evidence"],introduction=introduction)
            return result["interview_id"]
        with closing(get_connection()) as db:
            cursor = db.cursor()
            query = """SELECT i.token,i.name,i.email,i.status,i.position,i.expires_at,p.question_count,p.report,p.error
                FROM ik_ernasa_invites n JOIN interview_links i ON i.token=n.token AND i.company_id=n.company_id
                LEFT JOIN ik_partner_interviews p ON p.token=i.token AND p.company_id=i.company_id
                WHERE n.company_id=?"""
            if operation == "list":
                cursor.execute(query + " ORDER BY i.created_at DESC LIMIT 100", (tenant,))
                return [invitation(row) for row in cursor.fetchall()]
            cursor.execute(query + " AND i.token=?", (tenant,token))
            row = cursor.fetchone()
            if row is None:
                raise HTTPException(404,"Davet bulunamadı.")
            result = invitation(row)
            if row["status"] == "completed":
                result["answers"] = [dict(item) for item in portal_interviews.answers(cursor,token,row["question_count"] or 10).values()]
                result["introduction_note"] = portal_interviews.introduction_note(cursor,token,tenant)
                cursor.execute("SELECT criteria FROM ik_partner_cv_evidence WHERE token=? AND company_id=?",(token,tenant))
                cv = cursor.fetchone()
                result["cv_evidence"] = json.loads(cv["criteria"]) if cv else []
                cursor.execute("SELECT job_fit_analysis FROM interview_reports WHERE token=?", (token,))
                analysis = cursor.fetchone()
                if analysis and analysis["job_fit_analysis"] != "Sentetik mülakat değerlendirmesi.":
                    result["analysis"] = analysis["job_fit_analysis"]
        if operation != "evaluate":
            return result
        if row["status"] != "completed" or not row["question_count"]:
            raise HTTPException(409,"Tamamlanmış kilitli mülakat gerekir.")
        report, error = None, None
        try:
            if evaluator is None:
                raise RuntimeError("İzole ortamda AI değerlendirme sağlayıcısı yapılandırılmadı.")
            report = partner_interview.assessment(result["answers"],evaluator)
        except (ValueError, RuntimeError) as failure:
            error = str(failure)
        except Exception:
            error = "AI değerlendirme sağlayıcısı yanıt vermedi veya işlem tamamlanamadı."
        with recruitment.write(tenant) as cursor:
            cursor.execute("""UPDATE ik_partner_interviews SET report=COALESCE(?,report),error=?
                WHERE token=? AND company_id=?""",(json.dumps(report,ensure_ascii=False) if report else None,error,token,tenant))
        return token

    def invitation(row):
        data = dict(row)
        if data["status"] in ("waiting","created","opened") and _link_deadline_passed(data):
            data["status"] = "expired"
        data["url"] = f"{portal.origin}/interview/{row['token']}"
        return data

    return invoke
def _link_deadline_passed(interview: dict) -> bool:
    """The eight-hour deadline limits STARTING, not finishing."""
    expires = datetime.fromisoformat(interview["expires_at"])
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) >= expires


def _intro_question() -> str:
    return (
        "Merhaba, hoş geldiniz. Bu görüşmede sizi ve çalışma deneyimlerinizi "
        "biraz daha yakından tanımaya çalışacağım. Burada doğru ya da yanlış "
        "cevap yok; soruları kendi deneyimlerinize göre rahatça yanıtlayabilirsiniz. "
        "Hazırsanız, öncelikle kendinizden biraz bahseder misiniz?"
    )


@app.get("/api/interview-links/{token}")
def get_interview_link(token: str, company_id: int | None = Depends(portal_access.candidate_company)):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM interview_links WHERE token = ? AND company_id IS NOT DISTINCT FROM ? AND status IS DISTINCT FROM 'new'", (token, company_id))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Mülakat bağlantısı bulunamadı.")
        interview = dict(row)
        cursor.execute("SELECT name,language,questions FROM ik_interview_template_snapshots WHERE token=? AND company_id=?",
                       (token,company_id))
        template = cursor.fetchone()
        language = template["language"] if template else "tr"
        cursor.execute("SELECT question_count FROM ik_partner_interviews WHERE token=? AND company_id=?",(token,company_id))
        partner = cursor.fetchone()
        question_count = partner["question_count"] if partner else snapshot_question_count(template)
        sales_round = None
        if partner or (template and language == "tr" and template["name"] in {
            "ERNASA B2B Satış Ortağı", "ERNASA B2B Satış Ortağı · 1. Tur",
        }):
            sales_round = "first"
        elif template and language == "en" and question_count == 1:
            sales_round = "english_demo"
        status = interview["status"]
        if status == "superseded":
            raise HTTPException(status_code=410, detail="Bu mülakat bağlantısı İK tarafından yenilendi. Lütfen e-postanıza gönderilen en güncel bağlantıyı kullanın.")
        if status == "cancelled":
            raise HTTPException(status_code=410, detail="Bu mülakat randevusu iptal edildi ve bağlantı geçersiz kılındı. Yeni bir saat seçtiyseniz e-postanıza gönderilen en güncel bağlantıyı kullanın.")
        pending = status in ("waiting", "created", "opened")
        window = portal_interviews.availability(cursor, interview, company_id) if pending else None
        expired = status == "expired" or (pending and
            (window["state"] == "expired" if window else _link_deadline_passed(interview)))
        expires_at = window.get("expires_at",interview["expires_at"]) if window else interview["expires_at"]
        if expired:
            # Yalnızca bilgilendirme: başlatma endpoint'i 410 engelini korur.
            return {
                "success": True,
                "candidate": {key: interview.get(key) for key in ("name", "company", "position")},
                "expires_at": expires_at,
                "status": "expired",
                "language": language,
                "question_count": question_count,
                "sales_round": sales_round,
                "can_start": False,
            }
        return {
            "success": True,
            "candidate": {key: interview.get(key) for key in ("name", "company", "position")},
            "expires_at": expires_at,
            "status": status,
            "language": language,
            "question_count": question_count,
            "sales_round": sales_round,
            "scheduled_at": window.get("starts_at") if window else None,
            "schedule_state": window["state"] if window else None,
            "can_start": not window or window["state"] == "available",
        }
    finally:
        connection.close()


@app.get("/api/interview-links/{token}/company-logo")
def candidate_logo(token: str, request: Request, company_id: int | None = Depends(portal_access.candidate_company)):
    if company_id is None:
        raise HTTPException(404, "Firma logosu bulunamadı.")
    get_interview_link(token, company_id)
    return logo_response(portal_access.logo(portal_access.portal_for(request), company_id))


@app.get("/interview/{token}")
def open_interview(token: str, company_id: int | None = Depends(portal_access.candidate_company)):
    if company_id is not None:
        get_interview_link(token, company_id)
    return FileResponse(FRONTEND_DIR / "index.html")


@app.post("/api/interviews/{token}/opened")
def mark_interview_opened(token: str, company_id: int | None = Depends(portal_access.candidate_company)):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM interview_links WHERE token = ? AND company_id IS NOT DISTINCT FROM ? AND status IS DISTINCT FROM 'new'", (token, company_id))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Mülakat bağlantısı bulunamadı.")
        interview = dict(row)
        status = interview["status"]
        if status == "superseded":
            raise HTTPException(status_code=410, detail="Bu mülakat bağlantısı İK tarafından yenilendi. Lütfen e-postanıza gönderilen en güncel bağlantıyı kullanın.")
        if status == "cancelled":
            raise HTTPException(status_code=410, detail="Bu mülakat randevusu iptal edildi ve bağlantı geçersiz kılındı. Yeni bir saat seçtiyseniz e-postanıza gönderilen en güncel bağlantıyı kullanın.")
        pending = status in ("waiting", "created", "opened")
        window = portal_interviews.availability(cursor, interview, company_id) if pending else None
        if status == "expired" or (pending and
                (window["state"] == "expired" if window else _link_deadline_passed(interview))):
            raise HTTPException(status_code=410, detail="Mülakata başlama süresi dolmuş.")
        # HR FLOW İK Karar Merkezi: adayın bağlantıyı ilk açtığı an (yalnızca firma portalı).
        opened_event = pending and hr_flow_decisions.interview_event(cursor, token, company_id, "interview_link_opened")
        if window and window["state"] != "available":
            if opened_event:
                connection.commit()
            return {"success":True,"can_start":False}
        if status in ("waiting", "created"):
            cursor.execute("UPDATE interview_links SET status = ? WHERE token = ? AND status = ?", ("opened", token, status))
            connection.commit()
        elif opened_event:
            connection.commit()
        return {"success": True}
    finally:
        connection.close()


@app.post("/api/interviews/{token}/start")
def start_interview(token: str, company_id: int | None = Depends(portal_access.candidate_company)):
    if company_id is not None:
        return portal_interviews.start(token, company_id, _link_deadline_passed, _intro_question, generate_interview_question)
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT * FROM interview_links WHERE token = ? AND company_id IS NOT DISTINCT FROM ? AND status IS DISTINCT FROM 'new'", (token, company_id))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Mülakat bağlantısı bulunamadı.")
        interview = dict(row)
        status = interview["status"]
        if status == "superseded":
            raise HTTPException(status_code=410, detail="Bu mülakat bağlantısı İK tarafından yenilendi. Lütfen e-postanıza gönderilen en güncel bağlantıyı kullanın.")
        if status == "cancelled":
            raise HTTPException(status_code=410, detail="Bu mülakat randevusu iptal edildi ve bağlantı geçersiz kılındı. Yeni bir saat seçtiyseniz e-postanıza gönderilen en güncel bağlantıyı kullanın.")
        if status == "completed":
            raise HTTPException(status_code=409, detail="Bu mülakat zaten tamamlandı.")
        if status == "expired":
            raise HTTPException(status_code=410, detail="Mülakata başlama süresi dolmuş.")
        if status != "started":
            if status not in ("waiting", "created", "opened"):
                raise HTTPException(status_code=409, detail="Mülakat durumu geçersiz.")
            if _link_deadline_passed(interview):
                cursor.execute("UPDATE interview_links SET status = 'expired' WHERE token = ? AND status IN ('waiting', 'created', 'opened')", (token,))
                connection.commit()
                raise HTTPException(status_code=410, detail="Mülakata başlama süresi dolmuş.")
            # Starting is persisted BEFORE the deadline, so later requests can continue.
            cursor.execute("UPDATE interview_links SET status = 'started' WHERE token = ? AND status IN ('waiting', 'created', 'opened')", (token,))
            connection.commit()

        # A started candidate may reopen the interview after the 8-hour deadline.
        cursor.execute("SELECT question_number, question, answer FROM interview_answers WHERE token = ? ORDER BY question_number ASC", (token,))
        rows = cursor.fetchall()
        unique = {}
        for answer_row in rows:
            unique.setdefault(answer_row["question_number"], answer_row)
        if len(unique) >= 10:
            raise HTTPException(status_code=409, detail="Bu mülakat zaten tamamlandı.")
        if not unique:
            next_number, question = 1, _intro_question()
        else:
            next_number = max(unique) + 1
            history = "\n".join(f"Soru {r['question_number']}: {r['question']}\nCevap: {r['answer']}" for r in unique.values())
            question = generate_interview_question(
                cv_text=interview.get("cv_text", "") or "",
                position=interview.get("position", "") or "",
                previous_answers=history,
                question_number=next_number,
            )
        return {"success": True, "status": "started", "question_number": next_number, "question": question}
    finally:
        connection.close()


@app.post("/api/interviews/{token}/answer")
def submit_interview_answer(token: str, payload: dict, company_id: int | None = Depends(portal_access.candidate_company)):
    if company_id is not None:
        return portal_interviews.submit(token, company_id, payload, _intro_question, generate_interview_question)
    answer = str(payload.get("answer", "")).strip()
    question_number = int(payload.get("question_number", 1))
    question_text = str(payload.get("question", "")).strip()
    if not answer:
        raise HTTPException(
            status_code=400,
            detail="Cevap boş bırakılamaz."
        )

    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute(
            """
            SELECT * FROM interview_links
            WHERE token = ? AND company_id IS NOT DISTINCT FROM ? AND status IS DISTINCT FROM 'new'
            """,
            (token, company_id)
        )

        row = cursor.fetchone()

        if not row:
            raise HTTPException(
                status_code=404,
                detail="Mülakat bağlantısı bulunamadı."
            )
        interview = dict(row)
        if interview["status"] != "started":
            raise HTTPException(
                status_code=409,
                detail="Cevap göndermek için mülakatın başlamış olması gerekir."
            )
        # An already-started interview is allowed to finish after expires_at.
        cv_text = interview.get("cv_text", "") or ""
        position = interview.get("position", "") or ""



        cursor.execute(
            """
            INSERT INTO interview_answers (
                token,
                question_number,
                question,
                answer,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                token,
                question_number,
                question_text,
                answer,
                datetime.now(timezone.utc).isoformat()
            )
        )

        connection.commit()
        cursor.execute(
            """
            SELECT question_number, question, answer
            FROM interview_answers
            WHERE token = ?
            ORDER BY question_number ASC
            """,
            (token,)
        )

        history_rows = cursor.fetchall()

        previous_answers = "\n".join(
            [
                f"Soru {row['question_number']}: {row['question']}\n"
                f"Cevap: {row['answer']}"
                for row in history_rows
            ]
        )
        if question_number >= 10:
            cursor.execute(
                """
                UPDATE interview_links
                SET status = ?
                WHERE token = ?
                """,
                ("completed", token)
            )
            connection.commit()

            return {
                "success": True,
                "completed": True,
                "message": "Mülakat tamamlandı.",
                "question_number": 10,
                "question": None
            }
        next_question_number = question_number + 1

        ai_question = generate_interview_question(
            cv_text=cv_text,
            position=position,
            previous_answers=previous_answers,
            question_number=next_question_number
        )

        return {
            "success": True,
            "message": "Cevap kaydedildi.",
            "question_number": next_question_number,
            "question": ai_question
        }

    finally:
        connection.close()

@app.get("/api/hr/interviews")
def get_hr_interviews(_ik: portal_access.Actor = Depends(require_ai)):
    return candidate_listing(_ik, ai_only=True)


@app.get("/api/ik/candidates")
def get_company_candidates(actor: portal_access.Actor = Depends(require_company)):
    return candidate_listing(actor)


def candidate_listing(_ik: portal_access.Actor, ai_only=False):
    scope, params = recruitment.scope(_ik)
    if ai_only and _ik.portal:
        scope += " AND status IS DISTINCT FROM 'new'"
    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute(
            f"""
            SELECT
                token,
                name,
                phone,
                email,
                company,
                position,
                status,
                expires_at,
                created_at, position_id, evaluation_status, assigned_user_id
            FROM interview_links
            WHERE {scope}
            ORDER BY token DESC
            """,
            params
        )

        rows = cursor.fetchall()
        for row in rows:
            token = row["token"]
            if row["status"] in ("waiting", "created", "opened") and _link_deadline_passed(dict(row)):
                cursor.execute(
                    "UPDATE interview_links SET status = 'expired' WHERE token = ? AND status IN ('waiting', 'created', 'opened')",
                    (token,)
                )

            cursor.execute(
                """
                SELECT COUNT(DISTINCT question_number) AS answer_count
                FROM interview_answers
                WHERE token = ? AND question_number BETWEEN 1 AND 10
                """,
                (token,)
            )

            answer_count = cursor.fetchone()["answer_count"]

            if answer_count >= 10 and row["status"] in ("started", "completed"):
                cursor.execute(
                    """
                    UPDATE interview_links
                    SET status = ?
                    WHERE token = ? AND NOT EXISTS (SELECT 1 FROM ik_partner_interviews p WHERE p.token=interview_links.token)
                    """,
                    ("completed", token)
                )

        connection.commit()

        cursor.execute(
            f"""
            SELECT
                token,
                name,
                phone,
                email,
                company,
                position,
                status,
                expires_at,
                created_at, position_id, evaluation_status, assigned_user_id
            FROM interview_links
            WHERE {scope}
            ORDER BY token DESC
            """,
            params
        )

        rows = cursor.fetchall()
        interviews = []
        for row in rows:
            item = dict(row)
            item["validity_hours"] = 8
            item["created_at_estimated"] = False
            if not item.get("created_at") and item.get("expires_at"):
                try:
                    expiry = datetime.fromisoformat(item["expires_at"])
                    item["estimated_created_at"] = (expiry - timedelta(hours=8)).isoformat()
                    item["created_at_estimated"] = True
                except (TypeError, ValueError):
                    item["estimated_created_at"] = None
            else:
                item["estimated_created_at"] = None
            interviews.append(item)
        return {"success": True, "interviews": interviews}

    finally:
        connection.close()

@app.post("/api/hr/interviews/{token}/assessment")
def retry_interview_assessment(token: str, actor: portal_access.Actor = Depends(require_manager)):
    require_ai(actor)
    return {"assessment_status": interview_assessments.retry(actor,token)}


@app.get("/api/hr/interviews/{token}")
def get_hr_interview_detail(token: str, _ik: portal_access.Actor = Depends(require_ai)):
    scope, params = recruitment.scope(_ik)
    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute(
            f"""
            SELECT
                token,
                name,
                phone,
                email,
                company,
                position,
                status,
                expires_at,
                created_at,
                cv_text
            FROM interview_links
            WHERE token = ? AND {scope} AND status IS DISTINCT FROM 'new'
            """,
            (token, *params)
        )

        interview_row = cursor.fetchone()

        if not interview_row:
            raise HTTPException(
                status_code=404,
                detail="Mülakat bulunamadı."
            )

        cursor.execute(
            """
            SELECT
                question_number,
                question,
                answer,
                created_at
            FROM interview_answers
            WHERE token = ?
            ORDER BY question_number ASC
            """,
            (token,)
        )

        answer_rows = cursor.fetchall()
        unique_answers = {}

        for row in answer_rows:
            question_number = row["question_number"]

            if question_number not in unique_answers:
                unique_answers[question_number] = row

        answer_rows = list(unique_answers.values())
        interview_data = dict(interview_row)
        if _ik.portal and (_ik.role == 'hr_staff' or interview_data['status'] != 'completed'):
            return {"success": True, "interview": interview_data,
                    "answers": [dict(row) for row in answer_rows], "job_fit_analysis": ""}

        interview_answers_text = "\n\n".join(
            [
                f"Soru {row['question_number']}: {row['question']}\n"
                f"Cevap: {row['answer']}"
                for row in answer_rows
            ]
        )
        cursor.execute(
            """
            SELECT job_fit_analysis
            FROM interview_reports
            WHERE token = ?
            """,
            (token,)
        )

        saved_report = cursor.fetchone()
        if _ik.portal:
            assessment_status = interview_assessments.status(cursor,_ik.company_id,token,bool(saved_report))
            cursor.execute("SELECT 1 FROM ik_partner_interviews WHERE token=? AND company_id=?", (token,_ik.company_id))
            can_retry = cursor.fetchone() is None and assessment_status in ("not_started","failed")
            return {"success": True, "interview": interview_data, "answers": [dict(row) for row in answer_rows],
                    "job_fit_analysis": saved_report["job_fit_analysis"] if saved_report else "",
                    "assessment_status":assessment_status, "can_retry_assessment":can_retry,
                    "assessment": interview_assessments.detail(cursor,_ik.company_id,token)}
        if saved_report:
            job_fit_analysis = saved_report["job_fit_analysis"]
        else:
            cv_text = interview_data.get("cv_text", "") or ""
            job_fit_analysis = generate_job_fit_analysis(
                cv_text=cv_text,
                position=interview_data.get("position", "") or "",
                interview_answers=interview_answers_text
            )
            cursor.execute(
                """
                INSERT INTO interview_reports
                    (token, job_fit_analysis, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT (token) DO NOTHING
                """,
                (
                    token,
                    job_fit_analysis,
                    datetime.now(timezone.utc).isoformat()
                )
            )

            connection.commit()



        return {
            "success": True,
            "interview": interview_data,
            "answers": [dict(row) for row in answer_rows],
            "job_fit_analysis": job_fit_analysis
        }

    finally:
        connection.close()
@app.get("/api/hr/interviews/{token}/pdf")
def download_interview_pdf(token: str, _ik: portal_access.Actor = Depends(require_ai)):
    if _ik.portal and _ik.role not in portal_access.PDF_ROLES:
        raise HTTPException(403, "PDF raporu için yetkiniz yok.")
    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute(
            """
            SELECT
                token,
                name,
                company,
                position,
                status,
                application_id
            FROM interview_links
            WHERE token = ? AND company_id IS NOT DISTINCT FROM ? AND status IS DISTINCT FROM 'new'
            """,
            (token, _ik.company_id)
        )

        interview_row = cursor.fetchone()

        if not interview_row:
            raise HTTPException(
                status_code=404,
                detail="Mülakat bulunamadı."
            )
        if _ik.portal and interview_row['status'] != 'completed':
            raise HTTPException(409, "PDF için mülakat tamamlanmış olmalıdır.")

        cursor.execute(
            """
            SELECT
                question_number,
                question,
                answer
            FROM interview_answers
            WHERE token = ?
            ORDER BY question_number ASC
            """,
            (token,)
        )

        answer_rows = cursor.fetchall()

        # Aynı soru numarasının PDF'de tekrar etmesini engelle
        unique_answers = {}
        for row in answer_rows:
            question_number = row["question_number"]
            if question_number not in unique_answers:
                unique_answers[question_number] = row

        answer_rows = list(unique_answers.values())
        interview = dict(interview_row)
        cursor.execute("SELECT job_fit_analysis FROM interview_reports WHERE token = ?", (token,))
        report = cursor.fetchone()
        analysis = report["job_fit_analysis"].strip() if report and report["job_fit_analysis"] else ""
        if analysis == "Sentetik mülakat değerlendirmesi.":
            analysis = ""
        cursor.execute("SELECT language FROM ik_interview_template_snapshots WHERE token=? AND company_id=?",
                       (token,_ik.company_id))
        template = cursor.fetchone()
        english = bool(template and template["language"] == "en")
        labels = ("Candidate Interview Report","Candidate","Company","Position","AI Interview Assessment",
                  "Assessment not performed","Interview Questions and Answers","Question","Answer") if english else (
                  "Aday Mülakat Raporu","Aday","Firma","Pozisyon","AI Mülakat Değerlendirmesi",
                  "Değerlendirme yapılmadı","Mülakat Soruları ve Cevapları","Soru","Cevap")
        title, name_label, company_label, position_label, assessment, absent, answers_title, question, answer = labels
        buffer, document, styles, story = recruitment_pdf.layout(
            title, FRONTEND_DIR / "assets" / "ernasalogo.png",
            portal_access.logo(_ik.portal, _ik.company_id))
        for label, key in ((name_label, "name"), (company_label, "company"), (position_label, "position")):
            story.append(recruitment_pdf.paragraph(f"{label}: {interview.get(key) or '—'}", styles["BodyText"]))
        if "ats" in _ik.products and interview["application_id"]:
            cursor.execute("SELECT document_id FROM ats_interview_cv_sources WHERE token=? AND company_id=?",
                           (token,_ik.company_id))
            source = cursor.fetchone()
            if source:
                try:
                    cv = ats_matching.evidence_match(UPLOAD_DIRECTORY,_ik,interview["application_id"],source["document_id"])
                except HTTPException as error:
                    if error.status_code != 404:
                        raise
                    message = ("CV match unavailable: the linked document could not be found." if english else "CV eşleşmesi gösterilemedi: bağlı belge bulunamadı.")
                else:
                    label = "CV–position match score" if english else "CV–pozisyon eşleşme puanı"
                    value = f'%{cv["match_score"]:g}' if cv["match_score"] is not None else (
                        "No score" if english else "Puan oluşmadı")
                    message = f"{label}: {value}"
                story.append(recruitment_pdf.paragraph(message, styles["BodyText"]))
        story.append(recruitment_pdf.paragraph(assessment, styles["Heading2"]))
        if _ik.portal:
            state = interview_assessments.status(cursor,_ik.company_id,token,bool(report))
            assessment_labels = {
                "not_started": ("Başlatılmadı","Not started"),
                "queued": ("Sırada","Queued"),
                "running": ("Devam ediyor","In progress"),
                "failed": ("Başarısız · İK panelinden yeniden denenebilir","Failed · HR can retry"),
                "completed": ("Tamamlandı","Completed"),
            }
            label = "Assessment status" if english else "Değerlendirme durumu"
            story.append(recruitment_pdf.paragraph(f"{label}: {assessment_labels[state][int(english)]}",styles["BodyText"]))
        for line in (analysis or absent).splitlines():
            if line.strip():
                story.append(recruitment_pdf.paragraph(line.strip(), styles["BodyText"]))
        story.append(Spacer(1, 10))
        note = portal_interviews.introduction_note(cursor,token,_ik.company_id)
        if note:
            story.append(recruitment_pdf.paragraph("Tanışma notu",styles["Heading2"]))
            story.append(recruitment_pdf.paragraph(note,styles["BodyText"]))
        story.append(recruitment_pdf.paragraph(answers_title, styles["Heading2"]))
        for row in answer_rows:
            story.append(recruitment_pdf.paragraph(f"{question} {row['question_number']}: {row['question']}", styles["BodyText"]))
            story.append(recruitment_pdf.paragraph(f"{answer}: {row['answer']}", styles["BodyText"]))
            story.append(Spacer(1, 3))

        document.build(story)

        buffer.seek(0)

        filename = f"ERNASA_{token}_Mulakat_Raporu.pdf"

        return StreamingResponse(
            buffer,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"'
            }
        )

    finally:
        connection.close()
