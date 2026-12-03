import csv
from datetime import date, datetime, time, timedelta
from html.parser import HTMLParser
import io
import re
from sqlalchemy import and_, func, text
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.features.schedules.models import Reservation
from app.features.schedules.schemas import normalize_subject_code
from app.features.users.models import RequestStatus, User, UserRole


class _HTMLTableParser(HTMLParser):
    """Extracts rows from HTML tables (including EVSU portal saves and HTML-disguised .xls exports)."""

    def __init__(self):
        super().__init__()
        self.in_row = False
        self.in_cell = False
        self.rows: list[list[str]] = []
        self.current_row: list[str] = []
        self.current_cell: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "tr":
            self.in_row = True
            self.current_row = []
        elif t in ("td", "th") and self.in_row:
            self.in_cell = True
            self.current_cell = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("td", "th") and self.in_cell:
            self.in_cell = False
            cell_text = re.sub(r"\s+", " ", "".join(self.current_cell)).strip()
            self.current_row.append(cell_text)
        elif t == "tr" and self.in_row:
            self.in_row = False
            if any(c.strip() for c in self.current_row):
                self.rows.append(self.current_row)

    def handle_data(self, data):
        if self.in_cell:
            self.current_cell.append(data)


def _normalize_header(text_val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text_val or "").strip().lower())


def parse_evsu_days(raw_days: str) -> list[int]:
    """
    Converts EVSU day strings into Python weekday integers (Mon=0 .. Sun=6).
    Handles MON, TUE, TUES, WED, THU, THUR, THURS, FRI, SAT, SUN, TTH, MWF, MW, TF, etc.
    """
    cleaned = re.sub(r"[^A-Z/,&\s-]", "", (raw_days or "").upper()).strip()
    if not cleaned:
        return []

    day_map = {
        "MONDAY": 0,
        "MON": 0,
        "M": 0,
        "TUESDAY": 1,
        "TUES": 1,
        "TUE": 1,
        "T": 1,
        "WEDNESDAY": 2,
        "WED": 2,
        "W": 2,
        "THURSDAY": 3,
        "THURS": 3,
        "THUR": 3,
        "THU": 3,
        "TH": 3,
        "FRIDAY": 4,
        "FRI": 4,
        "F": 4,
        "SATURDAY": 5,
        "SAT": 5,
        "S": 5,
        "SUNDAY": 6,
        "SUN": 6,
    }

    result: list[int] = []
    parts = [p.strip() for p in re.split(r"[/,&\s-]+", cleaned) if p.strip()]

    for part in parts:
        if part in day_map:
            if day_map[part] not in result:
                result.append(day_map[part])
            continue

        # Scan multi-day compact codes like TTH, MWF, MW, TF, MTH
        idx = 0
        while idx < len(part):
            matched = False
            for token in ("THURS", "THUR", "TUES", "MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN", "TH", "M", "T", "W", "F", "S"):
                if part.startswith(token, idx):
                    wd = day_map[token]
                    if wd not in result:
                        result.append(wd)
                    idx += len(token)
                    matched = True
                    break
            if not matched:
                idx += 1

    return sorted(result)


def _parse_single_evsu_time(raw_token: str) -> time | None:
    """
    Parses EVSU time tokens like:
    '10AM', '12NN', '12MN', '7:30AM', '12:30PM', '1:00PM', '13:00'
    """
    token = re.sub(r"\s+", "", (raw_token or "").upper()).replace(".", "")
    if not token:
        return None

    # Handle 12NN (Noon) and 12MN (Midnight)
    if token in ("12NN", "12:00NN", "NN"):
        return time(12, 0)
    if token in ("12MN", "12:00MN", "MN"):
        return time(0, 0)

    match = re.match(r"^(\d{1,2})(?::(\d{2}))?(AM|PM|NN|MN)?$", token)
    if not match:
        return None

    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    meridiem = match.group(3)

    if meridiem == "NN":
        hour = 12
    elif meridiem == "MN":
        hour = 0
    elif meridiem == "PM":
        if hour != 12:
            hour += 12
    elif meridiem == "AM":
        if hour == 12:
            hour = 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time(hour, minute)


