from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from sqlalchemy import and_, inspect, text
from sqlalchemy.orm import Session

from app.features.schedules.models import Reservation
from app.features.schedules.schemas import ReservationCreateSchema, normalize_subject_code
from app.features.users.models import RequestStatus


def get_manila_now() -> datetime:
    """Returns current naive datetime in Asia/Manila (UTC+8)."""
    try:
        return datetime.now(ZoneInfo("Asia/Manila")).replace(tzinfo=None)
    except ZoneInfoNotFoundError:
        return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def format_manila_dt_12h(dt_val: datetime | None) -> str:
    """Formats a stored timestamp into Asia/Manila 12-hour date & time (e.g., Dec 01, 2026 · 09:05 PM)."""
    if not dt_val:
        return "—"
    try:
        manila_dt = dt_val.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Asia/Manila")).replace(tzinfo=None)
    except ZoneInfoNotFoundError:
        manila_dt = dt_val + timedelta(hours=8)
    date_part = manila_dt.strftime("%b %d, %Y")
    time_part = manila_dt.strftime("%I:%M %p").lstrip("0")
    return f"{date_part} · {time_part}"


def format_manila_time_12h(dt_val: datetime | None) -> str:
    """Formats a stored timestamp into Asia/Manila 12-hour time only (e.g., 09:05 PM)."""
    if not dt_val:
        return "—"
    try:
        manila_dt = dt_val.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Asia/Manila")).replace(tzinfo=None)
    except ZoneInfoNotFoundError:
        manila_dt = dt_val + timedelta(hours=8)
    return manila_dt.strftime("%I:%M %p").lstrip("0")


def format_slot_range_12h(start_t: time, end_t: time) -> str:
    """Formats a start/end time range into 12-hour format (e.g., 1:00 PM – 2:00 PM)."""
    s_str = datetime.combine(date.today(), start_t).strftime("%I:%M %p").lstrip("0")
    e_str = datetime.combine(date.today(), end_t).strftime("%I:%M %p").lstrip("0")
    return f"{s_str} – {e_str}"


def is_slot_in_past(target_date: date, slot_start: time, now_manila: datetime | None = None) -> bool:
    """Returns True if the date or hourly start time has already passed."""
    now = now_manila or get_manila_now()
    slot_start_dt = datetime.combine(target_date, slot_start)
    return slot_start_dt <= now


def ensure_schedule_columns(db: Session) -> None:
    """Safely adds newer columns to existing SQLite tables if not yet present."""
    try:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())

        if "classrooms" in tables:
            room_cols = {col["name"] for col in inspector.get_columns("classrooms")}
            if "room_name" not in room_cols:
                db.execute(text("ALTER TABLE classrooms ADD COLUMN room_name VARCHAR(50)"))
                db.commit()
                if "room_code" in room_cols:
                    db.execute(text("UPDATE classrooms SET room_name = room_code WHERE room_name IS NULL"))
                    db.commit()
                db.execute(text("UPDATE classrooms SET room_name = 'Room ' || id WHERE room_name IS NULL OR room_name = ''"))
                db.commit()

            if "location" not in room_cols:
                db.execute(text("ALTER TABLE classrooms ADD COLUMN location VARCHAR(150) DEFAULT ''"))
                db.commit()
                if "building" in room_cols:
                    db.execute(text("UPDATE classrooms SET location = building WHERE location IS NULL OR location = ''"))
                    db.commit()

        if "reservations" in tables:
            res_cols = {col["name"] for col in inspector.get_columns("reservations")}
            if "rejection_reason" not in res_cols:
                db.execute(text("ALTER TABLE reservations ADD COLUMN rejection_reason VARCHAR(255)"))
                db.commit()
            if "decided_at" not in res_cols:
                db.execute(text("ALTER TABLE reservations ADD COLUMN decided_at DATETIME"))
                db.commit()
            if "is_evsu_official" not in res_cols:
                db.execute(text("ALTER TABLE reservations ADD COLUMN is_evsu_official BOOLEAN DEFAULT 0 NOT NULL"))
                db.commit()
            if "semester_label" not in res_cols:
                db.execute(text("ALTER TABLE reservations ADD COLUMN semester_label VARCHAR(64)"))
                db.commit()
    except Exception:
        db.rollback()


def _get_classroom_table_cols(db: Session) -> set[str]:
    """Returns existing column names on the classrooms table."""
    try:
        inspector = inspect(db.bind)
        if "classrooms" in set(inspector.get_table_names()):
            return {col["name"] for col in inspector.get_columns("classrooms")}
    except Exception:
        pass
    return {"id", "room_name", "capacity", "location"}


