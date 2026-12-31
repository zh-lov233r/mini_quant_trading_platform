import {readPreference,writePreference} from "./workspace/preferences";
import { WorkspaceDialog } from "./workspace/WorkspaceDialog";
import { useResearchDestination, WorkspaceTabBar } from "./workspace/WorkspaceTabs";
import { useWorkspaceTab } from "./workspace/WorkspaceTabContext";
import {ResearchAppearanceContext,researchAppearance} from './research/ResearchAppearance';

import { Button, buttonClassName } from "@/components/workspace/Button";
import * as Dialog from "radix-ui/dialog";
import Link from "@/components/workspace/WorkspaceLink";
import { useWorkspaceRouter as useRouter } from "@/components/workspace/WorkspaceTabContext";
import { Fragment, useEffect, useState } from "react";
import type { CSSProperties, ReactNode } from "react";

import { useI18n } from "@/i18n/provider";

import styles from "./AppShell.module.css";
import CompactPageHeader from "./CompactPageHeader";
import {
  clampSidebarWidth,
  isWorkspaceRouteActive,
  parseStoredSidebarCollapsed,
  parseStoredSidebarWidth,
  serializeSidebarCollapsed,
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_STORAGE_KEY,
  SIDEBAR_WIDTH_STORAGE_KEY,
  WORKSPACE_NAV_ITEMS,
  type WorkspaceNavKey,
} from "./workspace/workspaceLayout";

interface AppShellProps {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
  children: ReactNode;
  appearance?: "research";
  contentMode?: "workspace" | "wide" | "reading" | "conversation";
  navigation?: ReactNode;
}

interface PageActionLinkProps {
  href: string;
  children: ReactNode;
  primary?: boolean;
}

function cx(...values: Array<string | false | null | undefined>): string {
  return values.filter(Boolean).join(" ");
}

export function FrontendBuild({ label }: { label: string }) {
  const id = typeof window === "undefined" ? undefined : window.__NEXT_DATA__?.buildId;
  if (!id) return null;
  return <small className={styles.frontendBuild} title={id}>
    {label} <code>{id === "development" ? id : id.slice(0, 8)}</code>
  </small>;
}

export function PageActionLink({
  href,
  children,
  primary = false,
}: PageActionLinkProps) {
  return (
    <Link
      href={href}
      className={buttonClassName(primary ? "primary" : "secondary")}
    >
      {children}
    </Link>
  );
}

const allKeys = WORKSPACE_NAV_ITEMS.map(item=>item.key);
const defaultNavigation = {order:allKeys,hidden:[] as WorkspaceNavKey[],pins:[] as WorkspaceNavKey[]};
type NavigationPrefs = typeof defaultNavigation;
function readNavigation(): NavigationPrefs {
  try {
    const value = JSON.parse(readPreference('quant.nav') || 'null');
    if (!value || ![value.order,value.hidden,value.pins].every(list=>Array.isArray(list) && list.every(key=>allKeys.includes(key)))) return defaultNavigation;
    return {...value,order:Array.from(new Set<WorkspaceNavKey>([...value.order,...allKeys]))};
  } catch {return defaultNavigation}
}