def parse_evsu_time_range(raw_time: str) -> tuple[time, time] | None:
    """Parses EVSU time ranges like '10AM-12NN' or '7:30AM-9:30AM'."""
    cleaned = (raw_time or "").strip().replace("–", "-").replace("—", "-")
    if "-" not in cleaned:
        return None
    left, right = cleaned.split("-", 1)
    start_t = _parse_single_evsu_time(left)
    end_t = _parse_single_evsu_time(right)
    if not start_t or not end_t or end_t <= start_t:
        return None
    return start_t, end_t


def _extract_rows_from_file(filename: str, raw_bytes: bytes) -> list[list[str]]:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    # 1. Modern Excel (.xlsx / .xlsm)
    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as exc:
            raise ValueError(
                "openpyxl is required to read .xlsx files. Install it with: pip install openpyxl"
            ) from exc

        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
        rows: list[list[str]] = []
        for sheet in wb.worksheets:
            for row in sheet.iter_rows(values_only=True):
                str_row = [str(cell).strip() if cell is not None else "" for cell in row]
                if any(str_row):
                    rows.append(str_row)
        return rows

    # 2. Legacy .xls (could be binary BIFF .xls or HTML-table .xls exported by web portals)
    if ext == ".xls":
        head_sample = raw_bytes[:2048].lower()
        if b"<table" in head_sample or b"<html" in head_sample or b"<tr" in head_sample:
            parser = _HTMLTableParser()
            parser.feed(raw_bytes.decode("utf-8", errors="ignore"))
            return parser.rows
        try:
            import xlrd

            book = xlrd.open_workbook(file_contents=raw_bytes)
            rows = []
            for sheet in book.sheets():
                for r_idx in range(sheet.nrows):
                    str_row = [str(sheet.cell_value(r_idx, c_idx)).strip() for c_idx in range(sheet.ncols)]
                    if any(str_row):
                        rows.append(str_row)
            return rows
        except ImportError as exc:
            raise ValueError(
                "Legacy binary .xls file detected. Please save it as .xlsx or .csv in Excel and upload again."
            ) from exc

    # 3. HTML web export (.html / .htm)
    if ext in (".html", ".htm"):
        parser = _HTMLTableParser()
        parser.feed(raw_bytes.decode("utf-8", errors="ignore"))
        return parser.rows

    # 4. CSV / TSV / Text (.csv, .tsv, .txt)
    if ext in (".csv", ".tsv", ".txt"):
        text_data = raw_bytes.decode("utf-8-sig", errors="ignore")
        sample = text_data[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(text_data), dialect)
        return [[cell.strip() for cell in row] for row in reader if any(cell.strip() for cell in row)]

    # 5. PDF (.pdf)
    if ext == ".pdf":
        rows = []
        try:
            import pdfplumber

            with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
                for page in pdf.pages:
                    tables = page.extract_tables() or []
                    for tbl in tables:
                        for row in tbl:
                            str_row = [re.sub(r"\s+", " ", (c or "")).strip() for c in row]
                            if any(str_row):
                                rows.append(str_row)
            if rows:
                return rows
        except ImportError:
            pass

        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            for page in reader.pages:
                txt = page.extract_text() or ""
                for line in txt.splitlines():
                    cols = [c.strip() for c in re.split(r"\s{2,}|\t", line) if c.strip()]
                    if len(cols) >= 5:
                        rows.append(cols)
            if rows:
                return rows
        except ImportError as exc:
            raise ValueError(
                "PDF parsing requires pdfplumber or pypdf, or save your EVSU schedule as .xlsx / .csv."
            ) from exc

        raise ValueError("Could not extract table rows from the PDF. Please export or save as .xlsx or .csv.")

    raise ValueError("Unsupported file format. Please upload an Excel (.xlsx/.xls), CSV, HTML, or PDF file.")


