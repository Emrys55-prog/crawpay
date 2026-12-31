from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool, StrictInt, StringConstraints

# No control characters: these strings end up in emails and logs.
Name = Annotated[str, StringConstraints(min_length=1, max_length=150, pattern=r"^[^\x00-\x1f\x7f]+$")]
Line = Annotated[str, StringConstraints(min_length=3, max_length=190, pattern=r"^[^\x00-\x1f\x7f]+$")]
Phone = Annotated[str, StringConstraints(pattern=r"^\+?[0-9 ]{7,19}$")]
Secret = Annotated[str, StringConstraints(min_length=8, max_length=200, pattern=r"^\S+$")]
Number = Annotated[str, StringConstraints(pattern=r"^\d{5,10}$")]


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


class RecoveryCodesIn(PasswordIn):
    code: str = Field(pattern=r"^\d{6}$")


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


class RecoveryRequestIn(_Strict):
    email: str = Field(min_length=3, max_length=190)


class RecoveryConfirmIn(_Strict):
    token: str = Field(min_length=20, max_length=200)


class OrganizationCreateIn(_Strict):
    name: Name
    reference: Annotated[str, StringConstraints(max_length=100)] | None = None
    contact_email: EmailStr
    contact_phone: Phone | None = None
    admin_name: Name
    admin_email: EmailStr


class OrganizationUpdateIn(_Strict):
    name: Name | None = None
    reference: Annotated[str, StringConstraints(max_length=100)] | None = None
    contact_email: EmailStr | None = None
    contact_phone: Phone | None = None


class ContactsIn(_Strict):
    contact_email: EmailStr | None = None
    contact_phone: Phone | None = None


class ReasonIn(_Strict):
    reason: str = Field(min_length=3, max_length=500)


class InviteIn(_Strict):
    name: Name
    email: EmailStr


class WrittenRequestIn(_Strict):
    written_reference: Line


class ConfirmDeletionIn(_Strict):
    written_reference: Line
    message: str = Field(min_length=10, max_length=2000)


class DeletionRequestIn(_Strict):
    confirm: Literal["delete org"]


class CredentialsIn(_Strict):
    shortcode: Number
    till_number: Number
    transaction_type: Literal["CustomerBuyGoodsOnline", "CustomerPayBillOnline"]
    consumer_key: Secret
    consumer_secret: Secret
    passkey: Secret


Website = Annotated[str, StringConstraints(max_length=255, pattern=r"^[^\x00-\x20\x7f]*$")]


class ClientCreateIn(_Strict):
    name: Name
    website_url: Website | None = None
    environment: Literal["sandbox", "production"]


class ClientUpdateIn(_Strict):
    name: Name | None = None
    website_url: Website | None = None


class RotateSecretIn(_Strict):
    # Required on purpose: whoever rotates must say whether the old secret may live on.
    keep_old_secret: StrictBool


class StkPushIn(_Strict):
    phone: Phone
    amount: StrictInt = Field(ge=1, le=250_000)  # whole shillings
    merchant_reference: Annotated[str, StringConstraints(min_length=1, max_length=100,
                                                         pattern=r"^[^\x00-\x1f\x7f]+$")]
    account_reference: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{1,12}$")] = "Payment"
    description: Annotated[str, StringConstraints(min_length=1, max_length=13,
                                                  pattern=r"^[^\x00-\x1f\x7f]+$")] = "Payment"


class LiveRequestIn(_Strict):
    organization_name: Name
    contact_email: EmailStr
    contact_phone: Phone | None = None
    admin_name: Name
    admin_email: EmailStr


class WebhookIn(_Strict):
    url: str = Field(min_length=1, max_length=500)


class DashboardPushIn(_Strict):
    client_id: StrictInt = Field(ge=1)
    phone: Phone
    amount: StrictInt = Field(ge=1, le=250_000)
    reference: Annotated[str, StringConstraints(min_length=1, max_length=95, pattern=r"^[^\x00-\x1f\x7f]+$")]
    account_reference: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{1,12}$")] = "Payment"


class SimulationIn(_Strict):
    client_id: StrictInt = Field(ge=1)
    amount: StrictInt = Field(ge=1, le=250_000)
