from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.schemas.meetings import MonthMeetingsResponse, MonthMeetingsUpdateRequest
from app.services import meeting_service

router = APIRouter()


@router.get("/meetings/{year}/{month}", response_model=MonthMeetingsResponse)
def get_month_meetings(year: int, month: int, db: Session = Depends(get_db)):
    try:
        return meeting_service.get_month_meetings_info(db, year, month)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.put("/meetings/{year}/{month}", response_model=MonthMeetingsResponse)
def update_month_meetings(
    year: int,
    month: int,
    req: MonthMeetingsUpdateRequest,
    db: Session = Depends(get_db),
):
    try:
        return meeting_service.save_month_meetings(db, year, month, req.days)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.delete("/meetings/{year}/{month}", response_model=MonthMeetingsResponse)
def reset_month_meetings(year: int, month: int, db: Session = Depends(get_db)):
    try:
        return meeting_service.reset_month_meetings(db, year, month)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