export default function AppShell({
  title,
  subtitle,
  actions,
  children,
  contentMode = "workspace",
  appearance,
  navigation,
}: AppShellProps) {
  const router = useRouter();
  const workspaceTab = useWorkspaceTab();
  const updateTitle = workspaceTab?.title;
  useEffect(() => { updateTitle?.(title); }, [updateTitle, title]);
  const sidebarId = workspaceTab ? `workspace-sidebar-${workspaceTab.id}` : "workspace-sidebar";
  const { locale, setLocale, messages } = useI18n();
  const isZh = locale === "zh-CN";
  const resume = useResearchDestination();
  const [customize,setCustomize]=useState(false);
  const [prefs,setPrefs]=useState<NavigationPrefs>(defaultNavigation);
  const [dockClosed,setDockClosed]=useState(false);
  const dockKey='quant.directory.'+(router.pathname.startsWith('/backtests')?'backtests':'research');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [sidebarWidth, setSidebarWidth] = useState(SIDEBAR_DEFAULT_WIDTH);
  const [sidebarResize, setSidebarResize] = useState<{ x: number; width: number } | null>(null);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  useEffect(() => {
    setPrefs(readNavigation());
    const phone=window.matchMedia('(max-width:767px)');
    const syncDock=()=>setDockClosed(phone.matches?readPreference(dockKey+'.phone')!=='open':readPreference(dockKey)==='closed');
    syncDock();
    phone.addEventListener('change',syncDock);
    const stored = parseStoredSidebarCollapsed(readPreference(SIDEBAR_STORAGE_KEY));
    setSidebarCollapsed(stored ?? window.innerWidth < 1280);
    const savedWidth=readPreference(dockKey+SIDEBAR_WIDTH_STORAGE_KEY);
    setSidebarWidth(savedWidth!==null?parseStoredSidebarWidth(savedWidth):260);
    return ()=>phone.removeEventListener('change',syncDock);
  }, [dockKey, workspaceTab?.active]);

  useEffect(() => {
    setMobileNavOpen(false);
  }, [router.asPath]);

  useEffect(() => {
    window.dispatchEvent(new Event("workspace-layout-change"));
  }, [sidebarCollapsed, sidebarWidth]);

  const saveSidebarWidth = (value: number) => {
    const width = clampSidebarWidth(value);
    setSidebarWidth(width);
    writePreference(dockKey+SIDEBAR_WIDTH_STORAGE_KEY, String(width));
  };

  const toggleSidebar = () => {
    setSidebarCollapsed((current) => {
      const next = !current;
      writePreference(SIDEBAR_STORAGE_KEY, serializeSidebarCollapsed(next));
      return next;
    });
  };

  const navLabels: Record<WorkspaceNavKey, string> = {
    home: isZh ? "工作首页" : "Home",
    dashboard: messages.nav.dashboard,
    signals: messages.nav.signals,
    strategies: messages.nav.strategies,
    stockBaskets: messages.nav.stockBaskets,
    backtests: messages.nav.backtests,
    backtestTasks: messages.nav.backtestTasks,
    research: messages.nav.research,
    knowledge: messages.nav.knowledge,
    eventRisk: messages.nav.eventRisk,
    paperTrading: isZh ? "模拟交易" : messages.nav.paperTrading,
  };

  const options = isZh?'自定义导航':'Customize navigation';
  const order = [...prefs.order].sort((a,b)=>Number(prefs.pins.includes(b))-Number(prefs.pins.includes(a)));
  function save(next:NavigationPrefs){setPrefs(next);writePreference('quant.nav',JSON.stringify(next))}
  function change(key:WorkspaceNavKey, field:'hidden'|'pins'){
    const values=prefs[field];
    save({...prefs,[field]:values.includes(key)?values.filter(k=>k!==key):[...values,key]});
  }
  function move(from:number,to:number){
    if (!order[from] || !order[to] || from===to || prefs.pins.includes(order[from])!==prefs.pins.includes(order[to]))return;
    const next=[...order];next.splice(to,0,...next.splice(from,1));save({...prefs,order:next});
  }
  const visible=order.filter(key=>!prefs.hidden.includes(key)).map(key=>WORKSPACE_NAV_ITEMS.find(item=>item.key===key)!);
  const navContent = (mobile = false) => (
    <nav className={mobile ? styles.mobileNav : styles.primaryNav} aria-label={isZh ? "主导航" : "Primary navigation"}>
      {visible.map((item, index) => {
        const active = isWorkspaceRouteActive(router.pathname, item.href);
        const label = navLabels[item.key];
        return (
          <Fragment key={item.href}>
          {index===3&&<span className={styles.navRule}/>}
          <Link href={item.key==="research"?resume:item.href} title={label} data-name={label} aria-label={label} aria-current={active ? "page" : undefined} className={cx(styles.navLink, active && styles.navLinkActive)} onClick={() => mobile && setMobileNavOpen(false)}>
            <NavIcon navKey={item.key} className={styles.navIcon} />
            <span className={styles.navLabel}>{label}</span>
          </Link>
          </Fragment>
        );
      })}
      <button type="button" className={styles.navLink} aria-label={options} title={options} data-name={options} onClick={()=>{setMobileNavOpen(false);setCustomize(true)}}>
        <svg className={styles.navIcon} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden><path d="M2 7h4m5 0h11M2 17h11m5 0h4"/><circle cx="8.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/></svg>
        <span className={styles.navLabel}>{options}</span>
      </button>
    </nav>
  );

  return (
      <ResearchAppearanceContext.Provider value={contentMode === "conversation" || appearance === "research"}><div className={cx(styles.shell, (contentMode === "conversation" || appearance === "research") && researchAppearance, contentMode === "conversation" && styles.conversationShell, sidebarCollapsed && styles.shellCollapsed, sidebarResize && styles.shellResizing, !!navigation && styles.withDock, !!navigation && dockClosed && styles.closedDock)} data-workspace-sidebar-collapsed={sidebarCollapsed} style={{ "--workspace-sidebar-expanded-width": `${sidebarWidth}px` } as CSSProperties}>
        <aside id={sidebarId} className={styles.sidebar}>
          <div className={styles.brandRow}>
            <Link href="/" className={styles.brand}>Quant</Link>
            <Button variant="secondary" type="button" className={cx(styles.iconButton, styles.collapseDesktop)} onClick={toggleSidebar} aria-expanded={!sidebarCollapsed} aria-label={sidebarCollapsed ? (isZh ? "展开导航" : "Expand navigation") : (isZh ? "收起导航" : "Collapse navigation")}>
              <ChevronIcon direction={sidebarCollapsed ? "right" : "left"} />
            </Button>
          </div>
          <div className={styles.sidebarContent}>{navContent()}</div>
          <div className={styles.sidebarSpacer} />
          <div className={styles.sidebarFooter}>
            <div className={styles.localeSwitch} aria-label={messages.common.language}>
              <Button variant="secondary" type="button" className={cx(styles.localeButton, styles.localeChoiceButton, locale === "zh-CN" && styles.localeButtonActive)} onClick={() => setLocale("zh-CN")}>中<span className={styles.localeLongLabel}>文</span></Button>
              <Button variant="secondary" type="button" className={cx(styles.localeButton, styles.localeChoiceButton, locale === "en-US" && styles.localeButtonActive)} onClick={() => setLocale("en-US")}>EN</Button>
              <Button variant="secondary"
                type="button"
                className={cx(styles.localeButton, styles.localeButtonActive, styles.localeToggleButton)}
                onClick={() => setLocale(isZh ? "en-US" : "zh-CN")}
                aria-label={isZh ? "切换到 English" : "Switch to Chinese"}
                title={isZh ? "切换到 English" : "Switch to Chinese"}
              >
                {isZh ? "中" : "EN"}
              </Button>
            </div>
          </div>
        </aside>
        <WorkspaceDialog open={customize} onOpenChange={setCustomize} title={options} footer={<>
          {customize && <FrontendBuild label={messages.common.frontendBuild} />}
          <Button onClick={()=>save(defaultNavigation)}>{isZh?'恢复默认布局':'Restore defaults'}</Button>
        </>}>
          {order.map((key,index)=><div key={key} className={styles.navChoice} draggable
            onDragStart={e=>e.dataTransfer.setData('text/plain',String(index))}
            onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();move(Number(e.dataTransfer.getData('text/plain')),index)}}>
            <label><input type="checkbox" checked={!prefs.hidden.includes(key)} onChange={()=>change(key,'hidden')}/> {navLabels[key]}</label>
            <Button variant="ghost" aria-pressed={prefs.pins.includes(key)} onClick={()=>change(key,'pins')}>{prefs.pins.includes(key)?(isZh?'取消固定':'Unpin'):(isZh?'固定':'Pin')}</Button>
            <Button variant="ghost" aria-label={isZh?'上移':'Move up'} onClick={()=>move(index,index-1)}>↑</Button>
            <Button variant="ghost" aria-label={isZh?'下移':'Move down'} onClick={()=>move(index,index+1)}>↓</Button>
          </div>)}
        </WorkspaceDialog>
        {navigation && <>
          <button className={styles.dockToggle} type="button" aria-expanded={!dockClosed} aria-controls={'directory-'+sidebarId}
            aria-label={dockClosed?(isZh?'展开二级导航':'Expand directory'):(isZh?'收起二级导航':'Collapse directory')}
            onClick={()=>{writePreference(dockKey+(window.innerWidth<768?'.phone':''),dockClosed?'open':'closed');setDockClosed(!dockClosed)}}>
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden>
              <rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/><path d={dockClosed?'m13 9 3 3-3 3':'m16 9-3 3 3 3'}/>
            </svg>
          </button>
          <aside id={'directory-'+sidebarId} className={styles.dock} aria-hidden={dockClosed}>
            <div className={styles.dockClip}>
              <strong>{router.pathname.startsWith('/backtests')?(isZh?'回测目录':'Backtests'):(isZh?'项目与课题':'Research')}</strong>
              <div>{navigation}</div>
            </div>
          <div
            role="separator"
            tabIndex={0}
            aria-label={isZh ? "调整导航宽度" : "Resize navigation"}
            aria-orientation="vertical"
            aria-controls={"directory-"+sidebarId}
            aria-valuemin={SIDEBAR_DEFAULT_WIDTH}
            aria-valuemax={SIDEBAR_MAX_WIDTH}
            aria-valuenow={sidebarWidth}
            aria-valuetext={isZh ? `${sidebarWidth} 像素` : `${sidebarWidth} pixels`}
            title={isZh ? "拖动或用左右键调整宽度，双击恢复默认" : "Drag or use arrow keys to resize; double-click to reset"}
            className={styles.sidebarResizeHandle}
            onPointerDown={(event) => {
              if (event.button !== 0) return;
              event.preventDefault();
              event.currentTarget.focus();
              event.currentTarget.setPointerCapture(event.pointerId);
              setSidebarResize({ x: event.clientX, width: sidebarWidth });
            }}
            onPointerMove={(event) => {
              if (sidebarResize) setSidebarWidth(clampSidebarWidth(sidebarResize.width + event.clientX - sidebarResize.x));
            }}
            onLostPointerCapture={() => {
              setSidebarResize(null);
              saveSidebarWidth(sidebarWidth);
            }}
            onDoubleClick={() => saveSidebarWidth(260)}
            onKeyDown={(event) => {
              let width;
              if (event.key === "ArrowLeft") width = sidebarWidth - 8;
              else if (event.key === "ArrowRight") width = sidebarWidth + 8;
              else if (event.key === "Home") width = 260;
              else if (event.key === "End") width = SIDEBAR_MAX_WIDTH;
              else return;
              event.preventDefault();
              saveSidebarWidth(width);
            }}
          />
        </aside></>}

        <main className={styles.main}>
          <div className={styles.mobileTopbar}>
            <Dialog.Root open={mobileNavOpen && (workspaceTab?.active ?? true)} onOpenChange={setMobileNavOpen}>
              <Dialog.Trigger asChild><Button variant="secondary" type="button" className={styles.mobileMenuButton} aria-label={isZh ? "打开导航" : "Open navigation"}><MenuIcon /></Button></Dialog.Trigger>
              <Dialog.Portal>
                <Dialog.Overlay className={styles.dialogOverlay} />
                <Dialog.Content className={cx(styles.dialogContent, styles.navDialogContent, (contentMode === "conversation" || appearance === "research") && researchAppearance)}>
                  <div className={styles.dialogHeader}>
                    <Dialog.Title className={styles.dialogTitle}>{messages.common.appName}</Dialog.Title>
                    <Dialog.Close asChild><Button variant="secondary" type="button" className={styles.iconButton} aria-label={isZh ? "关闭导航" : "Close navigation"}>×</Button></Dialog.Close>
                  </div>
                  {navContent(true)}
                </Dialog.Content>
              </Dialog.Portal>
            </Dialog.Root>
            <Link href="/" className={styles.mobileBrand}>{messages.common.appName}</Link>
            <div className={cx(styles.localeSwitch, styles.mobileLocaleSwitch)} aria-label={messages.common.language}>
              <Button variant="secondary" type="button" className={cx(styles.localeButton, locale === "zh-CN" && styles.localeButtonActive)} onClick={() => setLocale("zh-CN")}>中</Button>
              <Button variant="secondary" type="button" className={cx(styles.localeButton, locale === "en-US" && styles.localeButtonActive)} onClick={() => setLocale("en-US")}>EN</Button>
            </div>
          </div>

          <div className={styles.tabRow}><WorkspaceTabBar /></div>
          <CompactPageHeader
            title={title}
            subtitle={subtitle}
            actions={actions}
          />

          <div className={styles.contentGrid}>
            <div className={cx(styles.content, contentMode === "reading" && styles.contentReading)}>{children}</div>
          </div>
        </main>
      </div></ResearchAppearanceContext.Provider>
  );
}

