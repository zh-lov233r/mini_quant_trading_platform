export interface StockBasketCreate {
  name: string;
  description?: string | null;
  symbols: string[];
  status?: string;
}

export interface StockBasketOut {
  id: string;
  name: string;
  description?: string | null;
  symbols: string[];
  status: string;
  symbol_count: number;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface BasketHistory {
  unresolved: string[];
  halted: string[];
  changes: {
    id: number;
    market: "US" | "CN";
    through_date: string;
    changed_at: string;
    trigger_source: string;
    added: string[];
    removed: string[];
    renames: { instrument_id: number; symbol: string; successor: string; effective: string; evidence: string }[];
  }[];
}
