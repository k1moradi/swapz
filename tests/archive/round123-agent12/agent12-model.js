// SPDX-License-Identifier: GPL-2.0-only
// Isolated synthetic model; no imports, I/O, device access or runtime flags.
const scenarios=[["mild-cold",8,10,20,48,32,16,0],["sustained-cold",16,15,20,48,32,16,10],["severe-mixed",32,25,35,32,24,12,25],["refault-heavy-tmpfs",16,75,20,48,32,16,10],["incompressible",16,15,90,48,32,16,10],["memory-saturation",32,25,35,8,8,12,25],["io-gc-saturation",32,25,35,32,8,4,75]];
const modes=["ordinary","zswap-only","swapz-only","coordinated"];
function simulate([name,arrivals,hotPercent,incompressiblePercent,poolCap,queueCap,blockBudget,gcPercent],mode){
 const z=mode==="zswap-only"||mode==="coordinated",s=mode==="swapz-only"||mode==="coordinated";
 let resident=[],queue=[],disk=[],latencies=[],cpu=0,saved=0,w=0,r=0,gcw=0,gcr=0,debt=0,peak=0,refault=0,diskRefault=0,refused=0,groups=[0,0],blockedReads=0,offered=0,opaqueCount=0,commits=0,ramHits=0,pressureMiss=0;
 const B=4096;
 function enqueue(p,fromZ,t){
  if(queue.length>=queueCap)return false;
  let opaque=mode==="coordinated"&&fromZ&&p.length<=3568&&p.id%5!==0;
  let length=s?(opaque?p.length:p.length===B?B:Math.max(512,p.length-256)):B;
  queue.push({...p,fromZ,opaque,length,queued:t});peak=Math.max(peak,queue.length);
  if(fromZ&&!opaque)cpu+=4;if(s&&!opaque)cpu+=10;if(opaque){saved+=14;cpu+=1;}
  return true;
 }
 for(let t=0;t<12;t++){
  let blocks=blockBudget;
  for(let j=0;j<disk.length;){let p=disk[j];if(p.hot&&p.committed<t){if(!blocks){blockedReads++;j++;continue;}blocks--;r+=B;diskRefault++;refault++;if(s)cpu+=4;disk.splice(j,1);}else j++;}
  for(let j=0;j<resident.length;){let p=resident[j];if(p.hot&&p.arrived<t){refault++;ramHits++;cpu+=4;resident.splice(j,1);}else j++;}
  if(t<8)for(let a=0;a<arrivals;a++){let id=t*arrivals+a;offered++;let p={id,group:id%2,hot:id*37%100<hotPercent,length:id*61%100<incompressiblePercent?B:id%3===0?1024:2048,arrived:t};
   if(z)cpu+=8;
   if(z&&p.length<B){
    if(resident.length>=poolCap){let j=resident.findIndex(x=>!x.hot&&x.arrived<t);if(j>=0&&enqueue(resident[j],true,t))resident.splice(j,1);}
    if(resident.length<poolCap){resident.push(p);continue;}
   }
   if(!enqueue(p,false,t)){refused++;}
  }
  if(z){let target=Math.floor(poolCap/2);while(resident.length>target){let j=resident.findIndex(x=>!x.hot&&x.arrived<t);if(j<0||!enqueue(resident[j],true,t))break;resident.splice(j,1);}}
  while(queue.length&&blocks){let batch=[],length=0;while(queue.length&&length+queue[0].length<=B){let p=queue.shift();batch.push(p);length+=p.length;}blocks--;w+=B;if(s)debt+=gcPercent;for(let p of batch){p.committed=t;disk.push(p);latencies.push((t-p.queued+1)*1000);groups[p.group]++;commits++;if(p.opaque)opaqueCount++;}}
  let moved=Math.min(Math.floor(debt/100),Math.floor(blocks/2));debt-=moved*100;gcr+=moved*B;gcw+=moved*B;
  if(queue.length)pressureMiss++;
 }
 let residentBytes=resident.reduce((a,p)=>a+p.length+64,0),staging=queueCap*B,workspace=(z?8192:0)+(s?8192:0),metadata=s?disk.length*20:0,opaqueMeta=disk.filter(p=>p.opaque).length*96;
 let net=(resident.length+disk.length)*B-residentBytes-staging-workspace-metadata-opaqueMeta;
 latencies.sort((a,b)=>a-b);let q=p=>latencies.length?latencies[Math.ceil(p*latencies.length)-1]:null;
 if(offered!==refused+resident.length+queue.length+disk.length+refault)throw Error("conservation");
 if(peak>queueCap||resident.length>poolCap)throw Error("capacity");
 return [name,mode,offered,net,cpu,saved,w,r,gcr,gcw,q(.95),q(.99),refault,diskRefault,debt*B/100,peak,refused,queue.length,groups[0],groups[1],resident.length,disk.length,commits,opaqueCount,blockedReads,pressureMiss,ramHits];
}
const columns=["scenario","mode","offered","net_ram_bytes","cpu_units","avoided_codec_units","write_bytes","read_bytes","gc_read_bytes","gc_write_bytes","p95_us","p99_us","refaults","disk_refaults","gc_debt_bytes_equiv","queue_peak","refused","pending","group0_disk_commits","group1_disk_commits","resident_zswap","disk_live","disk_commits","opaque_commits","blocked_read_attempts","pending_write_ticks","ram_refaults"];
const rows=scenarios.flatMap(s=>modes.map(m=>simulate(s,m)));
console.log(JSON.stringify({columns,rows},null,2));