def parse_evsu_schedule_entries(filename: str, raw_bytes: bytes) -> list[dict]:
    """
    Extracts clean schedule items from EVSU table rows.
    Captures: Subjcode, Description, Days, Time, Room, Prof.
    Explicitly ignores: Sec., Bldg., Units.
    """
    rows = _extract_rows_from_file(filename, raw_bytes)
    if not rows:
        raise ValueError("The uploaded file appears to be empty or has no readable schedule rows.")

    col_map: dict[str, int] = {}
    header_row_idx: int | None = None

    header_aliases = {
        "subjcode": {"subjcode", "subjectcode", "coursecode", "code"},
        "description": {"description", "subjectname", "subjecttitle", "coursetitle", "title", "subject"},
        "days": {"days", "day"},
        "time": {"time", "schedule", "timeperiod"},
        "room": {"room", "classroom", "rm"},
        "prof": {"prof", "professor", "instructor", "faculty", "teacher"},
        # Explicitly ignored columns:
        # "sec", "section", "bldg", "building", "units", "unit"
    }

    for idx, row in enumerate(rows):
        norm_cells = [_normalize_header(c) for c in row]
        found: dict[str, int] = {}
        for col_idx, cell_key in enumerate(norm_cells):
            for canonical, aliases in header_aliases.items():
                if cell_key in aliases and canonical not in found:
                    found[canonical] = col_idx
        if {"subjcode", "days", "time", "room"}.issubset(found.keys()):
            col_map = found
            header_row_idx = idx
            break

    if header_row_idx is None:
        raise ValueError(
            "Could not find the EVSU schedule header row (expected columns: Subjcode, Description, Days, Time, Room, Prof.)."
        )

    entries: list[dict] = []
    last_subj_code = ""
    last_description = ""
    last_prof = ""

    for row in rows[header_row_idx + 1 :]:
        def _cell(key: str) -> str:
            c_idx = col_map.get(key)
            if c_idx is None or c_idx >= len(row):
                return ""
            return (row[c_idx] or "").strip()

        raw_subj = _cell("subjcode")
        raw_desc = _cell("description")
        raw_days = _cell("days")
        raw_time = _cell("time")
        raw_room = _cell("room")
        raw_prof = _cell("prof")

        # Skip repeated table headers if multi-page
        if _normalize_header(raw_subj) in header_aliases["subjcode"]:
            continue

        if not raw_days and not raw_time and not raw_room:
            continue

        is_lab_continuation = (
            not raw_subj
            and ("lab schedule" in raw_desc.lower() or raw_desc.startswith("--"))
        )

        if raw_subj:
            subj_code = normalize_subject_code(raw_subj)
            clean_desc = re.sub(r"\(\*\)", "", raw_desc).strip()
            clean_desc = re.sub(r"\s+", " ", clean_desc) or subj_code
            last_subj_code = subj_code
            last_description = clean_desc
        elif is_lab_continuation and last_subj_code:
            subj_code = last_subj_code
            clean_desc = f"{last_description} (Lab)" if last_description else f"{subj_code} (Lab)"
        elif last_subj_code and not raw_subj:
            subj_code = last_subj_code
            clean_desc = re.sub(r"\(\*\)", "", raw_desc).strip() or last_description
        else:
            continue

        prof_name = re.sub(r"\s+", " ", raw_prof).strip() or last_prof or "EVSU Faculty"
        if raw_prof:
            last_prof = prof_name

        weekdays = parse_evsu_days(raw_days)
        time_pair = parse_evsu_time_range(raw_time)
        room_label = re.sub(r"\s+", " ", raw_room).strip().upper()

        if not weekdays or not time_pair or not room_label:
            continue

        entries.append(
            {
                "subject_code": subj_code,
                "subject_name": clean_desc,
                "weekdays": weekdays,
                "start_time": time_pair[0],
                "end_time": time_pair[1],
                "room_name": room_label,
                "prof_name": prof_name,
            }
        )

    if not entries:
        raise ValueError("No valid class schedule rows could be parsed from the uploaded file.")

    return entries


