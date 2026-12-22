from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.models.tables import StockBasket


DEFAULT_COMMON_STOCK_BASKET_NAME = "All Common Stock"
SYSTEM_BASKET_NAMES = {DEFAULT_COMMON_STOCK_BASKET_NAME, "All A Shares (Tushare)"}


def load_default_common_stock_symbols(db: Session) -> list[str]:
    rows = db.execute(
        select(StockBasket.symbols).where(StockBasket.name == DEFAULT_COMMON_STOCK_BASKET_NAME)
    ).first()
    if rows and rows[0]:
        return [str(symbol).strip().upper() for symbol in list(rows[0]) if str(symbol).strip()]
    return []
