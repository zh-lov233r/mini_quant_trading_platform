import {useLayoutEffect,useRef} from 'react';
import type {TextareaHTMLAttributes} from 'react';

export default function ResearchTextarea(props:TextareaHTMLAttributes<HTMLTextAreaElement>){
 const ref=useRef<HTMLTextAreaElement>(null);
 useLayoutEffect(()=>{const node=ref.current;if(!node)return;node.style.height='auto';node.style.height=`${node.scrollHeight}px`;},[props.value]);
 return <textarea {...props} ref={ref} rows={3} onKeyDown={event=>{props.onKeyDown?.(event);if(!event.defaultPrevented&&!event.nativeEvent.isComposing&&event.keyCode!==229&&event.key==='Enter'&&(event.ctrlKey||event.metaKey)){event.preventDefault();event.currentTarget.form?.requestSubmit();}}}/>;
}
