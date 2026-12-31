"""Interpret the published SRLab decisions, bound to the original report and ledger."""
from pathlib import Path
import json
import re

BASE = "transition-stop-capital/20261221-2239"


def lab_screenings(root, lab):
    def read(path):
        return json.loads((root / path).read_text(encoding="utf-8-sig"))

    def cite(path, text):
        lines = (root / path).read_text(encoding="utf-8-sig").splitlines()
        for i, line in enumerate(lines, 1):
            if text in line:
                return f"{path}#L{i}"
        raise ValueError(f"Review changed source: {path} ({text})")

    selection = read("selection.json")
    selected = set(selection["selected"])
    ranked = set(selection["ranking"])
    if not selected <= ranked or len(ranked) != len(selection["ranking"]):
        raise ValueError("Invalid SRLab shortlist")
    frozen = {}
    for stage, flag in (("A", "eligible"), ("B", "pass_all"), ("C", "pass_all")):
        path = f"{BASE}/audit/frozen_{stage}.json"
        report = read(path)
        for test in report["tests"]:
            identity = test["id"]
            if identity in frozen or type(test[flag]) is not bool:
                raise ValueError(identity)
            frozen[identity] = (test["hash"], test[flag], path, report["rule"])
    controls_path = f"{BASE}/audit/frozen_D.json"
    controls = read(controls_path)["controls"]
    local = "t70-local-01/findings.md"
    retain = {}
    for line in (root / local).read_text(encoding="utf-8-sig").splitlines():
        match = re.search(r"保留 T(\d+) 的 (.+?)。", line)
        if match:
            for risk, cap in re.findall(r"([\d.]+)%/(\d+)%", match[2]):
                name = f"R{match[1]}r{round(float(risk)*100)}p{cap}"
                retain[name] = cite(local, match[0])
    if not retain:
        raise ValueError("Missing T70 shortlist")
    baseline = cite(local, "保持 T70 + D0 原值作为对照")
    cross = cite(local, "两档成本下均无一超过 B")
    fixed = cite(local, "下一步固定候选")
    stress = cite(local, "1%/25% 收益最高")
    atr = cite("atr-t70-01/report.md", "建议保留 D0")
    stability = cite("t70-stability-01/report.md", "保留 ATR14、半宽 0.50、强度 70 作为研究基线")
    seen_train, seen_local = set(), set()

    def classify(item):
        # Earlier frozen gates take precedence over a later citation of the same ledger.
        for origin in item["origins"]:
            batch, name, path = (origin[k] for k in ("batch", "name", "path"))
            run = Path(path).stem
            if batch == "transition":
                if run in frozen:
                    digest, passed, ref, rule = frozen.pop(run)
                    if item["ledger"] != digest:
                        raise ValueError(f"Frozen ledger mismatch: {run}")
                    return ("keep" if passed else "reject", f"{name} · {rule} · " +
                            ("通过预设筛选" if passed else "未通过该阶段预设筛选"), ref)
                if name in controls:
                    return "baseline", f"{name} · 冻结阶段 D 仅保留对照组", controls_path
            if batch == "SR r12":
                if run.startswith("train_"):
                    seen_train.add(name)
                if name not in ranked or (not run.startswith("train_") and name not in selected):
                    raise ValueError(f"Unexpected SR r12 candidate: {name}")
                if name == "L10P15S50":
                    return "baseline", "E · 原始对照", "selection.json"
                return ("keep" if name in selected else "missed",
                        f"{name} · 2018–2022 夏普排序，{len(ranked)} 选 {len(selected)}（含对照）", "selection.json")
        for origin in reversed(item["origins"]):
            batch, name = origin["batch"], origin["name"]
            if batch == "t70-local-01":
                seen_local.add(name)
                if name == "B":
                    return "baseline", "T70 + D0 原值对照", baseline
                if name in retain:
                    return "keep", f"{name} · 保留用于向前验证", retain[name]
                if name == "R70r100p25":
                    return "baseline", "仅作为资金压力对照", stress
                if name.startswith("X"):
                    return "missed", "8 个交叉组在连续期两档成本下均未超过 B", cross
                return "missed", "本轮固定候选名单未入围，未判为永久无效", fixed
            if batch == "t70-stability-01":
                if name in ("B", "A14"):
                    return "baseline", "ATR14 基线或一致性复核", stability
                return "missed", "相邻参数敏感性比较，本轮保留原基线", stability
            if batch == "atr-t70-01":
                return ("keep" if name == "D0" else "missed", "连续期两档成本比较，建议保留 D0", atr)
            if batch == "merger":
                return "review", "公司行动结算诊断，无策略筛选结论", origin["path"]
            if batch.startswith("freq02") or batch == "next01":
                sub = batch.split("-")[0]
                ref = f"{BASE}/{sub}/结果.md"
                if name in ("F000", "F1r1"):
                    return "baseline", f"{name} · 原始入场及止损对照", ref
                return "review", "仅提供对照指标，无逐项淘汰决定", ref
        raise ValueError(item["origins"])

    result = {}
    for key, item in lab.items():
        decision, reason, evidence = classify(item)
        if item["metrics"].get("delisting_zero_write_off") and decision != "reject":
            decision, reason = "review", "退市归零记录待核实"
        result[key] = {"decision": decision, "reason": reason, "source": "srlab", "evidence": evidence}
    if frozen or seen_train != ranked or not retain.keys() <= seen_local:
        raise ValueError("Unmatched SRLab screening evidence")
    return result