def _pick_column(cols: set[str], candidates: list[str]) -> str | None:
    for col in candidates:
        if col in cols:
            return col
    return None


def _fetch_all_classrooms_raw(db: Session) -> list[dict]:
    """Reads classrooms using whichever column names exist in SQLite."""
    cols = _get_classroom_table_cols(db)
    name_expr = _pick_column(cols, ["room_name", "room_code", "name"])
    loc_expr = _pick_column(cols, ["location", "building"])
    cap_expr = _pick_column(cols, ["capacity"])

    select_parts = ["id"]
    select_parts.append(f"{name_expr} AS room_label" if name_expr else "NULL AS room_label")
    select_parts.append(f"{cap_expr} AS capacity" if cap_expr else "40 AS capacity")
    select_parts.append(f"{loc_expr} AS loc_label" if loc_expr else "'' AS loc_label")

    rows = db.execute(text(f"SELECT {', '.join(select_parts)} FROM classrooms ORDER BY id ASC")).fetchall()
    return [
        {
            "id": r.id,
            "room_name": r.room_label or f"Room {r.id}",
            "capacity": r.capacity if r.capacity is not None else 40,
            "location": r.loc_label or "",
        }
        for r in rows
    ]


def seed_classrooms(db: Session) -> None:
    """Seeds default classrooms if they do not exist yet."""
    ensure_schedule_columns(db)
    cols = _get_classroom_table_cols(db)
    name_col = _pick_column(cols, ["room_name", "room_code", "name"])
    loc_col = _pick_column(cols, ["location", "building"])

    if not name_col:
        return

    default_rooms = [
        ("Room 1", 40, "Main Academic Building - 1st Floor"),
        ("Room 2", 40, "Main Academic Building - 1st Floor"),
        ("Room 3", 45, "Main Academic Building - 2nd Floor"),
        ("Room 4", 45, "Main Academic Building - 2nd Floor"),
        ("Room 5", 35, "IT & Engineering Wing - Lab 1"),
        ("Room 6", 35, "IT & Engineering Wing - Lab 2"),
    ]

    for label, capacity, location in default_rooms:
        existing = db.execute(
            text(f"SELECT id FROM classrooms WHERE {name_col} = :val LIMIT 1"),
            {"val": label},
        ).fetchone()
        if not existing:
            insert_cols = [name_col]
            params: dict[str, object] = {"name_val": label}
            placeholders = [":name_val"]

            if "capacity" in cols:
                insert_cols.append("capacity")
                placeholders.append(":cap_val")
                params["cap_val"] = capacity

            if loc_col:
                insert_cols.append(loc_col)
                placeholders.append(":loc_val")
                params["loc_val"] = location

            db.execute(
                text(f"INSERT INTO classrooms ({', '.join(insert_cols)}) VALUES ({', '.join(placeholders)})"),
                params,
            )
    db.commit()


seed_initial_classrooms_and_schedules = seed_classrooms


def get_booked_dates_for_month(db: Session, year: int, month: int) -> list[str]:
    """Returns ISO date strings in a month that have at least one approved reservation."""
    ensure_schedule_columns(db)
    last_day = monthrange(year, month)[1]
    start_dt = date(year, month, 1)
    end_dt = date(year, month, last_day)

    rows = (
        db.query(Reservation.reservation_date)
        .filter(
            Reservation.status == RequestStatus.APPROVED,
            Reservation.reservation_date >= start_dt,
            Reservation.reservation_date <= end_dt,
        )
        .distinct()
        .all()
    )
    return sorted([r[0].isoformat() for r in rows])


def get_all_rooms_daily_schedule(db: Session, target_date: date) -> list[dict]:
    """Returns all rooms' approved schedules (both EVSU official and instructor-booked) for a given date."""
    ensure_schedule_columns(db)
    rooms = _fetch_all_classrooms_raw(db)
    approved = (
        db.query(Reservation)
        .filter(
            Reservation.reservation_date == target_date,
            Reservation.status == RequestStatus.APPROVED,
        )
        .order_by(Reservation.start_time.asc())
        .all()
    )

    by_room: dict[int, list[Reservation]] = {}
    for item in approved:
        by_room.setdefault(item.classroom_id, []).append(item)

    result = []
    for room in rooms:
        room_items = by_room.get(room["id"], [])
        result.append(
            {
                "id": room["id"],
                "room_name": room["room_name"],
                "capacity": room["capacity"],
                "location": room["location"],
                "schedules": [
                    {
                        "id": r.id,
                        "start_time": r.start_time.strftime("%H:%M"),
                        "end_time": r.end_time.strftime("%H:%M"),
                        "time_label": format_slot_range_12h(r.start_time, r.end_time),
                        "subject_code": normalize_subject_code(r.subject_code),
                        "purpose": r.purpose,
                        "instructor_name": r.instructor.full_name if r.instructor else "Instructor",
                        "is_evsu_official": bool(getattr(r, "is_evsu_official", False)),
                        "semester_label": getattr(r, "semester_label", None) or "",
                    }
                    for r in room_items
                ],
            }
        )
    return result


