import * as Popover from 'radix-ui/popover';
import {useEffect,useState,type ReactNode} from 'react';
import {useWorkspaceActive} from './WorkspaceTabContext';
import {WorkspaceDialog} from './WorkspaceDialog';
import {Button} from './Button';
import styles from './WorkspacePicker.module.css';

/** The same list uses a keyboard-accessible popover or the existing mobile dialog. */
export default function WorkspacePicker({label,open,onOpenChange,children}:{label:string;open:boolean;onOpenChange:(open:boolean)=>void;children:ReactNode}) {
 const active=useWorkspaceActive(),[mobile,setMobile]=useState(false);
 useEffect(()=>{const media=matchMedia('(max-width:767px)');const update=()=>setMobile(media.matches);update();media.addEventListener('change',update);return()=>media.removeEventListener('change',update);},[]);
 useEffect(()=>{if(!active)onOpenChange(false);},[active,onOpenChange]);
 if(mobile)return <WorkspaceDialog title={label} triggerLabel={label} open={open&&active} onOpenChange={onOpenChange} size='summary'>{children}</WorkspaceDialog>;
 return <Popover.Root open={open&&active} onOpenChange={onOpenChange}><Popover.Trigger asChild><Button aria-label={label}>{label}</Button></Popover.Trigger><Popover.Portal><Popover.Content className={styles.content} sideOffset={6} align='end' aria-label={label}>{children}</Popover.Content></Popover.Portal></Popover.Root>;
}