def _normalize_person_tokens(name: str) -> set[str]:
    cleaned = re.sub(r"\b(prof|engr|dr|mr|ms|mrs|sir|maam)\b\.?", "", (name or "").lower())
    tokens = {t for t in re.findall(r"[a-z]{2,}", cleaned)}
    return tokens


def _format_evsu_prof_display(raw_prof: str) -> str:
    """Converts 'BERTULFO, EDWARD B.' -> 'Edward B. Bertulfo' while preserving middle initial."""
    clean = re.sub(r"\s+", " ", (raw_prof or "").strip())
    if "," in clean:
        last_part, first_part = [p.strip() for p in clean.split(",", 1)]
        formatted_first = " ".join(
            w.upper() if len(w.rstrip(".")) == 1 else w.capitalize()
            for w in first_part.split()
        )
        formatted_last = " ".join(w.capitalize() for w in last_part.split())
        return f"{formatted_first} {formatted_last}".strip()
    return clean


def _resolve_or_create_professor(db: Session, raw_prof: str, cache: dict[str, int]) -> int:
    key = raw_prof.strip().upper()
    if key in cache:
        return cache[key]

    target_tokens = _normalize_person_tokens(raw_prof)
    instructors = db.query(User).filter(User.role == UserRole.INSTRUCTOR).all()

    for inst in instructors:
        inst_tokens = _normalize_person_tokens(inst.full_name)
        if target_tokens and inst_tokens and target_tokens.issubset(inst_tokens):
            cache[key] = inst.id
            return inst.id
        if target_tokens and inst_tokens and inst_tokens.issubset(target_tokens) and len(inst_tokens) >= 2:
            cache[key] = inst.id
            return inst.id

    display_name = _format_evsu_prof_display(raw_prof)
    slug = re.sub(r"[^a-z0-9]+", ".", raw_prof.lower()).strip(".") or "faculty"
    base_email = f"{slug}.evsu@evsu.edu.ph"
    candidate_email = base_email
    suffix = 1
    while db.query(User).filter(func.lower(User.email) == candidate_email).first():
        suffix += 1
        candidate_email = f"{slug}.{suffix}.evsu@evsu.edu.ph"

    pw_attr = "password_hash" if hasattr(User, "password_hash") else "hashed_password"
    user_kwargs = {
        "full_name": display_name,
        "email": candidate_email,
        pw_attr: hash_password("EvsuFaculty@2026"),
        "role": UserRole.INSTRUCTOR,
        "is_active": True,
    }
    if hasattr(User, "department"):
        user_kwargs["department"] = "Information Departement"
    if hasattr(User, "status"):
        user_kwargs["status"] = RequestStatus.APPROVED

    new_prof = User(**user_kwargs)
    db.add(new_prof)
    db.flush()
    cache[key] = new_prof.id
    return new_prof.id


def _resolve_or_create_classroom(db: Session, raw_room: str, cache: dict[str, int]) -> int:
    key = raw_room.strip().upper()
    if key in cache:
        return cache[key]

    compact_key = re.sub(r"\s+", "", key)
    rows = db.execute(text("SELECT id, room_name FROM classrooms")).fetchall()
    for r in rows:
        db_name = (r.room_name or "").strip().upper()
        if db_name == key or re.sub(r"\s+", "", db_name) == compact_key:
            cache[key] = r.id
            return r.id

    db.execute(
        text("INSERT INTO classrooms (room_name, capacity, location) VALUES (:rname, :cap, :loc)"),
        {"rname": key, "cap": 40, "loc": "EVSU Campus"},
    )
    db.flush()
    created = db.execute(
        text("SELECT id FROM classrooms WHERE UPPER(room_name) = :rname LIMIT 1"),
        {"rname": key},
    ).fetchone()
    cache[key] = created.id
    return created.id


