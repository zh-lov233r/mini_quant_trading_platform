import { researchBrowser } from "./research-browser";
import type { PortfolioDetail, PortfolioPage, PortfolioPlan, PortfolioReview, PortfolioRun, PortfolioSection } from "@/types/portfolio";

const base = "/api/research/portfolios";
const path = (id: string) => base + "/" + encodeURIComponent(id);
export const portfolioRuns = () => researchBrowser<PortfolioRun[]>(base + "?limit=200");
export const portfolioDetail = (id: string) => researchBrowser<PortfolioDetail>(path(id));
export const reviewPortfolio = (plan: PortfolioPlan) => researchBrowser<PortfolioReview>(base + "/preview", {
  method: "POST", body: JSON.stringify(plan),
});
export const submitPortfolio = (plan: PortfolioPlan, review: string, key: string) =>
  researchBrowser<PortfolioRun>(base, { method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ plan, review }) });
export const cancelPortfolio = (id: string) => researchBrowser<PortfolioRun>(path(id) + "/cancel", { method: "POST" });
export const repeatPortfolio = (id: string, key: string, candidate?:number|"rolling") => researchBrowser<PortfolioRun>(path(id) + "/replay"+(candidate==="rolling"?"?rolling=true":candidate===undefined?"":"?candidate="+candidate), {
  method: "POST", headers: { "Idempotency-Key": key },
});
export function portfolioRows(id: string, section: PortfolioSection, params: Record<string, string>) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value) query.set(key, value);
  return researchBrowser<PortfolioPage>(path(id) + "/rows/" + section + "?" + query);
}
export async function portfolioCurve(id: string) {
  const first = await portfolioRows(id,"daily",{ limit: "1000" });
  const rows = [...first.items];
  while (rows.length < first.total) {
    const page = await portfolioRows(id,"daily",{ limit: "1000", offset: String(rows.length) });
    if (!page.items.length || page.total !== first.total) throw new Error("incomplete_daily_series");
    rows.push(...page.items);
  }
  return rows;
}
