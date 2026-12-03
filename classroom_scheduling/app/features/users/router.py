from pathlib import Path
import math
import uuid
from urllib.parse import quote_plus
from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.dependencies import get_current_user_optional, require_admin, require_user
from app.core.exceptions import BotDetectedException
from app.core.security import create_access_token, generate_bot_challenge, verify_bot_submission
from app.features.users import service
from app.features.users.models import AccountRegistrationRequest, RequestStatus, User, UserRole
from app.features.users.schemas import (
    AccountRequestSchema,
    LoginSchema,
    PasswordChangeSchema,
    ProfileChangeSchema,
)

router = APIRouter(tags=["Users & Authentication"])
templates = Jinja2Templates(directory="app/templates")

AVATAR_UPLOAD_DIR = Path("app/static/uploads/avatars")
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".webp"}
ALLOWED_IMAGE_MIME_TYPES = {"image/jpeg", "image/pjpeg", "image/jfif", "image/png", "image/webp"}
MAX_AVATAR_BYTES = 5 * 1024 * 1024  # 5 MB

ALLOWED_DEPARTMENTS = {
    "Information Departement",
    "HRM Department",
    "Technology Department",
    "Education Department",
    "Engineering Department",
}


def _extract_validation_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    msg = err.get("msg", "Invalid input.")
    if msg.startswith("Value error, "):
        msg = msg[len("Value error, "):]
    return msg


def _admin_accounts_redirect(
    search_query: str = "",
    status_msg: str | None = None,
    error_msg: str | None = None,
    page: int = 1,
    rpage: int = 1,
) -> str:
    params = []
    if page > 1:
        params.append(f"page={page}")
    if rpage > 1:
        params.append(f"rpage={rpage}")
    if search_query.strip():
        params.append(f"q={quote_plus(search_query.strip())}")
    if status_msg:
        params.append(f"msg={quote_plus(status_msg)}")
    if error_msg:
        params.append(f"err={quote_plus(error_msg)}")
    if not params:
        return "/admin/accounts"
    return "/admin/accounts?" + "&".join(params)


@router.get("/auth/login", response_class=HTMLResponse)
def login_page(request: Request, current_user: User | None = Depends(get_current_user_optional)):
    if current_user:
        return RedirectResponse(url="/", status_code=302)
    challenge = generate_bot_challenge()
    return templates.TemplateResponse(
        request=request,
        name="users/login.html",
        context={"user": None, "challenge": challenge, "error": None},
    )


@router.post("/auth/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    website_url: str = Form(default=""),
    challenge_answer: str = Form(...),
    challenge_token: str = Form(...),
    db: Session = Depends(get_db),
):
    try:
        verify_bot_submission(website_url, challenge_answer, challenge_token, min_seconds=1)
        creds = LoginSchema(email=email, password=password)
    except (BotDetectedException, ValidationError) as exc:
        msg = exc.detail if isinstance(exc, BotDetectedException) else _extract_validation_error(exc)
        return templates.TemplateResponse(
            request=request,
            name="users/login.html",
            context={"user": None, "challenge": generate_bot_challenge(), "error": msg},
            status_code=400,
        )

    user = service.authenticate_user(db, creds.email, creds.password)
    if not user:
        return templates.TemplateResponse(
            request=request,
            name="users/login.html",
            context={
                "user": None,
                "challenge": generate_bot_challenge(),
                "error": "Invalid credentials or account not yet approved.",
            },
            status_code=401,
        )

    token = create_access_token({"sub": str(user.id), "role": user.role.value})
    redirect_url = "/" if user.role == UserRole.MASTER_ADMIN else "/instructor/schedules"
    response = RedirectResponse(url=redirect_url, status_code=302)
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=7200,
    )
    return response


@router.get("/auth/logout")
def logout():
    response = RedirectResponse(url="/", status_code=302)
    response.delete_cookie("access_token")
    return response


@router.get("/api/auth/check-availability")
def check_account_availability_api(
    employee_id: str = Query(default=""),
    email: str = Query(default=""),
    db: Session = Depends(get_db),
):
    result = service.check_account_availability(db, employee_id=employee_id, email=email)
    return JSONResponse(content=result)