def import_evsu_semester_schedules(
    db: Session,
    filename: str,
    raw_bytes: bytes,
    semester: str,
    school_year: str,
    start_date: date,
    end_date: date | None = None,
) -> dict:
    """
    Parses an EVSU schedule file and inserts locked (non-voidable) APPROVED schedules
    across every matching weekday from start_date through end_date (defaults to 18 weeks).
    """
    if end_date is None:
        end_date = start_date + timedelta(weeks=18)
    if end_date < start_date:
        raise ValueError("Semester end date cannot be earlier than the semester start date.")

    clean_sem = semester.strip() or "1st Semester"
    clean_sy = school_year.strip() or f"{start_date.year}-{start_date.year + 1}"
    semester_label = f"{clean_sem} SY {clean_sy}"

    entries = parse_evsu_schedule_entries(filename, raw_bytes)

    room_cache: dict[str, int] = {}
    prof_cache: dict[str, int] = {}

    inserted_count = 0
    skipped_duplicates = 0
    rejected_conflicts = 0
    now_utc = datetime.utcnow()

    for entry in entries:
        classroom_id = _resolve_or_create_classroom(db, entry["room_name"], room_cache)
        instructor_id = _resolve_or_create_professor(db, entry["prof_name"], prof_cache)
        purpose_text = f"{entry['subject_name']} [{semester_label}]"[:255]

        current_day = start_date
        while current_day <= end_date:
            if current_day.weekday() in entry["weekdays"]:
                # Skip if already imported / booked at the exact same room, date, and time
                existing_approved = (
                    db.query(Reservation)
                    .filter(
                        Reservation.classroom_id == classroom_id,
                        Reservation.reservation_date == current_day,
                        Reservation.status == RequestStatus.APPROVED,
                        and_(
                            Reservation.start_time < entry["end_time"],
                            Reservation.end_time > entry["start_time"],
                        ),
                    )
                    .first()
                )
                if existing_approved:
                    skipped_duplicates += 1
                    current_day += timedelta(days=1)
                    continue

                # Auto-reject any pending instructor requests that collide with the official EVSU schedule
                colliding_pending = (
                    db.query(Reservation)
                    .filter(
                        Reservation.classroom_id == classroom_id,
                        Reservation.reservation_date == current_day,
                        Reservation.status == RequestStatus.PENDING,
                        and_(
                            Reservation.start_time < entry["end_time"],
                            Reservation.end_time > entry["start_time"],
                        ),
                    )
                    .all()
                )
                for pend in colliding_pending:
                    pend.status = RequestStatus.REJECTED
                    pend.rejection_reason = f"Reserved for official EVSU schedule ({semester_label})"
                    pend.decided_at = now_utc
                    rejected_conflicts += 1

                db.add(
                    Reservation(
                        classroom_id=classroom_id,
                        instructor_id=instructor_id,
                        reservation_date=current_day,
                        start_time=entry["start_time"],
                        end_time=entry["end_time"],
                        subject_code=entry["subject_code"],
                        purpose=purpose_text,
                        status=RequestStatus.APPROVED,
                        is_evsu_official=True,
                        semester_label=semester_label,
                        decided_at=now_utc,
                    )
                )
                inserted_count += 1

            current_day += timedelta(days=1)

    db.commit()

    return {
        "semester_label": semester_label,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "parsed_subjects": len(entries),
        "rooms_matched": len(room_cache),
        "professors_matched": len(prof_cache),
        "inserted_sessions": inserted_count,
        "skipped_duplicates": skipped_duplicates,
        "rejected_conflicts": rejected_conflicts,
    }