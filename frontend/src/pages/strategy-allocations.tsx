import surface from "./strategy-allocations.module.css";
import { useEffect } from "react";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";

import { useI18n } from "@/i18n/provider";

export default function StrategyAllocationsRedirectPage() {
  const router = useRouter();
  const { locale } = useI18n();

  useEffect(() => {
    router.replace("/paper-trading#allocations");
  }, [router]);

  return (
    <p className={surface.surface1}>
      {locale === "zh-CN"
        ? "正在跳转到 Paper Trading 工作台..."
        : "Redirecting to the Paper Trading workspace..."}
    </p>
  );
}
