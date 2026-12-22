from database import get_db
from models.race import RaceClass
from sqlalchemy.orm import Session

from fastapi import APIRouter
from fastapi import Depends


router = APIRouter(prefix="/classes", tags=["classes"])


@router.get("")
def list_classes(db: Session = Depends(get_db)):
    """Список классов картинга. Порядок — RaceClass.sort_order (как на сайте)."""
    classes = (db.query(RaceClass)
               .filter(RaceClass.app_only.is_(False))
               .order_by(RaceClass.sort_order, RaceClass.name)
               .all())
    return [{"id": c.id, "name": c.name} for c in classes]
