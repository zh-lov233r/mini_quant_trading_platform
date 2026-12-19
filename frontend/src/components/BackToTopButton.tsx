import surface from "./BackToTopButton.layout.module.css";
import { Button } from "@/components/workspace/Button";
import { useEffect, useState } from "react";

import { useI18n } from "@/i18n/provider";
import motion from "@/styles/Motion.module.css";

const VISIBILITY_THRESHOLD = 280;

export function scrollToPageTop() {
  window.scrollTo({ top: 0, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
}

export default function BackToTopButton() {
  const { messages } = useI18n();
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    function syncVisibility() {
      setVisible(window.scrollY > VISIBILITY_THRESHOLD);
    }

    syncVisibility();
    window.addEventListener("scroll", syncVisibility, { passive: true });

    return () => {
      window.removeEventListener("scroll", syncVisibility);
    };
  }, []);

  const label = messages.common.backToTop;

  return (
    <Button variant="secondary"
      type="button"
      aria-label={label}
      title={label}
      className={[`${motion.control} ${motion.backToTop}`, surface.inline1].join(" ")}
      data-visible={visible}
      tabIndex={visible ? 0 : -1}
      aria-hidden={!visible}
      onClick={scrollToPageTop}
      style={{ cursor: visible ? "pointer" : "default" }}
    >
      <svg
        viewBox="0 0 24 24"
        width="16"
        height="16"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M12 19V5" />
        <path d="m6 11 6-6 6 6" />
      </svg>
      <span>{label}</span>
    </Button>
  );
}
