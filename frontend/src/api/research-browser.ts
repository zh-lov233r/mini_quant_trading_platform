import http from './client';
let session:Promise<{csrf_token:string}>|null=null;
export function browserSession() {
  if (!session) session=http<{csrf_token:string}>('/api/research/browser-session',{method:'POST',credentials:'include'}).catch(error=>{session=null;throw error;});
  return session;
}
export async function researchBrowser<T>(path:string,init:RequestInit={method:'GET'}):Promise<T> {
  const {csrf_token}=await browserSession();
  try {return await http<T>(path,{...init,credentials:'include',headers:{...(init.body instanceof FormData?{}:{'Content-Type':'application/json'}),...init.headers,'X-Research-CSRF':csrf_token}});}
  catch(error) {if(error instanceof Error && 'status' in error && error.status===401)session=null;throw error;}
}
