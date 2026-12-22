import http from "@/api/client";
import type { BasketHistory, StockBasketCreate, StockBasketOut } from "@/types/stock-basket";

export function listStockBaskets(): Promise<StockBasketOut[]> {
  return http<StockBasketOut[]>("/api/stock-baskets", { method: "GET" });
}

export function createStockBasket(payload: StockBasketCreate): Promise<StockBasketOut> {
  return http<StockBasketOut>("/api/stock-baskets", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateStockBasket(id: string, payload: StockBasketCreate & { expected_updated_at: string }): Promise<StockBasketOut> {
  return http<StockBasketOut>(`/api/stock-baskets/${encodeURIComponent(id)}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function getBasketHistory(id: string): Promise<BasketHistory> {
  return http<BasketHistory>(`/api/stock-baskets/${encodeURIComponent(id)}/history`, { method: "GET" });
}
