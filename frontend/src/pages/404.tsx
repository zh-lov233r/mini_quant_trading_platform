import Link from "@/components/workspace/WorkspaceLink";
import AppShell from "@/components/AppShell";
import { buttonClassName } from "@/components/workspace/Button";
import { useI18n } from "@/i18n/provider";
import styles from "@/styles/Terminal.module.css";

export default function NotFoundPage() {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  return <AppShell title={isZh ? "404 · 页面不存在" : "404 · Page not found"}>
    <section className={styles.state}><p>{isZh ? "这个地址不存在或已变更。请从导航选择页面，或返回研究首页。" : "This address is unavailable. Choose a page from the navigation or return to research."}</p>
      <Link className={buttonClassName("primary")} href="/research">{isZh ? "返回研究首页" : "Return to research"}</Link>
    </section>
  </AppShell>;
}
