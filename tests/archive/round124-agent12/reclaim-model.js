// SPDX-License-Identifier: GPL-2.0-only
// Standalone offline model; no imports, device API, runtime policy or I/O.
"use strict";
const P=4096;
const scenarios=[
 ["mild-cold",8,10,20,48,32,16,128,163840],
 ["sustained-cold",16,15,20,48,32,16,96,163840],
 ["severe-mixed",32,25,35,32,24,12,64,131072],
 ["refault-heavy-tmpfs",16,75,20,48,32,16,96,163840],
 ["incompressible",16,15,90,48,32,16,96,163840],
 ["memory-saturation",32,25,35,8,8,12,64,49152],
 ["io-gc-saturation",32,25,35,32,8,4,24,98304]];
const modes=["ordinary","zswap-only","swapz-only","coordinated-always","coordinated-aware"];
const costs=[["nominal",96,8192,1,4,10,4],["low-overhead",48,4096,1,2,6,4],["high-overhead",192,32768,4,12,20,4],["4KiB",96,8192,1,4,10,1],["8KiB",96,8192,1,4,10,2]];
function run(sc,mode,cost,horizon){
 const [name,arrivals,hotPct,incPct,poolCap,queueCap,ioCap,storageCap,ramCap]=sc;
 const [costName,descriptorCost,decoderCost,copyCPU,decodeCPU,encodeCPU,maxExtent]=cost;
 const z=mode==="zswap-only"||mode.startsWith("coordinated"),s=mode==="swapz-only"||mode.startsWith("coordinated"),co=mode.startsWith("coordinated"),aware=mode==="coordinated-aware";
 const pages=Array.from({length:8*arrivals},(_,id)=>{
  const tmpfs=id%3!==0,arrival=Math.floor(id/arrivals),hot=(id*37+13)%100<hotPct;
  return {id,g:id%2,arrival,tmpfs,excluded:tmpfs&&id%17===0?"noswap":tmpfs&&id%19===0?"locked":id%23===0?"pinned":null,recent:(id*37+23)%100<hotPct,readAt:hot?arrival+2+id%4:null,len:(id*61+7)%100<incPct?P:[768,1536,2560][id%3],codec:id%5!==0,state:"future",source:0,job:null,extent:null,decision:null,read:null,release:null,attempted:false};
 });
 const queues=[[],[]],flight=[],extents=[],lat=[],readLat=[],groups=[0,0],extentCounts={1:0,2:0,4:0};
 const maps=s?pages.length*20:0,workspace=(z?8192:0)+(s?8192:0),gcMemory=s?P:0;
 // Unknown or unaffordable fixed optional costs refuse before reservation. Ordinary swapz fallback remains.
 const optionalAvailable=co&&maps+workspace+gcMemory+decoderCost+2*P<=ramCap;
 const decoder=optionalAvailable?decoderCost:0;
 let cursor=0,admitCursor=0,gate=false,good=0,bad=0,gateChanges=0,cpu=0,saved=0,w=0,r=0,gr=0,gw=0,wreq=0,rreq=0,greq=0,opaque=0,declines=0,retries=0,memRefusals=0,blockedReads=0,stall=0,checks=0,peakExtra=0,peakTotal=0,peakPinned=0,peakQueue=0,peakDebt=0,peakStorage=0,peakRelease=0;
 const assert=(ok,msg)=>{checks++;if(!ok)throw Error(name+"/"+mode+"/"+costName+": "+msg);};
 const jobs=()=>queues.flat().concat(flight.flatMap(e=>e.jobs));
 const blocksUsed=()=>extents.reduce((a,e)=>a+e.blocks,0)+flight.reduce((a,e)=>a+e.blocks,0);
 const debt=()=>extents.filter(e=>e.records.size&&e.dead).reduce((a,e)=>a+e.dead,0);
 function memory(){
  let source=0,full=0,compressed=0,entries=0,staging=0,queueDescriptors=0,pinned=0,opaqueDescriptors=0,image=0;
  for(const p of pages){source+=p.source;if(p.source===P)full+=P;else if(p.source){compressed+=p.source-64;entries+=64;}if(p.state==="disk"&&p.extent.records.get(p.id).opaque)opaqueDescriptors+=descriptorCost;}
  for(const j of jobs()){staging+=j.copy;queueDescriptors+=64;pinned+=j.p.source;if(j.opaque)opaqueDescriptors+=descriptorCost;}
  for(const e of flight)image+=e.blocks*P;
  const extra=staging+queueDescriptors+opaqueDescriptors+image+maps+workspace+decoder+gcMemory;
  return {source,full,compressed,entries,staging,queueDescriptors,pinned,opaqueDescriptors,image,maps,workspace,decoder,gcMemory,extra,total:source+extra};
 }
 function observe(){
  const m=memory();peakExtra=Math.max(peakExtra,m.extra);peakTotal=Math.max(peakTotal,m.total);peakPinned=Math.max(peakPinned,m.pinned);peakQueue=Math.max(peakQueue,jobs().length);peakDebt=Math.max(peakDebt,debt());peakStorage=Math.max(peakStorage,blocksUsed());peakRelease=Math.max(peakRelease,pages.filter(p=>p.state!=="future").length*P-m.total);
  assert(m.source===m.full+m.compressed+m.entries,"source accounting");
  assert(m.pinned<=m.source,"pins not extra memory");
  assert(m.extra<=ramCap,"overhead cap");assert(jobs().length<=queueCap,"credit cap");assert(blocksUsed()<=storageCap,"storage cap");
  assert(pages.filter(p=>p.source>0&&p.source<P).length<=poolCap,"pool cap");
  for(const p of pages){assert((p.state==="disk")===!!p.extent,"extent identity");assert(p.state!=="disk"||p.source===0,"release at commit");assert(!["queued","flight"].includes(p.state)||p.source>0,"pending source retained");}
 }
 function decide(p,t){if(p.decision===null){p.decision=t;groups[p.g]++;lat.push((t-p.arrival+1)*1000);}}
 function finishRead(p,t){p.state="refault";p.source=P;p.read=t;readLat.push((t-p.readAt+1)*1000);decide(p,t);}
 function admit(p,t){
  if(jobs().length>=queueCap||jobs().filter(j=>j.p.g===p.g).length>=Math.ceil(queueCap/2)){retries++;return false;}
  const fromZ=p.state==="compressed",eligible=co&&fromZ&&p.codec&&p.len<=3568;
  const choose=eligible&&optionalAvailable&&(!aware||(gate&&!p.recent&&p.len+descriptorCost<P));
  for(const op of choose?[true,false]:[false]){
   const len=s?(op?p.len:p.len===P?P:Math.max(512,p.len-256)):P,copy=s?len:fromZ?P:0;
   if(memory().extra+copy+64+(op?descriptorCost:0)+P>ramCap){memRefusals++;if(op)declines++;continue;}
   if(op&&blocksUsed()>=storageCap-2){declines++;continue;}
   if(eligible&&!op)declines++;
   if(op){opaque++;saved+=decodeCPU+encodeCPU;cpu+=copyCPU;}else{if(fromZ)cpu+=decodeCPU;if(s)cpu+=encodeCPU;}
   const j={p,len,copy,opaque:op};p.state="queued";p.job=j;queues[p.g].push(j);observe();return true;
  }
  retries++;return false;
 }
 function pack(b,t){
  const order=[],indices=[0,0];let next=cursor;
  while(order.length<16){let g=next;if(indices[g]>=queues[g].length)g=1-g;if(indices[g]>=queues[g].length)break;order.push(queues[g][indices[g]++]);next=1-g;}
  let best=null;
  for(const size of s?[1,2,4]:[1]){
   if(size>maxExtent||size>b||size>storageCap-blocksUsed()||memory().extra+size*P>ramCap)continue;
   let bytes=0,count=0;for(const j of order){if(bytes+j.len>size*P||(!s&&count===1))break;bytes+=j.len;count++;}
   if(count&&(!best||count*best.blocks>best.jobs.length*size||count*best.blocks===best.jobs.length*size&&count>best.jobs.length))best={blocks:size,jobs:order.slice(0,count),complete:t+1};
  }
  if(best)for(const j of best.jobs){assert(queues[j.p.g].shift()===j,"per-group FIFO");j.p.state="flight";cursor=1-j.p.g;}
  return best;
 }
 for(let t=0;t<horizon;t++){
  let b=ioCap;
  for(let i=flight.length-1;i>=0;i--){const e=flight[i];if(e.complete>t)continue;flight.splice(i,1);const records=new Map();const out={blocks:e.blocks,records,dead:0};extents.push(out);for(const j of e.jobs){const p=j.p;assert(p.source>0,"commit source");records.set(p.id,{len:j.len,opaque:j.opaque});p.extent=out;p.state="disk";p.source=0;p.job=null;p.release=t;decide(p,t);}observe();}
  for(const p of pages)if(p.arrival===t){p.state=p.excluded?"excluded":"full";p.source=P;if(p.excluded)decide(p,t);}
  for(const p of pages){
   if(p.readAt===null||p.readAt>t||p.read!==null)continue;
   if(p.state==="flight"){blockedReads++;continue;}
   if(p.state==="disk"){const e=p.extent;if(e.blocks>b){blockedReads++;continue;}b-=e.blocks;r+=e.blocks*P;rreq++;if(s)cpu+=decodeCPU;const rec=e.records.get(p.id);e.records.delete(p.id);e.dead+=rec.len;p.extent=null;if(!e.records.size)extents.splice(extents.indexOf(e),1);finishRead(p,t);}
   else if(p.state==="queued"){const q=queues[p.g];assert(q.includes(p.job),"cancel queued");q.splice(q.indexOf(p.job),1);p.job=null;if(p.source<P)cpu+=decodeCPU;finishRead(p,t);}
   else if(p.state==="compressed"){cpu+=decodeCPU;finishRead(p,t);}
   else if(p.state==="full"||p.state==="excluded")finishRead(p,t);
  }
  const healthy=pages.some(p=>p.state==="full"&&!p.excluded)&&jobs().length<Math.max(1,queueCap/2)&&debt()<2*P&&blocksUsed()<storageCap-2;
  if(healthy){good++;bad=0;}else{bad++;good=0;}
  if(aware&&!gate&&good>=2){gate=true;gateChanges++;}
  if(aware&&gate&&(bad>=2||jobs().length>=queueCap-1)){gate=false;gateChanges++;}
  for(let k=0;k<2;k++){
   const g=(admitCursor+k)%2;
   for(const p of pages){
    if(p.g!==g||p.state!=="full"||p.excluded)continue;
    if(z&&!p.attempted){p.attempted=true;cpu+=8;if(p.len<P&&pages.filter(x=>x.source>0&&x.source<P).length<poolCap){p.source=p.len+64;p.state="compressed";p.release=t;decide(p,t);continue;}}
    admit(p,t);
   }
   if(z){const retained=pages.filter(p=>p.state==="compressed"&&p.g===g);let excess=Math.max(0,retained.length-Math.floor(poolCap/4));for(const p of retained){if(!excess)break;if(p.arrival>=t||p.recent)continue;if(admit(p,t))excess--;}}
  }
  admitCursor=1-admitCursor;
  while(b){const e=pack(b,t);if(!e)break;b-=e.blocks;w+=e.blocks*P;wreq++;extentCounts[e.blocks]++;flight.push(e);observe();}
  // Residual-only GC. Copy-on-write extent shrink, original remains until modeled successful completion.
  // No synchronous optional-credit GC. One extent at a time, no segment victim optimizer.
  if(s)for(const e of [...extents]){
   if(!e.dead||!e.records.size)continue;
   const bytes=[...e.records.values()].reduce((a,rec)=>a+rec.len,0),n=[1,2,4].find(x=>bytes<=x*P);
   if(n>=e.blocks||e.blocks+n>b||blocksUsed()+n>storageCap||memory().extra+n*P>ramCap)continue;
   b-=e.blocks+n;gr+=e.blocks*P;gw+=n*P;greq+=2;peakStorage=Math.max(peakStorage,blocksUsed()+n);peakExtra=Math.max(peakExtra,memory().extra+n*P);peakTotal=Math.max(peakTotal,memory().total+n*P);e.blocks=n;e.dead=0;
  }
  if(pages.some(p=>p.state==="full"&&!p.excluded)||jobs().length)stall++;
  observe();
 }
 const m=memory(),completedIDs=pages.filter(p=>p.decision!==null).map(p=>p.id),readIDs=pages.filter(p=>p.read!==null).map(p=>p.id),unresolved=pages.filter(p=>["full","queued","flight"].includes(p.state)).map(p=>p.id),missingReads=pages.filter(p=>p.readAt!==null&&p.read===null).map(p=>p.id),outstanding=pages.filter(p=>p.decision===null).map(p=>p.id);
 const eligible=pages.filter(p=>!p.excluded).length,offeredReads=pages.filter(p=>p.readAt!==null).length,net=pages.length*P-m.total;
 const released=pages.filter(p=>p.release!==null).length,logical=(released+readIDs.length)*P;
 const pct=(a,p)=>a.length?a.slice().sort((x,y)=>x-y)[Math.ceil(a.length*p)-1]:null;
 assert(completedIDs.length+outstanding.length===pages.length,"decisions");assert(readIDs.length+missingReads.length===offeredReads,"reads");assert(pages.every(p=>p.state!=="future"),"offered");assert(pages.filter(p=>p.excluded).every(p=>["excluded","refault"].includes(p.state)),"native exclusion");assert(net<=pages.length*P,"net bound");
 return {scenario:name,mode,cost:costName,horizon,offered:pages.length,eligible,excluded:pages.length-eligible,offeredReads,completed:completedIDs.length,reads:readIDs.length,complete:!unresolved.length&&!missingReads.length&&!outstanding.length,completedIDs,readIDs,unresolved,missingReads,outstanding,netRAM:net,useful:pages.filter(p=>["disk","compressed"].includes(p.state)).length,released,ram:m,peakExtra,peakTotal,peakPinned,peakQueue,peakDebt,peakStorage,peakRelease,foregroundWrite:w,foregroundRead:r,gcRead:gr,gcWrite:gw,writeReq:wreq,readReq:rreq,gcReq:greq,debt:debt(),amplification:logical?(w+r+gr+gw)/logical:null,cpu,saved,opaqueOffers:opaque,declines,retries,memRefusals,blockedReads,stall,optionalAvailable,optionalGC:0,gateChanges,groupCompleted:groups,groupOffered:[Math.ceil(pages.length/2),Math.floor(pages.length/2)],p95:pct(lat,.95),p99:pct(lat,.99),readP95:pct(readLat,.95),readP99:pct(readLat,.99),extentCounts,checks};
}
function suite(){
 const rows=scenarios.flatMap(sc=>costs.flatMap(c=>modes.map(m=>run(sc,m,c,48))));
 const short=scenarios.flatMap(sc=>modes.map(m=>run(sc,m,costs[0],16)));
 const matches=[];
 for(const sc of scenarios)for(const c of costs){const group=rows.filter(r=>r.scenario===sc[0]&&r.cost===c[0]);const baseline=group[1];for(const r of group){const matched=r.complete&&baseline.complete&&JSON.stringify(r.completedIDs)===JSON.stringify(baseline.completedIDs)&&JSON.stringify(r.readIDs)===JSON.stringify(baseline.readIDs);matches.push({scenario:sc[0],cost:c[0],mode:r.mode,matched,netDelta:matched?r.netRAM-baseline.netRAM:null,ioDelta:matched?r.foregroundWrite+r.foregroundRead+r.gcRead+r.gcWrite-baseline.foregroundWrite-baseline.foregroundRead-baseline.gcRead-baseline.gcWrite:null,cpuDelta:matched?r.cpu-baseline.cpu:null});}}
 return {scenarios,costs,rows,short,matches};
}
console.log(JSON.stringify(suite()));
