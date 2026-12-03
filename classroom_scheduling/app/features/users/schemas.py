import re
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

EVSU_INSTRUCTOR_EMAIL_RE = re.compile(r"^[a-z]+(?:-[a-z]+)*\.[a-z]+(?:-[a-z]+)*@evsu\.edu\.ph$")


class LoginSchema(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class AccountRequestSchema(BaseModel):
    employee_id: str = Field(..., min_length=2, max_length=50)
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=10, max_length=150)
    department: str = Field(default="", max_length=100)
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("employee_id", "full_name", "department")
    @classmethod
    def strip_whitespace(cls, v: str) -> str:
        return v.strip()

    @field_validator("email")
    @classmethod
    def validate_evsu_email_pattern(cls, v: str) -> str:
        clean = v.strip().lower()
        if not EVSU_INSTRUCTOR_EMAIL_RE.match(clean):
            raise ValueError(
                "EVSU email must follow the firstname.lastname@evsu.edu.ph format (e.g., juan.delacruz@evsu.edu.ph)."
            )
        return clean

    @model_validator(mode="after")
    def passwords_match(self) -> "AccountRequestSchema":
        if self.password != self.confirm_password:
            raise ValueError("Password and confirmation password do not match.")
        return self


class ProfileChangeSchema(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    department: str = Field(default="", max_length=100)

    @field_validator("full_name", "department")
    @classmethod
    def strip_whitespace(cls, v: str) -> str:
        return v.strip()


class PasswordChangeSchema(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_new_password: str = Field(..., min_length=8, max_length=128)

    @model_validator(mode="after")
    def validate_passwords(self) -> "PasswordChangeSchema":
        if self.new_password != self.confirm_new_password:
            raise ValueError("New password and confirmation password do not match.")
        if self.current_password == self.new_password:
            raise ValueError("New password must be different from your current password.")
        return self