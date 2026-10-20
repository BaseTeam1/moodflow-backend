import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


def validate_parental_consent(
    birth_date: date | None,
    parent_email: str | None,
    parent_consent_confirmed: bool | None,
) -> None:
    """Raise ValueError if a user under 14 lacks parental email or consent."""
    if not birth_date:
        return
    today = date.today()
    age = today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))
    if age < 14:
        if not parent_email:
            raise ValueError("For under-14 users, parental email is required.")
        if not parent_consent_confirmed:
            raise ValueError("For under-14 users, parental consent must be confirmed.")


class UserRegisterRequest(BaseModel):
    first_name: str | None = Field(default=None, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128, description="Password must be between 8 and 128 characters long.")
    birth_date: date | None = None
    parent_consent_confirmed: bool | None = False
    parent_email: EmailStr | None = None

    @field_validator("email", "parent_email")
    @classmethod
    def lowercase_email(cls, v):
        return v.lower() if v else v

    @model_validator(mode="after")
    def validate_age_and_parental_consent(self):
       validate_parental_consent(self.birth_date, self.parent_email, self.parent_consent_confirmed)
       return self

class UserResponse(BaseModel):
    id: uuid.UUID
    first_name: str | None
    birth_date: date | None
    parent_consent_confirmed: bool
    parent_email: EmailStr | None
    email: EmailStr
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class UserUpdateRequest(BaseModel):
   first_name: str | None = None
   birth_date: date | None = None
   parent_consent_confirmed: bool | None = None
   parent_email: EmailStr | None = None

   @field_validator("parent_email")
   @classmethod
   def lowercase_email(cls, v):
       return v.lower() if v else v

class TokenResponse(BaseModel):
                access_token: str
                token_type: str = "bearer"