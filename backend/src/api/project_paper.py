from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from src.core.db import get_db
from src.research.api import call, require_schema
from src.research.project_paper_schemas import ProjectPaperPage
from src.services.project_paper_service import paper_page


router = APIRouter(prefix='/api/research/projects', tags=['research-projects'], dependencies=[Depends(require_schema)])


@router.get('/{project_id}/paper', response_model=ProjectPaperPage)
def project_paper(project_id: UUID, db: Session = Depends(get_db),
        limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return call(db, paper_page, str(project_id), limit, offset)
