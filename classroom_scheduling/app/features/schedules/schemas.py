import re
from datetime import date, time
from pydantic import BaseModel, Field, field_validator, model_validator


def normalize_subject_code(raw: str) -> str:
    """Standardizes subject codes like 'IT- 213', 'CCNA 313', or 'it 353a' into 'CCNA - 313'."""
    cleaned = re.sub(r"[<>\"';]", "", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).upper()
    if "-" in cleaned:
        cleaned = re.sub(r"^([A-Z0-9]+)\s*-\s*(.+)$", r"\1 - \2", cleaned)
    else:
        cleaned = re.sub(r"^([A-Z]{2,10})\s*(\d+[A-Z0-9]*)$", r"\1 - \2", cleaned)
    return cleaned


class ReservationCreateSchema(BaseModel):
    classroom_id: int = Field(..., ge=1)
    reservation_date: date
    start_time: time
    end_time: time
    subject_code: str = Field(..., min_length=2, max_length=50)
    purpose: str = Field(..., min_length=3, max_length=255)

    @field_validator("subject_code")
    @classmethod
    def format_subject_code(cls, value: str) -> str:
        formatted = normalize_subject_code(value)
        if len(formatted) < 2:
            raise ValueError("Subject code is required.")
        return formatted

    @field_validator("purpose")
    @classmethod
    def sanitize_purpose(cls, value: str) -> str:
        cleaned = re.sub(r"[<>\"';]", "", value).strip()
        if len(cleaned) < 3:
            raise ValueError("Purpose must be at least 3 characters.")
        return cleaned

    @model_validator(mode="after")
    def validate_time_range(self):
        if self.end_time <= self.start_time:
            raise ValueError("End time must be strictly later than start time.")
        return self