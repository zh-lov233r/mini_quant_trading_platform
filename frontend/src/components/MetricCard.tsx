import { useWorkspaceActive } from "./workspace/WorkspaceTabContext";
import { useEffect,useState } from "react";
import { Button } from "@/components/workspace/Button";
import motion from "@/styles/Motion.module.css";
import * as Tooltip from "radix-ui/tooltip";

import styles from "./MetricCard.module.css";

interface MetricCardProps {
  label: string;
  value: string;
  hint: string;
  density?: "compact" | "comfortable";
}

export default function MetricCard({
  label,
  value,
  hint,
  density = "compact",
}: MetricCardProps) {
  const active=useWorkspaceActive();
  const [open,setOpen]=useState(false);
  useEffect(()=>{if(!active)setOpen(false);},[active]);
  return (
    <article className={styles.card}>
      <div className={density === "compact" ? styles.compact : styles.comfortable}>
        <div className={styles.labelRow}>
          <div className={styles.label}>{label}</div>
          {density === "compact" ? (
            <Tooltip.Root delayDuration={250} open={open && active} onOpenChange={setOpen}>
              <Tooltip.Trigger asChild><Button variant="secondary" type="button" className={styles.helpButton} aria-label={`${label}: ${hint}`}>?</Button></Tooltip.Trigger>
              <Tooltip.Portal><Tooltip.Content className={`workspace-tooltip ${motion.popover}`} sideOffset={7}>{hint}</Tooltip.Content></Tooltip.Portal>
            </Tooltip.Root>
          ) : null}
        </div>
        <div className={styles.value}>{value}</div>
        <p className={styles.hint}>{hint}</p>
      </div>
    </article>
  );
}
