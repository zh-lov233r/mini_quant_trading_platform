import { forwardRef } from "react";
import type { ButtonHTMLAttributes } from "react";
import styles from "./Button.module.css";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export function buttonClassName(variant: ButtonVariant = "secondary", size: "compact" | "form" = "compact") {
  return `${styles.button} ${styles[variant]} ${size === "form" ? styles.form : ""}`;
}
export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: "compact" | "form";
}
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "compact", className = "", type = "button", ...props }, ref,
) {
  return <button {...props} ref={ref} type={type} className={`${buttonClassName(variant, size)} ${className}`} />;
});
