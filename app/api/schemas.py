from pydantic import BaseModel, ConfigDict, EmailStr, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# Passwords are never stripped or trimmed.
class LoginIn(_Strict):
    email: str = Field(max_length=190)
    password: str = Field(max_length=1024, json_schema_extra={"strip": False})
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    password: str = Field(max_length=1024)


class SetupIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(max_length=1024)


class ChangePasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class MfaVerifyIn(_Strict):
    code: str | None = Field(default=None, pattern=r"^\d{6}$")
    recovery_code: str | None = Field(default=None, min_length=32, max_length=32, pattern=r"^[0-9a-fA-F]{32}$")


class UserCreateIn(_Strict):
    name: str = Field(min_length=1, max_length=150)
    email: EmailStr
    role_ids: list[int] = Field(default_factory=list, max_length=20)


class UserUpdateIn(_Strict):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class RoleIdsIn(_Strict):
    role_ids: list[int] = Field(max_length=20)


class RoleIn(_Strict):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)
    permissions: list[str] = Field(max_length=100)


class RoleUpdateIn(_Strict):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)
    permissions: list[str] | None = Field(default=None, max_length=100)
