export function safeHttpUrl(value:string):string|null{try{const u=new URL(value);return u.protocol==='https:'||u.protocol==='http:'?u.href:null;}catch{return null;}}
export function uid():string{return crypto.randomUUID();}
export function now():string{return new Date().toISOString();}
