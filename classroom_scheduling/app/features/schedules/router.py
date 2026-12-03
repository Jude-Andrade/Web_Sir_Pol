import json
import math
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Body, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user_optional, require_admin, require_instructor
from app.features.schedules import evsu_importer, service
from app.features.schedules.models import Reservation, SupportMessage
from app.features.schedules.schemas import ReservationCreateSchema
from app.features.users.models import RequestStatus, User, UserRole

router = APIRouter(tags=["Calendar & Reservations"])
templates = Jinja2Templates(directory="app/templates")
templates.env.filters["manila_dt_12h"] = service.format_manila_dt_12h
templates.env.filters["manila_time_12h"] = service.format_manila_time_12h
templates.env.filters["slot_range_12h"] = service.format_slot_range_12h

MANILA_TZ = timezone(timedelta(hours=8))

HELP_ACTIONS = [
    {
        "id": "check_schedules",
        "label": "Check Room Schedules",
        "keywords": ["schedule", "check", "room", "calendar", "available", "booked", "today", "date"],
        "answer": "Open the Calendar page, click any date to view room schedules, and expand a room dropdown to see booked or open slots.",
        "action_text": "Open Calendar",
        "action_url": "/",
    },
    {
        "id": "instructor_booking",
        "label": "Request a Classroom",
        "keywords": ["book", "reserve", "reservation", "request", "slot", "7:00", "9:00", "hour", "time"],
        "answer": "Log in as an Instructor, open Schedule Manager, select a date and room, choose an open slot between 7:00 AM and 9:00 PM, enter your subject code and purpose, and submit.",
        "action_text": "Go to Schedule Manager",
        "action_url": "/instructor/schedules",
    },
    {
        "id": "account_request",
        "label": "Request Instructor Account",
        "keywords": ["account", "register", "registration", "sign up", "approve", "approval", "login", "password"],
        "answer": "Open Request Account, submit your Instructor ID, full name, department, email, and password, then wait for Master Administrator approval before logging in.",
        "action_text": "Request Account",
        "action_url": "/auth/request-account",
    },
    {
        "id": "manage_requests",
        "label": "Manage / Cancel Requests",
        "keywords": ["pending", "approved", "rejected", "cancel", "forfeit", "status", "my requests"],
        "answer": "Instructors can track pending, approved, and rejected reservations—or cancel pending requests—in My Requests.",
        "action_text": "Open My Requests",
        "action_url": "/instructor/requests",
    },
]