@router.get("/auth/request-account", response_class=HTMLResponse)
def request_account_page(request: Request, current_user: User | None = Depends(get_current_user_optional)):
    if current_user:
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="users/request_account.html",
        context={
            "user": None,
            "challenge": generate_bot_challenge(),
            "form_data": {},
            "error": None,
            "success": None,
        },
    )


@router.post("/auth/request-account", response_class=HTMLResponse)
def request_account_submit(
    request: Request,
    employee_id: str = Form(...),
    full_name: str = Form(...),
    email: str = Form(...),
    department: str = Form(default=""),
    password: str = Form(...),
    confirm_password: str = Form(...),
    website_url: str = Form(default=""),
    challenge_answer: str = Form(default=""),
    challenge_token: str = Form(default=""),
    db: Session = Depends(get_db),
):
    preserved = {
        "employee_id": employee_id,
        "full_name": full_name,
        "email": email,
        "department": department,
    }

    try:
        if website_url:
            raise BotDetectedException("Bot submission detected.")

        if challenge_token:
            verify_bot_submission(website_url, challenge_answer, challenge_token, min_seconds=1)

        if department.strip() not in ALLOWED_DEPARTMENTS:
            raise ValueError("Please select a valid department from the dropdown.")

        if password != confirm_password:
            raise ValueError("Password and Confirm Password must match.")

        payload = AccountRequestSchema(
            employee_id=employee_id,
            full_name=full_name,
            email=email,
            department=department,
            password=password,
            confirm_password=confirm_password,
        )
    except (BotDetectedException, ValidationError, ValueError) as exc:
        if isinstance(exc, BotDetectedException):
            msg = exc.detail
        elif isinstance(exc, ValidationError):
            msg = _extract_validation_error(exc)
        else:
            msg = str(exc)

        return templates.TemplateResponse(
            request=request,
            name="users/request_account.html",
            context={
                "user": None,
                "challenge": generate_bot_challenge(),
                "form_data": preserved,
                "error": msg,
                "success": None,
            },
            status_code=400,
        )

    ok, msg = service.create_account_request(db, payload)
    if not ok:
        return templates.TemplateResponse(
            request=request,
            name="users/request_account.html",
            context={
                "user": None,
                "challenge": generate_bot_challenge(),
                "form_data": preserved,
                "error": msg,
                "success": None,
            },
            status_code=400,
        )

    return templates.TemplateResponse(
        request=request,
        name="users/request_account.html",
        context={
            "user": None,
            "challenge": generate_bot_challenge(),
            "form_data": {},
            "error": None,
            "success": msg,
        },
    )


def _render_profile_page(
    request: Request,
    db: Session,
    current_user: User,
    error: str | None = None,
    success: str | None = None,
    status_code: int = 200,
):
    service.ensure_schema_columns(db)
    return templates.TemplateResponse(
        request=request,
        name="users/profile.html",
        context={
            "user": current_user,
            "error": error,
            "success": success,
        },
        status_code=status_code,
    )


