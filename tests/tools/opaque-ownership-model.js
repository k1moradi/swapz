// Rootless, deterministic offline contract model. No actual codec, kernel, or I/O.
function runOpaqueModel() {
  "use strict";
  const PAGE=4096, MAX=3568, CREDITS=2, READERS=2;
  const PROFILE="mock-repeat-v1/no-dictionary/pool-1";
  const identity={boot:1,target:1,table:1,type:1,slot:7,incarnation:1,store:1,entry:1,logical:7};
  const same=(a,b)=>Object.keys(identity).every(k=>a[k]===b[k]);
  const equal=(a,b)=>a.length===b.length&&a.every((v,i)=>v===b[i]);
  // Real CRC32C arithmetic over synthetic bytes; plaintext digest is a deliberately
  // noncryptographic independent model oracle, NOT SHA256 or a real codec.
  function crc(bytes){let c=0xffffffff;for(const b of bytes){c^=b;for(let i=0;i<8;i++)c=(c>>>1)^((c&1)?0x82f63b78:0);}return (c^0xffffffff)>>>0;}
  function digest(bytes){let h=2166136261;for(const b of bytes)h=Math.imul(h^b,16777619);return h>>>0;}
  const original=Array.from({length:PAGE},(_,i)=>[12,93,51,7][i%4]);
  const payload=[12,93,51,7];
  let assertions=0, current="", cases=[];
  function check(v,why){assertions++;if(!v)throw Error(`FIRST_ERROR scenario=${current} invariant=${why}`);}
  function machine(){
    let source=true, key={...identity}, route=null, mapping=null, tx=null, closed=false, closing=false, freed=false;
    let ack=0, op=0, nextGeneration=0, decoderOpen=true, lastError=null;
    const extents=Array.from({length:CREDITS},()=>({state:"free",pins:0,bytes:[],generation:0,crc:0}));
    const readers=Array(READERS).fill(null);
    const available=()=>extents.findIndex(e=>e.state==="free");
    const reclaim=()=>{for(const e of extents)if(e.state==="retired"&&!e.pins){e.state="free";e.bytes=[];}};
    const fail=(e)=>{lastError??=e;return e;};
    const originalDigest=digest(original);
    function inv(){
      check(route===mapping,"atomic_route_map");
      check(source||route!==null||freed,"last_authoritative_owner");
      check(ack<=1,"once_only_ack");
      check(!freed||(!source&&route===null),"free_is_native_disposition");
      check(!closed||(freed&&!tx&&readers.every(r=>!r)&&extents.every(e=>e.state==="free")),"close_drained");
      check(extents.every((e,i)=>e.pins===readers.filter(r=>r&&r.index===i).length),"reader_pin_accounting");
      check(extents.every(e=>e.state!=="free"||(!e.pins&&e.bytes.length===0)),"no_reuse_pinned_extent");
      check(extents.filter(e=>e.state==="pending").length===(tx?1:0),"reservation_debt");
      if(route!==null){const e=extents[route];check(e.state==="live"&&e.generation>0,"live_mapping");}
      if(tx)check(extents[tx.index].state==="pending"&&(tx.gc||source),"pending_owner");
      check(decoderOpen||(!source&&route===null&&!tx&&readers.every(r=>!r)),"decoder_lifetime");
    }
    function reserve(options={}){
      const d={key:{...key},profile:PROFILE,bytes:payload.slice(),length:payload.length,logicalLength:PAGE,checksum:crc(payload),plainDigest:originalDigest,...options};
      if(closing||closed||freed||!source||tx||route!==null)return fail("EBUSY");
      if(!same(d.key,key))return fail("ESTALE");
      if(!decoderOpen||d.profile!==PROFILE)return fail("EOPNOTSUPP");
      if(d.length<1||d.length>MAX||d.length!==d.bytes.length||d.logicalLength!==PAGE)return fail("EMSGSIZE");
      if(d.checksum!==crc(d.bytes)||d.plainDigest!==originalDigest)return fail("EBADMSG");
      if(d.oom)return fail("ENOMEM");
      const index=available();if(index<0||d.noSpace)return fail("ENOSPC");
      const e=extents[index];e.state="pending";e.bytes=d.bytes.slice();e.crc=d.checksum;e.generation=++nextGeneration;
      tx={index,token:++op,key:{...key},issued:false,cancel:false,gc:false,previous:null,receipt:false};
      return tx.token;
    }
    function issue(token){if(!tx||tx.token!==token||tx.issued||closing)return fail("ESTALE");tx.issued=true;return "OK";}
    function abort(error,quarantine){const e=extents[tx.index];e.state=quarantine?"quarantine":"retired";tx=null;reclaim();return fail(error);}
    function cancel(){if(!tx)return fail("ESTALE");if(tx.issued){tx.cancel=true;return "PENDING";}return abort("ECANCELED",false);}
    function complete(token,{status=0,bytes=PAGE,ordered=true,uncertain=false}={}){
      if(!tx||tx.token!==token||!tx.issued||tx.receipt)return fail("ESTALE");
      if(status||bytes!==PAGE||!ordered||uncertain)return abort(status||"EIO",true);
      if(tx.cancel||closing)return abort("ECANCELED",false);
      tx.receipt=true;return "OK";
    }
    function publish(token,{torn=false,scope=key}={}){
      if(!tx||tx.token!==token||!tx.receipt)return fail("ESTALE");
      if(tx.cancel||closing)return abort("ECANCELED",false);
      if(torn||!same(scope,tx.key)||!same(key,tx.key)||route!==tx.previous)return abort(torn?"EUCLEAN":"ESTALE",false);
      const old=route, e=extents[tx.index];e.state="live";
      // This is ONE modeled transition, not a proof of cross-kernel atomicity.
      route=mapping=tx.index;
      if(tx.gc){extents[old].state="retired";}else{ack++;source=false;}
      tx=null;reclaim();return "OK";
    }
    function beginRead({ordinary=false,scope=key}={}){
      if(freed||!same(scope,key))return fail("ESTALE");
      if(route===null)return source?"SOURCE":"ERROR";
      if(ordinary)return fail("EOPNOTSUPP");
      const id=readers.findIndex(r=>r===null);if(id<0)return fail("EAGAIN");
      const e=extents[route];e.pins++;readers[id]={index:route,generation:e.generation,key:{...key}};return id;
    }
    function read(id,fault="none"){
      const r=readers[id],out={uptodate:false,bytes:[]};
      if(!r)return out;
      const e=extents[r.index], bytes=e.bytes.slice();
      if(fault==="crc")bytes[0]^=1;
      if(fault==="short"||fault==="lower-error"||fault==="codec"||fault==="framing"||!decoderOpen||crc(bytes)!==e.crc||bytes.length!==4)return out;
      let scratch=Array.from({length:PAGE},(_,i)=>bytes[i%4]);
      if(fault==="decode-short")scratch.pop();
      if(fault==="digest")scratch[0]^=1;
      if(scratch.length!==PAGE||digest(scratch)!==originalDigest||!same(r.key,key)||e.generation!==r.generation)return out;
      out.uptodate=true;out.bytes=scratch;return out;
    }
    function put(id){const r=readers[id];if(!r)return fail("ESTALE");extents[r.index].pins--;readers[id]=null;reclaim();return "OK";}
    function gc(){
      if(tx||closing||route===null)return fail("EBUSY");
      const index=available();if(index<0)return fail("ENOSPC");
      const old=extents[route];if(crc(old.bytes)!==old.crc)return fail("EBADMSG");
      const e=extents[index];e.state="pending";e.bytes=old.bytes.slice();e.crc=old.crc;e.generation=++nextGeneration;
      tx={index,token:++op,key:{...key},issued:false,cancel:false,gc:true,previous:route,receipt:false};return tx.token;
    }
    function dispose(proven){if(!proven||tx||readers.some(Boolean))return fail("EBUSY");if(route!==null)extents[route].state="retired";route=mapping=null;source=false;freed=true;reclaim();return "OK";}
    function reuse(){if(!freed||tx||readers.some(Boolean)||closing||!decoderOpen)return fail("EBUSY");key={...key,incarnation:key.incarnation+1,store:key.store+1,entry:key.entry+1};source=true;freed=false;ack=0;return "OK";}
    function beginClose(){closing=true;if(tx)cancel();return "OK";}
    function retireDecoder(){if(source||route!==null||tx||readers.some(Boolean))return fail("EBUSY");decoderOpen=false;return "OK";}
    function finishClose(){if(!closing||!freed||tx||readers.some(Boolean)||extents.some(e=>e.state!=="free"))return fail("EBUSY");closed=true;decoderOpen=false;return "OK";}
    return {inv,reserve,issue,cancel,complete,publish,beginRead,read,put,gc,dispose,reuse,beginClose,retireDecoder,finishClose,
      state:()=>({source,route,mapping,ack,tx:tx&&{...tx},extents:extents.map(e=>({...e,bytes:e.bytes.slice()})),key:{...key},lastError,closed})};
  }
  function test(name,fn){current=name;const before=assertions;const m=machine();m.inv();fn(m);m.inv();cases.push({name,assertions:assertions-before,status:"PASS"});}
  function expect(m,method,args,result){const actual=m[method](...args);check(actual===result,method+"_result");m.inv();}
  function start(m){const t=m.reserve();check(Number.isInteger(t),"reserve_token");m.inv();expect(m,"issue",[t],"OK");return t;}
  function commit(m){const t=start(m);expect(m,"complete",[t],"OK");expect(m,"publish",[t],"OK");return t;}
  function goodRead(m,r){const out=m.read(r);check(out.uptodate&&equal(out.bytes,original),"byte_exact_page");m.inv();}
  function retained(m){check(m.state().source&&m.state().route===null&&m.state().ack===0,"source_retained");m.inv();}
  test("crc_known_vector",()=>check(crc([49,50,51,52,53,54,55,56,57])===0xe3069283,"crc32c_vector"));
  for(const [name,opts,err] of [
    ["unknown_codec",{profile:"unknown"},"EOPNOTSUPP"],["wrong_version",{profile:"mock-repeat-v2/no-dictionary/pool-1"},"EOPNOTSUPP"],["wrong_dictionary",{profile:"mock-repeat-v1/dict-2/pool-1"},"EOPNOTSUPP"],["retired_pool",{profile:"mock-repeat-v1/no-dictionary/pool-2"},"EOPNOTSUPP"],
    ...[0,3569,4095,4096,4097].map(length=>[`size_${length}`,{length,bytes:Array(length).fill(1)},"EMSGSIZE"]),
    ["logical_length",{logicalLength:8192},"EMSGSIZE"],["crc_mismatch",{checksum:0},"EBADMSG"],["original_digest_mismatch",{plainDigest:0},"EBADMSG"],
    ["oom",{oom:true},"ENOMEM"],["enospc",{noSpace:true},"ENOSPC"],
    ...Object.keys(identity).map(k=>[`stale_${k}`,{key:{...identity,[k]:identity[k]+1}},"ESTALE"])
  ])test(name,m=>{expect(m,"reserve",[opts],err);retained(m);});
  test("max_boundary_admission",m=>{const bytes=Array(MAX).fill(9);const t=m.reserve({bytes,length:MAX,checksum:crc(bytes)});check(Number.isInteger(t),"max_admitted_structurally");expect(m,"cancel",[],"ECANCELED");retained(m);});
  test("immutable_payload_copy",m=>{const bytes=payload.slice();const t=m.reserve({bytes});bytes[0]^=1;expect(m,"issue",[t],"OK");expect(m,"complete",[t],"OK");expect(m,"publish",[t],"OK");const r=m.beginRead();goodRead(m,r);expect(m,"put",[r],"OK");});
  for(const [name,receipt,err] of [["short",{bytes:PAGE-1},"EIO"],["overlong",{bytes:PAGE+1},"EIO"],["lower_error",{status:"EIO"},"EIO"],["uncertain",{uncertain:true},"EIO"],["ordering_failure",{ordered:false},"EIO"]])
    test(name,m=>{const t=start(m);expect(m,"complete",[t,receipt],err);retained(m);check(m.state().extents.some(e=>e.state==="quarantine"),"quarantine");expect(m,"publish",[t],"ESTALE");check(m.state().lastError===err,"first_errno");});
  test("cancel_unissued",m=>{m.reserve();expect(m,"cancel",[],"ECANCELED");retained(m);});
  test("cancel_issued_then_success",m=>{const t=start(m);expect(m,"cancel",[],"PENDING");retained(m);expect(m,"complete",[t],"ECANCELED");retained(m);});
  test("cancel_after_receipt",m=>{const t=start(m);expect(m,"complete",[t],"OK");expect(m,"cancel",[],"PENDING");expect(m,"publish",[t],"ECANCELED");retained(m);});
  test("torn_publication",m=>{const t=start(m);expect(m,"complete",[t],"OK");expect(m,"publish",[t,{torn:true}],"EUCLEAN");retained(m);});
  test("stale_publication",m=>{const t=start(m);expect(m,"complete",[t],"OK");expect(m,"publish",[t,{scope:{...identity,incarnation:2}}],"ESTALE");retained(m);});
  test("duplicate_and_early_completion",m=>{const t=m.reserve();expect(m,"reserve",[],"EBUSY");expect(m,"complete",[t],"ESTALE");expect(m,"issue",[t],"OK");expect(m,"issue",[t],"ESTALE");expect(m,"publish",[t],"ESTALE");expect(m,"complete",[t],"OK");expect(m,"complete",[t],"ESTALE");expect(m,"publish",[t],"OK");expect(m,"publish",[t],"ESTALE");check(m.state().ack===1,"ack_once");});
  test("read_during_write",m=>{const t=start(m);expect(m,"beginRead",[],"SOURCE");expect(m,"complete",[t],"OK");expect(m,"beginRead",[],"SOURCE");expect(m,"publish",[t],"OK");expect(m,"beginRead",[{ordinary:true}],"EOPNOTSUPP");const r=m.beginRead();goodRead(m,r);expect(m,"put",[r],"OK");});
  for(const fault of ["short","lower-error","crc","codec","framing","decode-short","digest"])test("read_"+fault,m=>{commit(m);const r=m.beginRead();const out=m.read(r,fault);check(!out.uptodate&&out.bytes.length===0,"no_partial_uptodate");goodRead(m,r);expect(m,"put",[r],"OK");});
  for(const order of ["reader-before-gc","reader-after-issue","reader-after-receipt","reader-after-publish"])test(order,m=>{commit(m);let r;if(order==="reader-before-gc")r=m.beginRead();const t=m.gc();check(Number.isInteger(t),"gc_token");expect(m,"issue",[t],"OK");if(order==="reader-after-issue")r=m.beginRead();expect(m,"complete",[t],"OK");if(order==="reader-after-receipt")r=m.beginRead();expect(m,"publish",[t],"OK");if(order==="reader-after-publish")r=m.beginRead();goodRead(m,r);const r2=m.beginRead();goodRead(m,r2);expect(m,"beginRead",[],"EAGAIN");expect(m,"dispose",[true],"EBUSY");expect(m,"retireDecoder",[],"EBUSY");if(order!=="reader-after-publish")expect(m,"gc",[],"ENOSPC");expect(m,"put",[r],"OK");expect(m,"put",[r2],"OK");expect(m,"dispose",[true],"OK");});
  test("gc_uncertain_old_mapping_survives",m=>{commit(m);const old=m.state().route;const t=m.gc();expect(m,"issue",[t],"OK");expect(m,"complete",[t,{uncertain:true}],"EIO");check(m.state().route===old,"old_mapping_preserved");const r=m.beginRead();goodRead(m,r);expect(m,"put",[r],"OK");});
  test("slot_reuse_late_completion",m=>{const old=commit(m);const r=m.beginRead();expect(m,"dispose",[true],"EBUSY");expect(m,"reuse",[],"EBUSY");expect(m,"put",[r],"OK");expect(m,"dispose",[false],"EBUSY");expect(m,"dispose",[true],"OK");expect(m,"reuse",[],"OK");expect(m,"reserve",[{key:identity}],"ESTALE");const t=start(m);expect(m,"complete",[old],"ESTALE");expect(m,"complete",[t],"OK");expect(m,"publish",[t],"OK");});
  test("swapoff_pending",m=>{const t=start(m);expect(m,"beginClose",[],"OK");expect(m,"finishClose",[],"EBUSY");expect(m,"complete",[t],"ECANCELED");expect(m,"finishClose",[],"EBUSY");expect(m,"reserve",[],"EBUSY");expect(m,"dispose",[true],"OK");expect(m,"finishClose",[],"OK");});
  test("teardown_reader",m=>{commit(m);const r=m.beginRead();expect(m,"beginClose",[],"OK");expect(m,"finishClose",[],"EBUSY");goodRead(m,r);expect(m,"put",[r],"OK");expect(m,"dispose",[true],"OK");expect(m,"retireDecoder",[],"OK");expect(m,"finishClose",[],"OK");});
  test("uncertain_teardown_refusal",m=>{const t=start(m);expect(m,"complete",[t,{uncertain:true}],"EIO");expect(m,"beginClose",[],"OK");expect(m,"dispose",[true],"OK");expect(m,"finishClose",[],"EBUSY");});
  return {status:"PASS_MODEL_ONLY",case_count:cases.length,assertions,cases};
}
console.log(JSON.stringify(runOpaqueModel(), null, 2));