def get_all_rooms_hourly_availability(
    db: Session,
    target_date: date,
    current_user_id: int | None = None,
) -> list[dict]:
    """
    Returns hourly slots (7:00 AM - 9:00 PM) for every room:
    - Official EVSU semester schedules and approved bookings lock the slot for everyone.
    - Current instructor's own pending request locks the slot for that instructor only.
    - Other instructors' pending requests leave the slot open for competing requests.
    """
    ensure_schedule_columns(db)
    now_manila = get_manila_now()
    rooms = _fetch_all_classrooms_raw(db)
    active_reservations = (
        db.query(Reservation)
        .filter(
            Reservation.reservation_date == target_date,
            Reservation.status.in_([RequestStatus.APPROVED, RequestStatus.PENDING]),
        )
        .order_by(Reservation.start_time.asc())
        .all()
    )

    by_room: dict[int, list[Reservation]] = {}
    for item in active_reservations:
        by_room.setdefault(item.classroom_id, []).append(item)

    result = []
    for room in rooms:
        room_bookings = by_room.get(room["id"], [])
        slots = []
        open_count = 0

        for hour in range(7, 21):
            s_time = time(hour, 0)
            e_time = time(hour + 1, 0)

            approved_match = None
            own_pending_match = None
            other_pending_count = 0

            for b in room_bookings:
                if b.start_time < e_time and b.end_time > s_time:
                    if b.status == RequestStatus.APPROVED:
                        approved_match = b
                    elif b.status == RequestStatus.PENDING:
                        if current_user_id is not None and b.instructor_id == current_user_id:
                            own_pending_match = b
                        else:
                            other_pending_count += 1

            passed = is_slot_in_past(target_date, s_time, now_manila)
            locked_booking = approved_match or own_pending_match
            is_avail = locked_booking is None

            if is_avail and not passed:
                open_count += 1

            booking_status = None
            if approved_match:
                booking_status = "evsu_official" if getattr(approved_match, "is_evsu_official", False) else "approved"
            elif own_pending_match:
                booking_status = "own_pending"

            label = format_slot_range_12h(s_time, e_time)
            slots.append(
                {
                    "start_time": s_time.strftime("%H:%M"),
                    "end_time": e_time.strftime("%H:%M"),
                    "label": label,
                    "is_available": is_avail,
                    "is_passed": passed,
                    "is_evsu_official": bool(getattr(approved_match, "is_evsu_official", False)) if approved_match else False,
                    "booking_status": booking_status,
                    "pending_count": other_pending_count,
                    "subject_code": normalize_subject_code(locked_booking.subject_code) if locked_booking else None,
                    "purpose": locked_booking.purpose if locked_booking else None,
                    "instructor_name": (
                        locked_booking.instructor.full_name
                        if (locked_booking and locked_booking.instructor)
                        else None
                    ),
                }
            )

        result.append(
            {
                "id": room["id"],
                "room_name": room["room_name"],
                "capacity": room["capacity"],
                "open_hours_count": open_count,
                "slots": slots,
            }
        )
    return result


def has_schedule_conflict(
    db: Session,
    classroom_id: int,
    reservation_date: date,
    start_time: time,
    end_time: time,
    exclude_id: int | None = None,
) -> bool:
    query = db.query(Reservation).filter(
        Reservation.classroom_id == classroom_id,
        Reservation.reservation_date == reservation_date,
        Reservation.status == RequestStatus.APPROVED,
        and_(Reservation.start_time < end_time, Reservation.end_time > start_time),
    )
    if exclude_id is not None:
        query = query.filter(Reservation.id != exclude_id)
    return query.first() is not None


def has_instructor_pending_conflict(
    db: Session,
    instructor_id: int,
    classroom_id: int,
    reservation_date: date,
    start_time: time,
    end_time: time,
) -> bool:
    """Checks if the same instructor already has a pending request for this overlapping room and time."""
    return (
        db.query(Reservation)
        .filter(
            Reservation.instructor_id == instructor_id,
            Reservation.classroom_id == classroom_id,
            Reservation.reservation_date == reservation_date,
            Reservation.status == RequestStatus.PENDING,
            and_(Reservation.start_time < end_time, Reservation.end_time > start_time),
        )
        .first()
        is not None
    )


