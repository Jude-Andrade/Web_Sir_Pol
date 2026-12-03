from datetime import datetime
from sqlalchemy import func, inspect, or_, text
from sqlalchemy.orm import Session
from app.core.security import hash_password, verify_password
from app.features.users.models import (
    AccountRegistrationRequest,
    ProfileChangeRequest,
    RequestStatus,
    User,
    UserRole,
)
from app.features.users.schemas import (
    AccountRequestSchema,
    EVSU_INSTRUCTOR_EMAIL_RE,
    ProfileChangeSchema,
)


def _user_password_attr() -> str:
    if hasattr(User, "password_hash"):
        return "password_hash"
    if hasattr(User, "hashed_password"):
        return "hashed_password"
    return "password_hash"


def _get_user_password_hash(user: User) -> str:
    return getattr(user, _user_password_attr(), "") or ""


def _set_user_password_hash(user: User, pw_hash: str) -> None:
    setattr(user, _user_password_attr(), pw_hash)


def ensure_schema_columns(db: Session) -> None:
    try:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())

        if "users" in tables:
            user_cols = {col["name"] for col in inspector.get_columns("users")}
            if "avatar_url" not in user_cols:
                db.execute(text("ALTER TABLE users ADD COLUMN avatar_url VARCHAR(255)"))
                db.commit()
            if "department" not in user_cols:
                db.execute(text("ALTER TABLE users ADD COLUMN department VARCHAR(120) DEFAULT ''"))
                db.commit()
            if "employee_id" not in user_cols:
                db.execute(text("ALTER TABLE users ADD COLUMN employee_id VARCHAR(64)"))
                db.commit()
            if "status" not in user_cols:
                db.execute(text("ALTER TABLE users ADD COLUMN status VARCHAR(32) DEFAULT 'APPROVED'"))
                db.commit()
            if "is_active" not in user_cols:
                db.execute(text("ALTER TABLE users ADD COLUMN is_active BOOLEAN DEFAULT 1 NOT NULL"))
                db.commit()

        if "account_registration_requests" in tables:
            reg_cols = {col["name"] for col in inspector.get_columns("account_registration_requests")}
            if "submitted_at" in reg_cols:
                now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S.%f")
                db.execute(
                    text("UPDATE account_registration_requests SET submitted_at = :now_val WHERE submitted_at IS NULL"),
                    {"now_val": now_str},
                )
                db.commit()
    except Exception:
        db.rollback()


def seed_initial_accounts(db: Session) -> None:
    ensure_schema_columns(db)
    pw_attr = _user_password_attr()

    admin_email = "admin@evsu.edu.ph"
    admin = db.query(User).filter(User.email == admin_email).first()
    if not admin:
        admin_kwargs = {
            "full_name": "IT Department Head (Master Admin)",
            "email": admin_email,
            pw_attr: hash_password("Admin@123"),
            "role": UserRole.MASTER_ADMIN,
            "is_active": True,
        }
        if hasattr(User, "employee_id"):
            admin_kwargs["employee_id"] = "ADMIN-001"
        if hasattr(User, "department"):
            admin_kwargs["department"] = "Information Departement"
        if hasattr(User, "status"):
            admin_kwargs["status"] = RequestStatus.APPROVED
        db.add(User(**admin_kwargs))

    instructor_email = "instructor@evsu.edu.ph"
    instructor = db.query(User).filter(User.email == instructor_email).first()
    if not instructor:
        inst_kwargs = {
            "full_name": "Prof. Juan Dela Cruz",
            "email": instructor_email,
            pw_attr: hash_password("Instructor@123"),
            "role": UserRole.INSTRUCTOR,
            "is_active": True,
        }
        if hasattr(User, "employee_id"):
            inst_kwargs["employee_id"] = "INST-001"
        if hasattr(User, "department"):
            inst_kwargs["department"] = "Technology Department"
        if hasattr(User, "status"):
            inst_kwargs["status"] = RequestStatus.APPROVED
        db.add(User(**inst_kwargs))

    db.commit()


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    clean_email = email.strip().lower()
    user = db.query(User).filter(User.email == clean_email).first()
    if not user:
        return None
    stored_hash = _get_user_password_hash(user)
    if not stored_hash or not verify_password(password, stored_hash):
        return None
    if hasattr(user, "status") and user.status == RequestStatus.REJECTED:
        return None
    return user


def can_request_reservations(user: User | None) -> bool:
    if not user:
        return False
    if user.role != UserRole.INSTRUCTOR:
        return False
    return bool(getattr(user, "is_active", True))


