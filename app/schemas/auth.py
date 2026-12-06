import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field, field_validator, model_validator


def _empty_to_none(v):
    """Swagger UI sends "" for a cleared optional field; treat it as not provided."""
    if isinstance(v, str) and not v.strip():
        return None
    return v


def is_under_14(birth_date: date | None) -> bool:
    if not birth_date:
        return False
    today = date.today()
    age = today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))
    return age < 14


def validate_parental_consent(
    birth_date: date | None,
    parent_email: str | None,
    parent_consent_confirmed: bool | None,
) -> None:
    """Raise ValueError if a user under 14 lacks parental email or consent."""
    if is_under_14(birth_date):
        if not parent_email:
            raise ValueError("For under-14 users, parental email is required.")
        if not parent_consent_confirmed:
            raise ValueError("For under-14 users, parental consent must be confirmed.")


MAX_AGE_YEARS = 120


def validate_birth_date(v: date) -> date:
    """Same rule as the mobile client (Validators.birthDate): not in the future, age at most 120 years."""
    today = date.today()
    if v > today:
        raise ValueError("Birth date cannot be in the future.")
    if (today.year - v.year - ((today.month, today.day) < (v.month, v.day))) > MAX_AGE_YEARS:
        raise ValueError(f"Birth date is not plausible: age over {MAX_AGE_YEARS} years.")
    return v


def validate_new_password(v: str) -> str:
    if not any(c.isalpha() for c in v) or not any(c.isdigit() for c in v):
        raise ValueError("Password must contain at least one letter and one digit.")
    return v


NEW_PASSWORD_FIELD = Field(min_length=8, max_length=128, description="8-128 characters, at least one letter and one digit.")
CODE_FIELD = Field(pattern=r"^\d{6}$", description="6-digit code from the email.")


class UserRegisterRequest(BaseModel):
    first_name: str | None = Field(default=None, max_length=100)
    email: EmailStr
    password: str = NEW_PASSWORD_FIELD
    birth_date: date
    parent_consent_confirmed: bool | None = False
    parent_email: EmailStr | None = None

    @field_validator("parent_email", "first_name", mode="before")
    @classmethod
    def blank_to_none(cls, v):
        return _empty_to_none(v)

    @field_validator("email", "parent_email")
    @classmethod
    def lowercase_email(cls, v):
        return v.lower() if v else v

    @field_validator("password")
    @classmethod
    def password_has_letter_and_digit(cls, v: str) -> str:
        return validate_new_password(v)

    @field_validator("birth_date")
    @classmethod
    def birth_date_is_plausible(cls, v: date) -> date:
        return validate_birth_date(v)

    @model_validator(mode="after")
    def validate_age_and_parental_consent(self):
        validate_parental_consent(self.birth_date, self.parent_email, self.parent_consent_confirmed)
        if not is_under_14(self.birth_date):
            self.parent_consent_confirmed = False
        return self


class UserResponse(BaseModel):
    id: uuid.UUID
    first_name: str | None
    birth_date: date
    parent_consent_confirmed: bool
    parent_email: EmailStr | None
    email: EmailStr
    is_active: bool
    created_at: datetime
    updated_at: datetime
    # Profile picture (US-06/US-07). A preset is drawn by the client from its assets; an upload is fetched
    # with GET /auth/me/avatar (needs the token, so it can't be a plain image URL).
    avatar_preset: str | None = Field(default=None, description="One of GET /auth/avatar-presets, or null.")
    avatar_updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)

    @computed_field
    @property
    def avatar_kind(self) -> Literal["none", "preset", "upload"]:
        if self.avatar_preset:
            return "preset"
        return "upload" if self.avatar_updated_at else "none"


class UserUpdateRequest(BaseModel):
    first_name: str | None = None
    # Read-only after registration (decision 14.11.2026): the under-14 rules
    # (BR8, companion access) depend on it. Kept in the schema only so a client
    # that still sends it gets a clear 422 `birth_date_readonly`.
    birth_date: date | None = Field(default=None, description="Read-only: any value gives 422 birth_date_readonly.")
    parent_consent_confirmed: bool | None = None
    parent_email: EmailStr | None = None

    @field_validator("parent_email", "first_name", mode="before")
    @classmethod
    def blank_to_none(cls, v):
        return _empty_to_none(v)

    @field_validator("parent_email")
    @classmethod
    def lowercase_email(cls, v):
        return v.lower() if v else v


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class PasswordResetRequest(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def lowercase_email(cls, v):
        return v.lower()


class PasswordResetConfirm(BaseModel):
    email: EmailStr
    code: str = CODE_FIELD
    new_password: str = NEW_PASSWORD_FIELD

    @field_validator("email")
    @classmethod
    def lowercase_email(cls, v):
        return v.lower()

    @field_validator("new_password")
    @classmethod
    def password_has_letter_and_digit(cls, v: str) -> str:
        return validate_new_password(v)


class EmailChangeRequest(BaseModel):
    new_email: EmailStr
    # Re-entering the password stops someone with an unlocked phone from taking over the account.
    password: str = Field(min_length=1, max_length=128)

    @field_validator("new_email")
    @classmethod
    def lowercase_email(cls, v):
        return v.lower()


class EmailChangeConfirm(BaseModel):
    code: str = CODE_FIELD


class AvatarPresetRequest(BaseModel):
    preset: str = Field(min_length=1, max_length=32, examples=["avatar_01"])


class AvatarPresetsResponse(BaseModel):
    presets: list[str]
    upload_formats: list[str]
    upload_max_bytes: int


class AccountDeleteRequest(BaseModel):
    # US: "Видалити акаунт" is confirmed with the password.
    password: str = Field(min_length=1, max_length=128)
