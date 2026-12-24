from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.schemas.holidays import MonthHolidaysResponse, MonthHolidaysUpdateRequest
from app.services import holiday_service

router = APIRouter()


@router.get("/holidays/{year}/{month}", response_model=MonthHolidaysResponse)
def get_month_holidays(year: int, month: int, db: Session = Depends(get_db)):
    try:
        return holiday_service.get_month_holidays_info(db, year, month)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.put("/holidays/{year}/{month}", response_model=MonthHolidaysResponse)
def update_month_holidays(
    year: int,
    month: int,
    req: MonthHolidaysUpdateRequest,
    db: Session = Depends(get_db),
):
    try:
        return holiday_service.save_month_holidays(db, year, month, req.holidays)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.delete("/holidays/{year}/{month}", response_model=MonthHolidaysResponse)
def reset_month_holidays(year: int, month: int, db: Session = Depends(get_db)):
    try:
        return holiday_service.reset_month_holidays(db, year, month)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
