import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
const script = fs.readFileSync(new URL("../server/web/static/loopback.js", import.meta.url), "utf8");
function open(href, storage = {}) {
  let result = href;
  vm.runInNewContext(script, { URL, location:{href,replace(url){result=url;}},
    history:{replaceState(a,b,url){ result=url; }},
    localStorage:{getItem(k){return storage[k];}, setItem(k,v){storage[k]=v;}} });
  return result;
}
test("old OBS links preserve port, faders and deck order",()=>{
  const url = "http://127.0.0.1:9180/output?mix=flx4&decks=3,1";
  assert.equal(open(url),url.replace("127.0.0.1","localhost"));
  for(const host of ["localhost","192.168.1.2","127.0.0.1.example.org"]){
    const other=url.replace("127.0.0.1",host);
    assert.equal(open(other),other);
  }
});
test("migrate only deck preferences and keep existing localhost settings",()=>{
  const next = open("http://127.0.0.1:8765/admin",{"blitzpulse.deckSlot1":"3","blitzpulse.deckSlot2":"2",other:"private"});
  assert.equal(next,"http://localhost:8765/admin#deckSlots=32");
  const storage={"blitzpulse.deckSlot2":"4"};
  assert.equal(open(next,storage),"http://localhost:8765/admin");
  assert.deepEqual(storage,{"blitzpulse.deckSlot1":"3","blitzpulse.deckSlot2":"4"});
});