function NavIcon({ navKey, className }: { navKey: WorkspaceNavKey; className?: string }) {
  const common = { className, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true };
  if (navKey === "home") return <svg {...common}><path d="M3 10 12 3l9 7v11h-7v-7h-4v7H3z"/></svg>;
  if (navKey === "dashboard") return <svg {...common}><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /></svg>;
  if (navKey === "strategies") return <svg {...common}><path d="m12 3 9 5-9 5-9-5 9-5Z" /><path d="m3 12 9 5 9-5" /><path d="m3 16 9 5 9-5" /></svg>;
  if (navKey === "stockBaskets") return <svg {...common}><path d="M4 8h16l-1.5 12h-13L4 8Z" /><path d="m8 8 4-5 4 5" /><path d="M9 12v4M15 12v4" /></svg>;
  if (navKey === "backtests") return <svg {...common}><path d="M4 19V5" /><path d="M4 19h16" /><path d="m7 15 4-4 3 2 5-7" /></svg>;
  if (navKey === "backtestTasks") return <svg {...common}><path d="M5 5h14v14H5z" /><path d="M8 9h8M8 13h5M8 17h7" /></svg>;
  if (navKey === "knowledge") return <svg {...common}><path d="M3 4h7l2 2 2-2h7v16h-7l-2 2-2-2H3z"/><path d="M12 6v16M6 9h3M15 9h3M6 13h3M15 13h3"/></svg>;
  if (navKey === "eventRisk") return <svg {...common}><path d="m12 3 9 17H3L12 3Z"/><path d="M12 9v5M12 17h.01"/></svg>;
  if (navKey === "research") return <svg {...common}><path d="M9 3h6" /><path d="M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3" /><path d="M8 15h8" /></svg>;
  return <svg {...common}><path d="M3 7h18v12H3z" /><path d="M16 11h5v4h-5a2 2 0 0 1 0-4Z" /><path d="M5 7V5h13v2" /></svg>;
}

function ChevronIcon({ direction }: { direction: "left" | "right" }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d={direction === "left" ? "m15 18-6-6 6-6" : "m9 18 6-6-6-6"} /></svg>;
}

function MenuIcon() {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>;
}