def _format_support_ts(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(MANILA_TZ).strftime("%b %d, %I:%M %p")


def _server_time_payload() -> dict:
    now_manila = service.get_manila_now()
    return {
        "date": now_manila.date().isoformat(),
        "hour": now_manila.hour,
        "minute": now_manila.minute,
        "time_str": now_manila.strftime("%H:%M"),
        "timezone": "Asia/Manila",
    }


@router.get("/api/time/now")
def api_get_current_time():
    """Returns authoritative current Philippine Standard Time (Asia/Manila)."""
    return JSONResponse(content=_server_time_payload())


@router.get("/", response_class=HTMLResponse)
def public_calendar_homepage(
    request: Request,
    current_user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
):
    if current_user and current_user.role == UserRole.INSTRUCTOR:
        return RedirectResponse(url="/instructor/schedules", status_code=302)

    is_master_admin = bool(current_user and current_user.role == UserRole.MASTER_ADMIN)
    today = service.get_manila_now().date()
    booked_dates = service.get_booked_dates_for_month(db, today.year, today.month)
    return templates.TemplateResponse(
        request=request,
        name="public/calendar.html",
        context={
            "user": current_user,
            "calendar_mode": "admin" if is_master_admin else "public",
            "initial_year": today.year,
            "initial_month": today.month,
            "booked_dates_json": json.dumps(booked_dates),
        },
    )


@router.get("/admin/calendar", response_class=HTMLResponse)
def admin_calendar_page(
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    today = service.get_manila_now().date()
    booked_dates = service.get_booked_dates_for_month(db, today.year, today.month)
    return templates.TemplateResponse(
        request=request,
        name="public/calendar.html",
        context={
            "user": current_user,
            "calendar_mode": "admin",
            "initial_year": today.year,
            "initial_month": today.month,
            "booked_dates_json": json.dumps(booked_dates),
        },
    )


@router.get("/api/schedules/by-date")
def api_get_schedules_by_date(
    target_date: date = Query(..., description="ISO date YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """Returns classroom schedules for the clicked calendar date."""
    rooms_data = service.get_all_rooms_daily_schedule(db, target_date)

    approved_reservations = (
        db.query(Reservation)
        .filter(
            Reservation.reservation_date == target_date,
            Reservation.status == RequestStatus.APPROVED,
        )
        .all()
    )

    for room in rooms_data:
        room_id = room.get("id")
        room_name = (room.get("room_name") or "").strip().lower()
        for sched in room.get("schedules", []):
            if sched.get("id"):
                continue
            sched_subj = (sched.get("subject_code") or "").strip().upper()
            raw_start = (sched.get("start_time") or "").strip()
            norm_start = ""
            if ":" in raw_start:
                parts = raw_start.split(":")
                if parts[0].isdigit() and parts[1][:2].isdigit():
                    norm_start = f"{int(parts[0]):02d}:{int(parts[1][:2]):02d}"

            for res in approved_reservations:
                res_room_name = ""
                if getattr(res, "classroom", None):
                    res_room_name = (
                        getattr(res.classroom, "name", None)
                        or getattr(res.classroom, "room_name", None)
                        or ""
                    ).strip().lower()
                room_matches = (
                    (room_id is not None and res.classroom_id == room_id)
                    or (room_name and res_room_name == room_name)
                )
                res_start = res.start_time.strftime("%H:%M") if res.start_time else ""
                res_subj = (res.subject_code or "").strip().upper()
                if room_matches and res_subj == sched_subj and (not norm_start or res_start == norm_start):
                    sched["id"] = res.id
                    sched["is_evsu_official"] = bool(getattr(res, "is_evsu_official", False))
                    break

    return JSONResponse(
        content={
            "date": target_date.isoformat(),
            "formatted_date": target_date.strftime("%A, %B %d, %Y"),
            "server_now": _server_time_payload(),
            "rooms": rooms_data,
        }
    )


@router.get("/api/instructor/schedules/hourly")
def api_get_instructor_hourly_schedules(
    target_date: date = Query(..., description="ISO date YYYY-MM-DD"),
    current_user: User = Depends(require_instructor),
    db: Session = Depends(get_db),
):
    """Returns per-hour availability (7:00 AM - 9:00 PM) for the current instructor."""
    rooms_data = service.get_all_rooms_hourly_availability(
        db,
        target_date,
        current_user_id=current_user.id,
    )
    return JSONResponse(
        content={
            "date": target_date.isoformat(),
            "formatted_date": target_date.strftime("%A, %B %d, %Y"),
            "server_now": _server_time_payload(),
            "rooms": rooms_data,
        }
    )


@router.get("/api/schedules/booked-dates")
def api_get_booked_dates(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    db: Session = Depends(get_db),
):
    """Returns dates in the viewed month that have approved bookings."""
    booked = service.get_booked_dates_for_month(db, year, month)
    return JSONResponse(content={"booked_dates": booked})


@router.get("/help", response_class=HTMLResponse)
def help_page(request: Request, current_user: Optional[User] = Depends(get_current_user_optional)):
    return templates.TemplateResponse(
        request=request,
        name="public/help.html",
        context={"user": current_user},
    )


@router.post("/api/help/ai")
def api_help_ai(payload: dict = Body(default={})):
    question = (payload.get("question") or "").strip().lower()
    action_id = (payload.get("action_id") or "").strip()

    if action_id:
        for item in HELP_ACTIONS:
            if item["id"] == action_id:
                return JSONResponse(content={"matched": True, **item})

    best_item = None
    best_score = 0
    for item in HELP_ACTIONS:
        score = sum(1 for kw in item["keywords"] if kw in question)
        if score > best_score:
            best_score = score
            best_item = item

    if best_item and best_score > 0:
        return JSONResponse(content={"matched": True, **best_item})

    return JSONResponse(
        content={
            "matched": False,
            "id": "fallback",
            "label": "Guided Actions",
            "answer": "I answer questions based on predetermined system actions: checking room schedules, requesting classrooms (7:00 AM – 9:00 PM), instructor account registration, or managing requests. Pick a quick action chip or switch to the Master Admin tab to message the admin directly.",
            "action_text": None,
            "action_url": None,
        }
    )


def _extract_user_avatar(user_obj: Optional[User]) -> str:
    if not user_obj:
        return ""
    for attr in ("avatar_url", "profile_photo", "profile_pic", "photo_url", "profile_image", "image_url"):
        val = getattr(user_obj, attr, None)
        if isinstance(val, str) and val.strip():
            clean = val.strip()
            if not clean.startswith(("http://", "https://", "/")):
                return f"/static/{clean.lstrip('/')}"
            return clean
    return ""


@router.get("/api/help/admin-chat")
def api_get_admin_chat(
    thread_token: str = Query(default=""),
    current_user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
):
    master_admin = db.query(User).filter(User.role == UserRole.MASTER_ADMIN).first()
    admin_avatar_url = _extract_user_avatar(master_admin)

    if current_user and current_user.role == UserRole.MASTER_ADMIN:
        all_users = db.query(User).all()
        users_by_id = {u.id: u for u in all_users}
        users_by_name = {
            u.full_name.strip().lower(): u
            for u in all_users
            if getattr(u, "full_name", None)
        }

        def _resolve_sender_user(token: str, name: str) -> Optional[User]:
            if token.startswith("user_"):
                try:
                    uid = int(token.split("_", 1)[1])
                    if uid in users_by_id:
                        return users_by_id[uid]
                except ValueError:
                    pass
            return users_by_name.get((name or "").strip().lower())

        rows = db.query(SupportMessage).order_by(SupportMessage.id.asc()).all()
        threads: dict[str, dict] = {}
        for r in rows:
            t = threads.setdefault(
                r.thread_token,
                {
                    "thread_token": r.thread_token,
                    "sender_name": r.sender_name,
                    "sender_role": r.sender_role,
                    "department": "",
                    "avatar_url": "",
                    "messages": [],
                },
            )
            if r.sender_role != "master_admin":
                t["sender_name"] = r.sender_name
                t["sender_role"] = r.sender_role
                matched_user = _resolve_sender_user(r.thread_token, r.sender_name)
                if matched_user:
                    t["department"] = (getattr(matched_user, "department", "") or "").strip()
                    t["avatar_url"] = _extract_user_avatar(matched_user)

            is_admin_msg = r.sender_role == "master_admin"
            t["messages"].append(
                {
                    "id": r.id,
                    "sender_name": r.sender_name,
                    "sender_role": r.sender_role,
                    "department": "" if is_admin_msg else t["department"],
                    "avatar_url": admin_avatar_url if is_admin_msg else t["avatar_url"],
                    "message": r.message,
                    "created_at": _format_support_ts(r.created_at),
                }
            )
        return JSONResponse(
            content={
                "is_admin": True,
                "admin_avatar_url": admin_avatar_url,
                "threads": list(threads.values()),
            }
        )

    user_avatar_url = _extract_user_avatar(current_user)
    effective_token = f"user_{current_user.id}" if current_user else thread_token.strip()
    if not effective_token:
        return JSONResponse(
            content={
                "is_admin": False,
                "admin_avatar_url": admin_avatar_url,
                "user_avatar_url": user_avatar_url,
                "messages": [],
            }
        )

    rows = (
        db.query(SupportMessage)
        .filter(SupportMessage.thread_token == effective_token)
        .order_by(SupportMessage.id.asc())
        .all()
    )
    return JSONResponse(
        content={
            "is_admin": False,
            "thread_token": effective_token,
            "admin_avatar_url": admin_avatar_url,
            "user_avatar_url": user_avatar_url,
            "messages": [
                {
                    "id": r.id,
                    "sender_name": r.sender_name,
                    "sender_role": r.sender_role,
                    "avatar_url": admin_avatar_url if r.sender_role == "master_admin" else user_avatar_url,
                    "message": r.message,
                    "created_at": _format_support_ts(r.created_at),
                }
                for r in rows
            ],
        }
    )


@router.post("/api/help/admin-chat")
def api_post_admin_chat(
    payload: dict = Body(default={}),
    current_user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
):
    text = (payload.get("message") or "").strip()
    if not text:
        return JSONResponse(status_code=400, content={"detail": "Message cannot be empty."})

    if current_user and current_user.role == UserRole.MASTER_ADMIN:
        target_thread = (payload.get("thread_token") or "").strip()
        if not target_thread:
            return JSONResponse(status_code=400, content={"detail": "Select a conversation thread first."})
        msg = SupportMessage(
            thread_token=target_thread,
            sender_name=current_user.full_name or "Master Admin",
            sender_role="master_admin",
            user_id=current_user.id,
            message=text,
        )
    elif current_user:
        msg = SupportMessage(
            thread_token=f"user_{current_user.id}",
            sender_name=current_user.full_name or "Professor",
            sender_role="instructor",
            user_id=current_user.id,
            message=text,
        )
    else:
        raw_token = (payload.get("thread_token") or "").strip()
        token = raw_token if raw_token.startswith("guest_") else f"guest_{uuid.uuid4().hex[:12]}"
        guest_name = (payload.get("guest_name") or "").strip() or "Guest"

        if raw_token.startswith("guest_"):
            db.query(SupportMessage).filter(
                SupportMessage.thread_token == token,
                SupportMessage.sender_role == "guest",
            ).update({"sender_name": guest_name}, synchronize_session=False)

        msg = SupportMessage(
            thread_token=token,
            sender_name=guest_name,
            sender_role="guest",
            user_id=None,
            message=text,
        )

    db.add(msg)
    db.commit()
    db.refresh(msg)
    return JSONResponse(content={"ok": True, "thread_token": msg.thread_token})

@router.get("/api/help/unread-status")
def api_help_unread_status(
    current_user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
):
    """Returns latest incoming chat message ID and count for Messenger-style notification badges."""
    if not current_user:
        return JSONResponse(content={"latest_id": 0, "incoming_count": 0})

    if current_user.role == UserRole.MASTER_ADMIN:
        incoming_rows = (
            db.query(SupportMessage.id)
            .filter(SupportMessage.sender_role != "master_admin")
            .order_by(SupportMessage.id.desc())
            .all()
        )
    else:
        token = f"user_{current_user.id}"
        incoming_rows = (
            db.query(SupportMessage.id)
            .filter(
                SupportMessage.thread_token == token,
                SupportMessage.sender_role == "master_admin",
            )
            .order_by(SupportMessage.id.desc())
            .all()
        )

    latest_id = incoming_rows[0][0] if incoming_rows else 0
    return JSONResponse(
        content={
            "latest_id": latest_id,
            "incoming_count": len(incoming_rows),
        }
    )

@router.get("/about", response_class=HTMLResponse)
def about_page(request: Request, current_user: Optional[User] = Depends(get_current_user_optional)):
    return templates.TemplateResponse(
        request=request,
        name="public/about.html",
        context={"user": current_user},
    )


@router.get("/instructor/schedules", response_class=HTMLResponse)
def instructor_schedule_manager(
    request: Request,
    current_user: User = Depends(require_instructor),
    db: Session = Depends(get_db),
):
    today = service.get_manila_now().date()
    booked_dates = service.get_booked_dates_for_month(db, today.year, today.month)

    return templates.TemplateResponse(
        request=request,
        name="schedules/instructor_manager.html",
        context={
            "user": current_user,
            "initial_year": today.year,
            "initial_month": today.month,
            "booked_dates_json": json.dumps(booked_dates),
            "server_now_json": json.dumps(_server_time_payload()),
            "my_requests": [],
            "error": None,
            "success": None,
        },
    )


@router.get("/instructor/requests", response_class=HTMLResponse)
def instructor_requests_page(
    request: Request,
    pend_page: int = Query(1, ge=1),
    app_page: int = Query(1, ge=1),
    rej_page: int = Query(1, ge=1),
    current_user: User = Depends(require_instructor),
    db: Session = Depends(get_db),
):
    service.ensure_schedule_columns(db)
    pending_all = (
        db.query(Reservation)
        .filter(
            Reservation.instructor_id == current_user.id,
            Reservation.status == RequestStatus.PENDING,
        )
        .order_by(Reservation.created_at.asc(), Reservation.id.asc())
        .all()
    )
    approved_all = (
        db.query(Reservation)
        .filter(
            Reservation.instructor_id == current_user.id,
            Reservation.status == RequestStatus.APPROVED,
            Reservation.is_evsu_official == False,  # noqa: E712
        )
        .order_by(Reservation.decided_at.desc(), Reservation.created_at.desc(), Reservation.id.desc())
        .all()
    )
    rejected_all = (
        db.query(Reservation)
        .filter(
            Reservation.instructor_id == current_user.id,
            Reservation.status == RequestStatus.REJECTED,
        )
        .order_by(Reservation.decided_at.desc(), Reservation.created_at.desc(), Reservation.id.desc())
        .all()
    )

    pend_pager = _paginate_list(pending_all, pend_page, per_page=6)
    app_pager = _paginate_list(approved_all, app_page, per_page=4)
    rej_pager = _paginate_list(rejected_all, rej_page, per_page=4)

    return templates.TemplateResponse(
        request=request,
        name="schedules/instructor_requests.html",
        context={
            "user": current_user,
            "pending": pend_pager["items"],
            "approved": app_pager["items"],
            "rejected": rej_pager["items"],
            "pend_total": len(pending_all),
            "app_total": len(approved_all),
            "rej_total": len(rejected_all),
            "pend_pager": pend_pager,
            "app_pager": app_pager,
            "rej_pager": rej_pager,
        },
    )


@router.post("/instructor/requests/{reservation_id}/cancel")
def instructor_cancel_request(
    reservation_id: int,
    current_user: User = Depends(require_instructor),
    db: Session = Depends(get_db),
):
    service.cancel_reservation_request(db, reservation_id, current_user.id)
    return RedirectResponse(url="/instructor/requests", status_code=303)


@router.post("/instructor/reserve", response_class=HTMLResponse)
def submit_reservation(
    request: Request,
    classroom_id: int = Form(...),
    reservation_date: str = Form(...),
    start_time: str = Form(...),
    end_time: str = Form(...),
    subject_code: str = Form(...),
    purpose: str = Form(...),
    current_user: User = Depends(require_instructor),
    db: Session = Depends(get_db),
):
    error_msg = None
    success_msg = None

    if not current_user.is_active:
        error_msg = "Your reservation request permission has been disabled by the Master Administrator."
    else:
        try:
            parsed_date = date.fromisoformat(reservation_date)
            parsed_start = datetime.strptime(start_time, "%H:%M").time()
            parsed_end = datetime.strptime(end_time, "%H:%M").time()

            if parsed_start.hour < 7 or parsed_end.hour > 21 or (parsed_end.hour == 21 and parsed_end.minute > 0):
                raise ValueError("Reservations must be scheduled between 7:00 AM and 9:00 PM.")

            payload = ReservationCreateSchema(
                classroom_id=classroom_id,
                reservation_date=parsed_date,
                start_time=parsed_start,
                end_time=parsed_end,
                subject_code=subject_code,
                purpose=purpose,
            )
            ok, msg = service.create_reservation_request(db, current_user.id, payload)
            if ok:
                success_msg = msg
            else:
                error_msg = msg
        except (ValueError, ValidationError) as exc:
            error_msg = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)

    today = service.get_manila_now().date()
    booked_dates = service.get_booked_dates_for_month(db, today.year, today.month)

    return templates.TemplateResponse(
        request=request,
        name="schedules/instructor_manager.html",
        context={
            "user": current_user,
            "initial_year": today.year,
            "initial_month": today.month,
            "booked_dates_json": json.dumps(booked_dates),
            "server_now_json": json.dumps(_server_time_payload()),
            "my_requests": [],
            "error": error_msg,
            "success": success_msg,
        },
    )


@router.get("/admin/schedules")
def admin_schedules_redirect():
    return RedirectResponse(url="/admin/requests", status_code=302)


@router.get("/admin/requests", response_class=HTMLResponse)
def admin_requests_page(
    request: Request,
    pend_page: int = Query(1, ge=1),
    app_page: int = Query(1, ge=1),
    rej_page: int = Query(1, ge=1),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    service.ensure_schedule_columns(db)
    pending_all = (
        db.query(Reservation)
        .filter(Reservation.status == RequestStatus.PENDING)
        .order_by(Reservation.created_at.asc(), Reservation.id.asc())
        .all()
    )
    approved_all = (
        db.query(Reservation)
        .filter(
            Reservation.status == RequestStatus.APPROVED,
            Reservation.is_evsu_official == False,  # noqa: E712
        )
        .order_by(
            Reservation.decided_at.desc(),
            Reservation.created_at.desc(),
            Reservation.id.desc(),
        )
        .all()
    )
    rejected_all = (
        db.query(Reservation)
        .filter(Reservation.status == RequestStatus.REJECTED)
        .order_by(
            Reservation.decided_at.desc(),
            Reservation.created_at.desc(),
            Reservation.id.desc(),
        )
        .all()
    )

    pend_pager = _paginate_list(pending_all, pend_page, per_page=6)
    app_pager = _paginate_list(approved_all, app_page, per_page=4)
    rej_pager = _paginate_list(rejected_all, rej_page, per_page=4)

    return templates.TemplateResponse(
        request=request,
        name="schedules/admin_requests.html",
        context={
            "user": current_user,
            "pending": pend_pager["items"],
            "approved": app_pager["items"],
            "rejected": rej_pager["items"],
            "pend_total": len(pending_all),
            "app_total": len(approved_all),
            "rej_total": len(rejected_all),
            "pend_pager": pend_pager,
            "app_pager": app_pager,
            "rej_pager": rej_pager,
        },
    )


def _get_evsu_semester_batches(db: Session) -> list[dict]:
    service.ensure_schedule_columns(db)
    rows = (
        db.query(
            Reservation.semester_label,
            func.min(Reservation.reservation_date).label("start_date"),
            func.max(Reservation.reservation_date).label("end_date"),
            func.count(Reservation.id).label("session_count"),
        )
        .filter(Reservation.is_evsu_official == True)  # noqa: E712
        .group_by(Reservation.semester_label)
        .order_by(func.min(Reservation.reservation_date).desc())
        .all()
    )
    return [
        {
            "semester_label": r.semester_label or "EVSU Official Schedule",
            "start_date": r.start_date.isoformat() if r.start_date else "—",
            "end_date": r.end_date.isoformat() if r.end_date else "—",
            "session_count": r.session_count,
        }
        for r in rows
    ]


@router.get("/admin/import-evsu", response_class=HTMLResponse)
def admin_import_evsu_page(
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    today = service.get_manila_now().date()
    default_sy = f"{today.year}-{today.year + 1}"
    return templates.TemplateResponse(
        request=request,
        name="schedules/admin_import_evsu.html",
        context={
            "user": current_user,
            "default_sy": default_sy,
            "default_start_date": today.isoformat(),
            "batches": _get_evsu_semester_batches(db),
            "import_summary": None,
            "error": None,
            "success": None,
        },
    )


@router.post("/admin/import-evsu", response_class=HTMLResponse)
async def admin_import_evsu_submit(
    request: Request,
    schedule_file: UploadFile = File(...),
    semester: str = Form(...),
    school_year: str = Form(...),
    start_date: str = Form(...),
    end_date: str = Form(default=""),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    service.ensure_schedule_columns(db)
    today = service.get_manila_now().date()
    default_sy = f"{today.year}-{today.year + 1}"

    try:
        if not schedule_file or not schedule_file.filename:
            raise ValueError("Please select an EVSU schedule Excel or softcopy file first.")

        parsed_start = date.fromisoformat(start_date.strip())
        parsed_end = date.fromisoformat(end_date.strip()) if end_date.strip() else None

        raw_bytes = await schedule_file.read()
        if not raw_bytes:
            raise ValueError("The uploaded schedule file is empty.")

        summary = evsu_importer.import_evsu_semester_schedules(
            db=db,
            filename=schedule_file.filename,
            raw_bytes=raw_bytes,
            semester=semester,
            school_year=school_year,
            start_date=parsed_start,
            end_date=parsed_end,
        )
        return templates.TemplateResponse(
            request=request,
            name="schedules/admin_import_evsu.html",
            context={
                "user": current_user,
                "default_sy": school_year.strip() or default_sy,
                "default_start_date": parsed_start.isoformat(),
                "batches": _get_evsu_semester_batches(db),
                "import_summary": summary,
                "error": None,
                "success": f"Successfully imported {summary['inserted_sessions']} non-voidable EVSU class sessions for {summary['semester_label']}.",
            },
        )
    except ValueError as exc:
        return templates.TemplateResponse(
            request=request,
            name="schedules/admin_import_evsu.html",
            context={
                "user": current_user,
                "default_sy": school_year.strip() or default_sy,
                "default_start_date": start_date.strip() or today.isoformat(),
                "batches": _get_evsu_semester_batches(db),
                "import_summary": None,
                "error": str(exc),
                "success": None,
            },
            status_code=400,
        )


@router.post("/admin/import-evsu/delete-batch", response_class=HTMLResponse)
def admin_delete_evsu_batch(
    request: Request,
    semester_label: str = Form(...),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    service.ensure_schedule_columns(db)
    deleted = (
        db.query(Reservation)
        .filter(
            Reservation.is_evsu_official == True,  # noqa: E712
            Reservation.semester_label == semester_label,
        )
        .delete(synchronize_session=False)
    )
    db.commit()

    today = service.get_manila_now().date()
    return templates.TemplateResponse(
        request=request,
        name="schedules/admin_import_evsu.html",
        context={
            "user": current_user,
            "default_sy": f"{today.year}-{today.year + 1}",
            "default_start_date": today.isoformat(),
            "batches": _get_evsu_semester_batches(db),
            "import_summary": None,
            "error": None,
            "success": f"Removed {deleted} EVSU semester schedule records for '{semester_label}'.",
        },
    )


@router.post("/api/admin/reservations/{reservation_id}/void")
def api_admin_void_reservation(
    reservation_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    ok, msg = service.void_approved_reservation(db, reservation_id)
    status_code = 200 if ok else 400
    return JSONResponse(status_code=status_code, content={"ok": ok, "detail": msg})


@router.post("/admin/requests/{reservation_id}/void")
@router.post("/admin/schedules/{reservation_id}/void")
def admin_void_reservation(
    reservation_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    service.void_approved_reservation(db, reservation_id)
    return RedirectResponse(url="/admin/requests", status_code=303)


@router.post("/admin/requests/{reservation_id}/{decision}")
@router.post("/admin/schedules/{reservation_id}/{decision}")
def admin_decide_reservation(
    reservation_id: int,
    decision: str,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    service.decide_reservation(db, reservation_id, approve=(decision == "approve"))
    return RedirectResponse(url="/admin/requests", status_code=303)


def _paginate_list(items: list, page: int, per_page: int = 6) -> dict:
    total_items = len(items)
    total_pages = max(1, math.ceil(total_items / per_page))
    safe_page = max(1, min(page, total_pages))
    start_idx = (safe_page - 1) * per_page
    end_idx = start_idx + per_page
    return {
        "items": items[start_idx:end_idx],
        "page": safe_page,
        "total_pages": total_pages,
        "total_items": total_items,
        "per_page": per_page,
    }