@router.get("/profile", response_class=HTMLResponse)
def profile_page(
    request: Request,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    return _render_profile_page(request, db, current_user)


@router.post("/profile", response_class=HTMLResponse)
@router.post("/profile/update", response_class=HTMLResponse)
def profile_update_submit(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    department: str = Form(default=""),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if current_user.role != UserRole.MASTER_ADMIN:
        return _render_profile_page(
            request,
            db,
            current_user,
            error="Instructor account information cannot be modified.",
            status_code=403,
        )

    try:
        payload = ProfileChangeSchema(full_name=full_name, email=email, department=department)
    except ValidationError as exc:
        return _render_profile_page(
            request, db, current_user, error=_extract_validation_error(exc), status_code=400
        )

    ok, msg = service.submit_profile_change(db, current_user, payload)
    if not ok:
        return _render_profile_page(request, db, current_user, error=msg, status_code=400)

    return _render_profile_page(request, db, current_user, success=msg)


@router.get("/profile/photo", response_class=HTMLResponse)
def profile_photo_page(
    request: Request,
    current_user: User = Depends(require_user),
):
    return templates.TemplateResponse(
        request=request,
        name="users/update_photo.html",
        context={
            "user": current_user,
            "error": None,
            "success": None,
        },
    )


@router.post("/profile/photo", response_class=HTMLResponse)
async def profile_photo_upload(
    request: Request,
    photo: UploadFile = File(...),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    if not photo or not photo.filename:
        return templates.TemplateResponse(
            request=request,
            name="users/update_photo.html",
            context={"user": current_user, "error": "Please select an image file first.", "success": None},
            status_code=400,
        )

    ext = Path(photo.filename).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS or (
        photo.content_type and photo.content_type.lower() not in ALLOWED_IMAGE_MIME_TYPES
    ):
        return templates.TemplateResponse(
            request=request,
            name="users/update_photo.html",
            context={
                "user": current_user,
                "error": "Invalid file type. Only JPG, JPEG, JFIF, PNG, or WEBP images are allowed.",
                "success": None,
            },
            status_code=400,
        )

    contents = await photo.read()
    if not contents:
        return templates.TemplateResponse(
            request=request,
            name="users/update_photo.html",
            context={"user": current_user, "error": "Uploaded file is empty.", "success": None},
            status_code=400,
        )

    if len(contents) > MAX_AVATAR_BYTES:
        return templates.TemplateResponse(
            request=request,
            name="users/update_photo.html",
            context={
                "user": current_user,
                "error": "Image file is too large. Maximum allowed size is 5 MB.",
                "success": None,
            },
            status_code=400,
        )

    AVATAR_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    save_ext = ".jpg" if ext == ".jfif" else ext
    safe_filename = f"user_{current_user.id}_{uuid.uuid4().hex[:12]}{save_ext}"
    destination = AVATAR_UPLOAD_DIR / safe_filename
    destination.write_bytes(contents)

    public_url = f"/static/uploads/avatars/{safe_filename}"
    _, msg = service.update_user_avatar(db, current_user, public_url)

    return templates.TemplateResponse(
        request=request,
        name="users/update_photo.html",
        context={
            "user": current_user,
            "error": None,
            "success": msg,
        },
    )


@router.post("/profile/photo/remove", response_class=HTMLResponse)
def profile_photo_remove(
    request: Request,
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    _, msg = service.remove_user_avatar(db, current_user)
    return templates.TemplateResponse(
        request=request,
        name="users/update_photo.html",
        context={
            "user": current_user,
            "error": None,
            "success": msg,
        },
    )


@router.get("/profile/change-password", response_class=HTMLResponse)
def profile_change_password_page(
    request: Request,
    current_user: User = Depends(require_user),
):
    return templates.TemplateResponse(
        request=request,
        name="users/change_password.html",
        context={
            "user": current_user,
            "pw_error": None,
            "pw_success": None,
        },
    )


@router.post("/profile/change-password", response_class=HTMLResponse)
def profile_change_password_submit(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_new_password: str = Form(...),
    current_user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    try:
        payload = PasswordChangeSchema(
            current_password=current_password,
            new_password=new_password,
            confirm_new_password=confirm_new_password,
        )
    except ValidationError as exc:
        return templates.TemplateResponse(
            request=request,
            name="users/change_password.html",
            context={
                "user": current_user,
                "pw_error": _extract_validation_error(exc),
                "pw_success": None,
            },
            status_code=400,
        )

    ok, msg = service.change_user_password(db, current_user, payload.current_password, payload.new_password)
    if not ok:
        return templates.TemplateResponse(
            request=request,
            name="users/change_password.html",
            context={
                "user": current_user,
                "pw_error": msg,
                "pw_success": None,
            },
            status_code=400,
        )

    return templates.TemplateResponse(
        request=request,
        name="users/change_password.html",
        context={
            "user": current_user,
            "pw_error": None,
            "pw_success": msg,
        },
    )


@router.get("/admin/accounts", response_class=HTMLResponse)
def admin_accounts_page(
    request: Request,
    page: int = Query(1, ge=1),
    rpage: int = Query(1, ge=1),
    q: str = "",
    msg: str | None = None,
    err: str | None = None,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    service.ensure_schema_columns(db)
    per_page = 5

    pending_all = (
        db.query(AccountRegistrationRequest)
        .filter(AccountRegistrationRequest.status == RequestStatus.PENDING)
        .order_by(AccountRegistrationRequest.id.desc())
        .all()
    )
    total_pending = len(pending_all)
    total_pages = max(1, math.ceil(total_pending / per_page))
    current_page = min(page, total_pages)
    start_idx = (current_page - 1) * per_page
    pending_accounts = pending_all[start_idx : start_idx + per_page]

    rejected_all = (
        db.query(AccountRegistrationRequest)
        .filter(AccountRegistrationRequest.status == RequestStatus.REJECTED)
        .order_by(AccountRegistrationRequest.id.desc())
        .all()
    )
    total_rejected = len(rejected_all)
    rejected_total_pages = max(1, math.ceil(total_rejected / per_page))
    current_rpage = min(rpage, rejected_total_pages)
    r_start_idx = (current_rpage - 1) * per_page
    rejected_accounts = rejected_all[r_start_idx : r_start_idx + per_page]

    instructor_accounts = service.search_instructor_accounts(db, q)

    return templates.TemplateResponse(
        request=request,
        name="users/admin_accounts.html",
        context={
            "user": current_user,
            "pending_accounts": pending_accounts,
            "pending_registrations": pending_accounts,
            "total_pending": total_pending,
            "page": current_page,
            "per_page": per_page,
            "total_pages": total_pages,
            "rejected_accounts": rejected_accounts,
            "total_rejected": total_rejected,
            "rpage": current_rpage,
            "rejected_total_pages": rejected_total_pages,
            "instructor_accounts": instructor_accounts,
            "search_query": q,
            "status_message": msg,
            "error_message": err,
        },
    )


@router.post("/admin/accounts/{req_id}/{decision}")
@router.post("/admin/accounts/registrations/{req_id}/{decision}")
@router.post("/admin/accounts/requests/{req_id}/{decision}")
def admin_decide_registration(
    req_id: int,
    decision: str,
    q: str = Form(default=""),
    page: int = Form(default=1),
    rpage: int = Form(default=1),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if decision == "delete":
        ok, msg = service.delete_registration_request(db, req_id)
    else:
        ok, msg = service.decide_registration_request(db, req_id, approve=(decision == "approve"))

    target_url = _admin_accounts_redirect(
        search_query=q,
        status_msg=msg if ok else None,
        error_msg=None if ok else msg,
        page=max(1, page),
        rpage=max(1, rpage),
    )
    return RedirectResponse(url=target_url, status_code=303)


@router.post("/admin/accounts/instructors/{user_id}/reservation-access")
def admin_toggle_instructor_reservations(
    user_id: int,
    allow_reservations: bool = Form(...),
    q: str = Form(default=""),
    page: int = Form(default=1),
    rpage: int = Form(default=1),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    ok, msg = service.set_instructor_reservation_access(db, user_id, allow_reservations=allow_reservations)
    target_url = _admin_accounts_redirect(
        search_query=q,
        status_msg=msg if ok else None,
        error_msg=None if ok else msg,
        page=max(1, page),
        rpage=max(1, rpage),
    )
    return RedirectResponse(url=target_url, status_code=303)


@router.post("/admin/accounts/instructors/{user_id}/delete")
def admin_delete_instructor_account(
    user_id: int,
    q: str = Form(default=""),
    page: int = Form(default=1),
    rpage: int = Form(default=1),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    ok, msg = service.delete_instructor_account(db, user_id)
    target_url = _admin_accounts_redirect(
        search_query=q,
        status_msg=msg if ok else None,
        error_msg=None if ok else msg,
        page=max(1, page),
        rpage=max(1, rpage),
    )
    return RedirectResponse(url=target_url, status_code=303)