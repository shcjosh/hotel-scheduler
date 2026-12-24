from pydantic import BaseModel


class MonthMeetingsResponse(BaseModel):
    year: int
    month: int
    days: list[int]
    default_days: list[int]
    is_custom: bool


class MonthMeetingsUpdateRequest(BaseModel):
    days: list[int]