def search_instructor_accounts(db: Session, query: str | None = None) -> list[User]:
    ensure_schema_columns(db)
    q = db.query(User).filter(User.role == UserRole.INSTRUCTOR)
    cleaned = (query or "").strip()
    if cleaned:
        pattern = f"%{cleaned}%"
        q = q.filter(
            or_(
                User.full_name.ilike(pattern),
                User.employee_id.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    return q.order_by(User.full_name.asc(), User.id.asc()).all()


def set_instructor_reservation_access(
    db: Session, user_id: int, allow_reservations: bool
) -> tuple[bool, str]:
    ensure_schema_columns(db)
    target = db.query(User).filter(User.id == user_id, User.role == UserRole.INSTRUCTOR).first()
    if not target:
        return False, "Instructor account not found."
    target.is_active = allow_reservations
    db.commit()
    if allow_reservations:
        return True, f"Reservation access enabled for {target.full_name}."
    return True, f"Reservation requests disabled for {target.full_name}."


def delete_instructor_account(db: Session, user_id: int) -> tuple[bool, str]:
    ensure_schema_columns(db)
    target = db.query(User).filter(User.id == user_id, User.role == UserRole.INSTRUCTOR).first()
    if not target:
        return False, "Instructor account not found."
    db.query(ProfileChangeRequest).filter(ProfileChangeRequest.user_id == target.id).delete()
    db.delete(target)
    db.commit()
    return True, "Instructor account deleted."


def check_account_availability(
    db: Session, employee_id: str = "", email: str = ""
) -> dict[str, str]:
    ensure_schema_columns(db)
    clean_emp_id = (employee_id or "").strip()
    clean_email = (email or "").strip().lower()

    emp_status = "empty"
    emp_message = ""
    if clean_emp_id:
        existing_emp_user = (
            db.query(User)
            .filter(func.lower(User.employee_id) == clean_emp_id.lower())
            .first()
        )
        if existing_emp_user:
            emp_status = "taken"
            emp_message = f"Employee/Instructor ID '{clean_emp_id}' is already taken."
        else:
            pending_emp_req = (
                db.query(AccountRegistrationRequest)
                .filter(
                    func.lower(AccountRegistrationRequest.employee_id) == clean_emp_id.lower(),
                    AccountRegistrationRequest.status == RequestStatus.PENDING,
                )
                .first()
            )
            if pending_emp_req:
                emp_status = "pending"
                emp_message = (
                    f"An account request with Employee/Instructor ID '{clean_emp_id}' "
                    "is already pending Master Administrator approval."
                )
            else:
                emp_status = "available"
                emp_message = "Employee/Instructor ID is available."

    email_status = "empty"
    email_message = ""
    if clean_email:
        if not EVSU_INSTRUCTOR_EMAIL_RE.match(clean_email):
            email_status = "invalid"
            email_message = (
                "EVSU email must follow the firstname.lastname@evsu.edu.ph format "
                "(e.g., juan.delacruz@evsu.edu.ph)."
            )
        else:
            existing_email_user = (
                db.query(User)
                .filter(func.lower(User.email) == clean_email)
                .first()
            )
            if existing_email_user:
                email_status = "taken"
                email_message = f"EVSU email '{clean_email}' is already taken."
            else:
                pending_email_req = (
                    db.query(AccountRegistrationRequest)
                    .filter(
                        func.lower(AccountRegistrationRequest.email) == clean_email,
                        AccountRegistrationRequest.status == RequestStatus.PENDING,
                    )
                    .first()
                )
                if pending_email_req:
                    email_status = "pending"
                    email_message = (
                        f"An account request with EVSU email '{clean_email}' "
                        "is already pending Master Administrator approval."
                    )
                else:
                    email_status = "available"
                    email_message = "EVSU email is available."

    return {
        "employee_id_status": emp_status,
        "employee_id_message": emp_message,
        "email_status": email_status,
        "email_message": email_message,
    }


def create_account_request(db: Session, payload: AccountRequestSchema) -> tuple[bool, str]:
    ensure_schema_columns(db)
    clean_email = payload.email.strip().lower()
    clean_emp_id = payload.employee_id.strip()

    check = check_account_availability(db, employee_id=clean_emp_id, email=clean_email)
    notices: list[str] = []
    if check["employee_id_status"] in {"taken", "pending"}:
        notices.append(check["employee_id_message"])
    if check["email_status"] in {"invalid", "taken", "pending"}:
        notices.append(check["email_message"])

    if notices:
        return False, " ".join(notices)

    now_utc = datetime.utcnow()
    new_req = AccountRegistrationRequest(
        employee_id=clean_emp_id,
        full_name=payload.full_name.strip(),
        email=clean_email,
        department=payload.department.strip(),
        password_hash=hash_password(payload.password),
        status=RequestStatus.PENDING,
        created_at=now_utc,
        submitted_at=now_utc,
    )
    db.add(new_req)
    db.commit()
    return True, "Account request submitted and awaiting Master Administrator approval."


def submit_profile_change(db: Session, user: User, payload: ProfileChangeSchema) -> tuple[bool, str]:
    ensure_schema_columns(db)
    clean_email = payload.email.strip().lower()
    clean_name = payload.full_name.strip()
    clean_dept = (payload.department or "").strip()

    other_user = db.query(User).filter(func.lower(User.email) == clean_email, User.id != user.id).first()
    if other_user:
        return False, "Another user already uses that email address."

    if user.role == UserRole.MASTER_ADMIN:
        user.full_name = clean_name
        user.email = clean_email
        if hasattr(user, "department"):
            user.department = clean_dept
        db.commit()
        return True, "Profile details updated."

    pending_req = ProfileChangeRequest(
        user_id=user.id,
        new_full_name=clean_name,
        new_email=clean_email,
        new_department=clean_dept,
        status=RequestStatus.PENDING,
    )
    db.add(pending_req)
    db.commit()
    return True, "Profile change request submitted for Master Administrator approval."


def update_user_avatar(db: Session, user: User, avatar_url: str) -> tuple[bool, str]:
    ensure_schema_columns(db)
    user.avatar_url = avatar_url
    db.commit()
    return True, "Profile photo updated."


def remove_user_avatar(db: Session, user: User) -> tuple[bool, str]:
    ensure_schema_columns(db)
    user.avatar_url = None
    db.commit()
    return True, "Profile photo removed."


def change_user_password(db: Session, user: User, current_password: str, new_password: str) -> tuple[bool, str]:
    stored_hash = _get_user_password_hash(user)
    if not stored_hash or not verify_password(current_password, stored_hash):
        return False, "Current password is incorrect."
    _set_user_password_hash(user, hash_password(new_password))
    db.commit()
    return True, "Password updated successfully."


def decide_registration_request(db: Session, req_id: int, approve: bool) -> tuple[bool, str]:
    req = db.query(AccountRegistrationRequest).filter(AccountRegistrationRequest.id == req_id).first()
    if not req:
        return False, "Account request not found."
    if req.status == RequestStatus.APPROVED:
        return False, "Account request has already been approved."

    if not approve:
        if req.status == RequestStatus.REJECTED:
            return False, "Account request is already rejected."
        req.status = RequestStatus.REJECTED
        db.commit()
        return True, "Account request rejected."

    existing_user = (
        db.query(User)
        .filter(
            or_(
                func.lower(User.email) == req.email.strip().lower(),
                func.lower(User.employee_id) == req.employee_id.strip().lower(),
            )
        )
        .first()
    )
    if existing_user:
        return False, "Cannot approve: Employee ID or EVSU email is already registered to an existing account."

    pw_attr = _user_password_attr()
    new_user_kwargs = {
        "employee_id": req.employee_id.strip(),
        "full_name": req.full_name.strip(),
        "email": req.email.strip().lower(),
        "department": req.department,
        pw_attr: req.password_hash,
        "role": UserRole.INSTRUCTOR,
        "is_active": True,
    }
    if hasattr(User, "status"):
        new_user_kwargs["status"] = RequestStatus.APPROVED

    db.add(User(**new_user_kwargs))
    req.status = RequestStatus.APPROVED
    db.commit()
    return True, "Instructor account approved and created."


def delete_registration_request(db: Session, req_id: int) -> tuple[bool, str]:
    req = db.query(AccountRegistrationRequest).filter(AccountRegistrationRequest.id == req_id).first()
    if not req:
        return False, "Account registration record not found."
    db.delete(req)
    db.commit()
    return True, "Rejected account registration record deleted."


def decide_profile_change(db: Session, req_id: int, approve: bool) -> tuple[bool, str]:
    req = db.query(ProfileChangeRequest).filter(ProfileChangeRequest.id == req_id).first()
    if not req or req.status != RequestStatus.PENDING:
        return False, "Profile change request not found or already processed."

    if not approve:
        req.status = RequestStatus.REJECTED
        db.commit()
        return True, "Profile change request rejected."

    target_user = db.query(User).filter(User.id == req.user_id).first()
    if target_user:
        target_user.full_name = req.new_full_name
        target_user.email = req.new_email
        if hasattr(target_user, "department"):
            target_user.department = req.new_department

    req.status = RequestStatus.APPROVED
    db.commit()
    return True, "Profile change approved."