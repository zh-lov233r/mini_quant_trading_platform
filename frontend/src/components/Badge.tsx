import type { HTMLAttributes, ReactNode } from "react";
import styles from "./Badge.module.css";
export type BadgeTone = "neutral" | "info" | "success" | "warning" | "danger";
interface BadgeProps extends HTMLAttributes<HTMLSpanElement> { children: ReactNode; tone?: BadgeTone }
export default function Badge({ children, tone = "neutral", className = "", ...props }: BadgeProps) {
  return <span {...props} className={`${styles.badge} ${styles[tone]} ${className}`}>{children}</span>;
}
