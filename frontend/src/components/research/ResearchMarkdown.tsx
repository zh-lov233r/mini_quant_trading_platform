import {useState} from 'react';
import type {ComponentPropsWithoutRef} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type {Root,RootContent,Parent,Text} from 'mdast';
import {useI18n} from '@/i18n/provider';
import styles from './ResearchMarkdown.module.css';

const uuid='[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}';
export function researchLink(url:string,topicId?:string):string|null {
 const match=new RegExp(`^quant://(experiment|backtest|strategy|research|study|research-step)/(${uuid})(?:/(summary|signals|plan))?$`).exec(url);
 if(match){const [,kind,id,section]=match;
  if(kind==='study'||kind==='research-step')return topicId?`/research/${topicId}?tab=conclusion`:null;
  const prefix:Record<string,string>={experiment:'/research/experiments',backtest:'/backtests',strategy:'/strategies',research:'/research'};
  return `${prefix[kind]}/${id}${kind==='research'&&section==='plan'?'?tab=plan':''}`;
 }
 if(/^https?:\/\//i.test(url))return url;
 if(/^\/(?!\/)/.test(url)&&!/[\\\u0000-\u0020]/.test(url))return url;
 return null;
}
function bareEvidence(){return(tree:Root)=>{
 function visit(node:Root|RootContent){
  if(node.type==='link'||node.type==='linkReference'||!('children' in node))return;
  const parent=node as Parent;
  parent.children=parent.children.flatMap((child):RootContent[]=>{
   if(child.type!=='text')return [child];
   const result:RootContent[]=[];let offset=0;
   const pattern=/quant:\/\/[a-zA-Z0-9_.~/?#=&%+-]+/g;
   for(const match of child.value.matchAll(pattern)){const at=match.index!,url=match[0].replace(/[.!?]+$/,'');if(at>offset)result.push({type:'text',value:child.value.slice(offset,at)});result.push({type:'link',url,children:[{type:'text',value:url} as Text]});offset=at+url.length;}
   if(offset<child.value.length)result.push({type:'text',value:child.value.slice(offset)});return result;
  });parent.children.forEach(visit);
 }visit(tree);
};}
function CodeBlock({children,...props}:ComponentPropsWithoutRef<'pre'>){
 const {locale}=useI18n(),[copied,setCopied]=useState(false),[failed,setFailed]=useState(false);
 return <div className={styles.codeBlock}><button type='button' onClick={async e=>{const text=e.currentTarget.parentElement?.querySelector('pre')?.textContent||'';try{await navigator.clipboard.writeText(text);setCopied(true);setFailed(false);}catch{setFailed(true);}}}>{copied?(locale==='zh-CN'?'已复制':'Copied'):(locale==='zh-CN'?'复制代码':'Copy code')}</button>{failed&&<span role='status'>{locale==='zh-CN'?'复制失败，请选择代码手动复制':'Copy failed. Select the code to copy manually.'}</span>}<pre {...props}>{children}</pre></div>;
}
export default function ResearchMarkdown({text,topicId}:{text:string;topicId?:string}){
 return <div className={styles.markdown}><Markdown remarkPlugins={[remarkGfm,bareEvidence]} skipHtml
  urlTransform={url=>researchLink(url,topicId)||''}
  components={{
   a:({href,children})=>href?(href.startsWith('/')?<Link href={href}>{children}</Link>:<a href={href} target='_blank' rel='noopener noreferrer'>{children}</a>):<span>{children}</span>,
   img:({alt})=><span>{alt||''}</span>,
   h1:({children})=><h3>{children}</h3>,h2:({children})=><h3>{children}</h3>,
   table:({children})=><div className={styles.tableScroll} tabIndex={0}><table>{children}</table></div>,
   pre:({children})=><CodeBlock>{children}</CodeBlock>,
  }}>{text}</Markdown></div>;
}