def create_reservation_request(
    db: Session,
    instructor_id: int,
    payload: ReservationCreateSchema,
) -> tuple[bool, str]:
    ensure_schedule_columns(db)
    now_manila = get_manila_now()
    if is_slot_in_past(payload.reservation_date, payload.start_time, now_manila):
        return False, "Cannot request a schedule for a date or time that has already passed."

    if has_schedule_conflict(
        db,
        payload.classroom_id,
        payload.reservation_date,
        payload.start_time,
        payload.end_time,
    ):
        return False, "Selected time slot conflicts with an official EVSU class or approved reservation."

    if has_instructor_pending_conflict(
        db,
        instructor_id,
        payload.classroom_id,
        payload.reservation_date,
        payload.start_time,
        payload.end_time,
    ):
        return False, "You already have a pending reservation request for this room and time slot."

    new_res = Reservation(
        classroom_id=payload.classroom_id,
        instructor_id=instructor_id,
        reservation_date=payload.reservation_date,
        start_time=payload.start_time,
        end_time=payload.end_time,
        subject_code=normalize_subject_code(payload.subject_code),
        purpose=payload.purpose,
        status=RequestStatus.PENDING,
        is_evsu_official=False,
    )
    db.add(new_res)
    db.commit()
    return True, f"Reservation request for {new_res.subject_code} submitted and awaiting Master Admin approval."


def cancel_reservation_request(db: Session, reservation_id: int, instructor_id: int) -> tuple[bool, str]:
    """
    Allows an instructor to cancel a PENDING request or forfeit an APPROVED request.
    Official EVSU semester schedules cannot be canceled or forfeited.
    """
    ensure_schedule_columns(db)
    res = (
        db.query(Reservation)
        .filter(
            Reservation.id == reservation_id,
            Reservation.instructor_id == instructor_id,
        )
        .first()
    )
    if not res:
        return False, "Reservation request not found."

    if getattr(res, "is_evsu_official", False):
        return False, "Official EVSU semester schedules cannot be canceled or forfeited."

    if res.status == RequestStatus.PENDING:
        db.delete(res)
        db.commit()
        return True, "Your pending reservation request has been canceled."

    if res.status == RequestStatus.APPROVED:
        res.status = RequestStatus.REJECTED
        res.rejection_reason = "Forfeited by Instructor"
        res.decided_at = datetime.utcnow()
        db.commit()
        return True, "Approved reservation has been forfeited and the room is now open."

    return False, "This reservation request can no longer be canceled."


def void_approved_reservation(db: Session, reservation_id: int) -> tuple[bool, str]:
    """Allows Master Admin to void an instructor reservation, while protecting EVSU official schedules."""
    ensure_schedule_columns(db)
    res = db.query(Reservation).filter(Reservation.id == reservation_id).first()
    if not res:
        return False, "Reservation not found."
    if getattr(res, "is_evsu_official", False):
        return False, "Official EVSU system-generated semester schedules cannot be voided."
    if res.status != RequestStatus.APPROVED:
        return False, "Only approved reservations can be voided."

    res.status = RequestStatus.REJECTED
    res.rejection_reason = "Voided by Master Admin"
    res.decided_at = datetime.utcnow()
    db.commit()
    return True, "Approved reservation has been voided by Master Admin and the room is now open."


def decide_reservation(db: Session, reservation_id: int, approve: bool) -> tuple[bool, str]:
    ensure_schedule_columns(db)
    res = db.query(Reservation).filter(Reservation.id == reservation_id).first()
    if not res or res.status != RequestStatus.PENDING:
        return False, "Reservation request not found or already processed."

    now_utc = datetime.utcnow()

    if not approve:
        res.status = RequestStatus.REJECTED
        res.rejection_reason = "Rejected by Master Administrator"
        res.decided_at = now_utc
        db.commit()
        return True, "Reservation request rejected."

    if has_schedule_conflict(
        db,
        res.classroom_id,
        res.reservation_date,
        res.start_time,
        res.end_time,
        exclude_id=res.id,
    ):
        return False, "Cannot approve: Room is already occupied by an official EVSU schedule or approved booking."

    res.status = RequestStatus.APPROVED
    res.rejection_reason = None
    res.decided_at = now_utc

    competing_requests = (
        db.query(Reservation)
        .filter(
            Reservation.id != res.id,
            Reservation.classroom_id == res.classroom_id,
            Reservation.reservation_date == res.reservation_date,
            Reservation.status == RequestStatus.PENDING,
            and_(Reservation.start_time < res.end_time, Reservation.end_time > res.start_time),
        )
        .all()
    )
    for other in competing_requests:
        other.status = RequestStatus.REJECTED
        other.rejection_reason = "Room taken"
        other.decided_at = now_utc

    db.commit()
    return True, "Reservation request approved."