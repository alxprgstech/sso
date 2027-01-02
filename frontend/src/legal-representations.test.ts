import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { ViteDevServer } from "vite";
import { legalRepresentations } from "../legal-representations.ts";

async function listen(server: Server): Promise<string> {
  await new Promise<void>(resolve => server.listen(0,"127.0.0.1",resolve));
  const address=server.address();
  assert.ok(address&&typeof address!=="string");
  return `http://127.0.0.1:${address.port}`;
}
async function close(server: Server) {
  await new Promise<void>((resolve,reject)=>server.close(error=>error?reject(error):resolve()));
}

test("legal preview middleware delegates SPA, preserves exact JSON/HEAD/304 and forwards no credentials", async()=>{
  const seen: {url?:string;method?:string;cookie?:string;authorization?:string;etag?:string|string[];accept?:string}[]=[];
  const upstream=createServer((req,res)=>{
    seen.push({url:req.url,method:req.method,cookie:req.headers.cookie,authorization:req.headers.authorization,
      etag:req.headers["if-none-match"],accept:req.headers.accept});
    if(req.url?.includes("spa")){
      res.setHeader("x-accel-redirect","/index.html");
      res.end();return;
    }
    if(req.url?.includes("redirect")){
      res.statusCode=302;res.setHeader("Location","/not-followed");res.end();return;
    }
    res.setHeader("Content-Type","application/json");
    res.setHeader("ETag",'"synthetic"');
    res.setHeader("Cache-Control","public, max-age=60");
    res.setHeader("X-Content-Type-Options","nosniff");
    res.setHeader("Set-Cookie","must-not-forward=synthetic");
    if(req.headers["if-none-match"]==='"synthetic"'){
      res.statusCode=304;res.end();return;
    }
    const body='{"ok":true}';
    res.setHeader("Content-Length",Buffer.byteLength(body));
    res.end(req.method==="HEAD"?undefined:body);
  });
  const upstreamUrl=await listen(upstream);
  const plugin=legalRepresentations(upstreamUrl);
  const install=plugin.configureServer;
  assert.ok(typeof install==="function");
  let middleware!: (req:IncomingMessage,res:ServerResponse,next:()=>void)=>Promise<void>;
  await install.call(undefined as never,{
    middlewares:{use(handler:typeof middleware){middleware=handler;}},
  } as unknown as ViteDevServer);
  const proxy=createServer((req,res)=>{void middleware(req,res,()=>res.end("spa:"+req.headers.accept));});
  const base=await listen(proxy);
  try{
    const html=await fetch(base+"/terms",{headers:{Accept:"text/html"}});
    assert.equal(await html.text(),"spa:text/html");assert.equal(html.headers.get("Vary"),"Accept");
    assert.equal(seen.length,0);
    const maxAccept="text/html,"+"x".repeat(8182);
    const maxHtml=await fetch(base+"/terms",{headers:{Accept:maxAccept}});
    assert.equal(await maxHtml.text(),"spa:"+maxAccept);
    assert.equal(seen.length,0);
    const post=await fetch(base+"/privacy",{method:"POST",body:"no-forward",headers:{Accept:"application/json"}});
    await post.text();assert.equal(seen.length,0);
    const headers={Accept:"application/json",Cookie:"synthetic=secret",Authorization:"Bearer synthetic"};
    const json=await fetch(base+"/privacy?format=json",{headers});
    assert.deepEqual(await json.json(),{ok:true});
    assert.equal(json.headers.get("X-Content-Type-Options"),"nosniff");
    assert.equal(json.headers.get("Set-Cookie"),null);
    assert.deepEqual(seen[0],{url:"/privacy?format=json",method:"GET",cookie:undefined,authorization:undefined,etag:undefined,accept:"application/json"});
    const oversized=await fetch(base+"/privacy",{headers:{Accept:maxAccept+"x"}});
    assert.deepEqual(await oversized.json(),{ok:true});
    assert.equal(seen[seen.length - 1]?.accept,maxAccept+"x");
    const head=await fetch(base+"/cookies?format=json",{method:"HEAD",headers});
    assert.equal(head.headers.get("Content-Length"),"11");assert.equal(await head.text(),"");
    const cached=await fetch(base+"/data-consent",{headers:{...headers,"If-None-Match":'"synthetic"'}});
    assert.equal(cached.status,304);assert.equal(cached.headers.get("ETag"),'"synthetic"');
    const chosenSpa=await fetch(base+"/terms?format=spa",{headers});
    assert.equal(await chosenSpa.text(),"spa:text/html");
    const rejectedRedirect=await fetch(base+"/privacy?format=redirect",{headers});
    assert.equal(rejectedRedirect.status,502);
    assert.equal(rejectedRedirect.headers.get("Cache-Control"),"no-store");
    assert.ok(!seen.some(request=>request.url==="/not-followed"));
  }finally{await close(proxy);await close(upstream);}
});
