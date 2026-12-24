from pydantic import BaseModel


class MonthHolidaysResponse(BaseModel):
    year: int
    month: int
    holidays: dict[str, str]
    default_holidays: dict[str, str]
    is_custom: bool
    has_lunar_defaults: bool


class MonthHolidaysUpdateRequest(BaseModel):
    holidays: dict[str, str]
