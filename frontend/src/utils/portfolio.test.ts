import { describe, expect, it } from "vitest";
import { curvePoints, firstFillDifference, initialPortfolio, memberCurve, performanceText, rollingComparisons, scalarFields } from "./portfolio";

describe("portfolio research", () => {
  it("uses only observations through the starting close to classify windows", () => {
    const rows=Array.from({length:66},(_,day)=>({day,date:"2024-"+day,linked:day<64?100:80,spy:day<64?100:200}));
    const result=rollingComparisons(rows,[],2,"range","2024");
    expect(result?.n).toBe(1);
    expect(result?.mean).toBeCloseTo(-.2);
    expect(result?.spy).toBe(1);
    expect(rollingComparisons(rows,[],2,"up","2024")).toBeNull();
    expect(rollingComparisons(rows,[],2,"normal","2024")?.n).toBe(1);
    expect(rollingComparisons(rows,[],2,"all","2025")).toBeNull();
  });

  it("does not join a window across missing comparison dates", () => {
    const a=[1,2,3,4,5].map(day=>({day,date:String(day),linked:day,spy:10,fills_hash:"a"}));
    const b=[a[0],a[2],{...a[3],fills_hash:"b"},a[4]];
    expect(firstFillDifference(a,b)).toBe("4");
    expect(rollingComparisons(a,b,2,"all","")?.n).toBe(1);
    expect(rollingComparisons(b,a,2,"all","")?.worst.start).toBe("3");
    expect(firstFillDifference(a,a)).toBe("");
    expect(firstFillDifference(a,[])).toBeNull();
  });
  it("keeps only scalar signal and risk settings available as overrides", () => {
    expect(scalarFields({ signal:{fast:{window:12}, values:[12,20]}, risk:{filter:false},
      universe:{symbols:["SPY"]}, execution:{frequency:"daily"} }))
      .toEqual({"signal.fast.window":12,"risk.filter":false});
    expect(initialPortfolio("zh-CN").members.map(m => m.key)).toEqual(["M01","M02"]);
  });

  it("normalizes linked returns to the first common day, even after a reset", () => {
    const series=(day:number,linked:number,spy:number)=>({day,linked,spy,date:String(day),equity:100});
    const primary=[series(1,100,200),series(2,120,210),series(3,150,231)];
    expect(curvePoints(primary,[series(2,50,210),series(3,45,231)])).toEqual([
      {date:"2",equity:1,spy:1,other:1},{date:"3",equity:1.25,spy:1.1,other:.9},
    ]);
    expect(curvePoints(primary,[series(4,90,230)])).toEqual([]);
    expect(curvePoints([series(2,0,210)],[])).toEqual([]);
  });

  it("distinguishes missing returns from zero and signed money", () => {
    expect(performanceText("annual",null)).toBe("—");
    expect(performanceText("annual",0)).toBe("0.00%");
    expect(performanceText("pnl",-.75)).toBe("-0.75");
  });

  it("links the combined member balances at annual account resets", () => {
    const rows=[
      {day:1,date:"2022-12-29",member:[20,80,50]},
      {day:2,date:"2022-12-30",member:[30,90,40]},
      {day:3,date:"2023-01-03",member:[20,80,50]},
      {day:4,date:"2023-01-04",member:[18,72,70]},
    ];
    expect([...memberCurve(rows,[0,1],true).values()]).toEqual([1,1.2,1.2,1.08]);
    expect(memberCurve(rows,[0],false).get("2023-01-04")).toBe(.9);
  });
});
