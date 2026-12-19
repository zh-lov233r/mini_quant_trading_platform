import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import { Button } from "@/components/workspace/Button";
import * as Dialog from 'radix-ui/dialog';
import {useEffect,useRef,useState,type ReactNode} from 'react';
import {useI18n} from '@/i18n/provider';
import {flowMessages} from '@/i18n/messages/workbench';
import styles from '@/styles/DiscussionDock.module.css';
export default function DiscussionDock({children,expanded,onExpandedChange}:{children:ReactNode;expanded:boolean;onExpandedChange:(open:boolean)=>void}) {
 const workspaceActive=useWorkspaceActive();
 const {locale}=useI18n(),m=flowMessages[locale];const ref=useRef<HTMLElement>(null),trigger=useRef<HTMLButtonElement>(null),[wide,setWide]=useState(false),initialized=useRef(false);const callback=useRef(onExpandedChange);callback.current=onExpandedChange;
 useEffect(()=>{const parent=ref.current?.parentElement;if(!parent)return;const observer=new ResizeObserver(([entry])=>{if(entry.contentRect.width===0)return;const next=entry.contentRect.width>=1200;setWide(next);if(!initialized.current){initialized.current=true;if(!next)callback.current(false);}});observer.observe(parent);return()=>observer.disconnect();},[]);
 return <aside ref={ref} className={styles.dock} data-dock={wide?'wide':'drawer'} data-open={expanded&&workspaceActive}>
 {wide?<><Button type="submit" variant="secondary" className={styles.trigger} aria-label={expanded?m.close:m.discussion} aria-expanded={expanded} onClick={()=>onExpandedChange(!expanded)}>{expanded?m.close:'AI'}</Button><div hidden={!expanded} className={styles.body}>{children}</div></>:<Dialog.Root open={expanded&&workspaceActive} onOpenChange={onExpandedChange}><Dialog.Trigger ref={trigger} className={styles.trigger}>{m.discussion}</Dialog.Trigger><Dialog.Portal><Dialog.Overlay className={styles.overlay}/><Dialog.Content className={styles.drawer} aria-describedby={undefined} onCloseAutoFocus={event=>{event.preventDefault();trigger.current?.focus();}}><header className={styles.header}><Dialog.Title>{m.discussion}</Dialog.Title><Dialog.Close className={styles.trigger} aria-label={m.close}>×</Dialog.Close></header><div className={styles.body}>{children}</div></Dialog.Content></Dialog.Portal></Dialog.Root>}
 </aside>;
}
