const C='ulplan-89',F=['./','index.html','manifest.json','icon-192.png','icon-512.png','amtlich.json','hindernis.json','https://cdnjs.cloudflare.com/ajax/libs/PapaParse/5.4.1/papaparse.min.js','https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.js','https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.css'];
self.addEventListener('install',e=>{self.skipWaiting();e.waitUntil(caches.open(C).then(c=>c.addAll(F)))});
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==C&&k!=='karte').map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
// Nur App-Dateien und Bibliotheken. Karten und Wind laufen direkt. Bei schwachem Netz nach 4 s aus dem Speicher.
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);
// Gespeicherte Flugkarte: aktuelles Bild aus dem Netz, sonst nach 3 s oder ohne Netz das gespeicherte
if((u.hostname=='nwy-tiles-api.prod.newaydata.com'||u.hostname=='sgx.geodatenzentrum.de')&&e.request.mode=='no-cors'){const da=()=>caches.open('karte').then(c=>c.match(e.request.url)),n=fetch(e.request);
e.respondWith(Promise.race([n,new Promise(ok=>setTimeout(ok,3000)).then(da).then(r=>r||n)]).catch(async()=>(await da())||Response.error()));return}
if(e.request.method!='GET'||(u.origin!=location.origin&&u.hostname!='cdnjs.cloudflare.com'))return;
const alt=()=>caches.match(e.request,{ignoreSearch:true});
let fertig;e.waitUntil(new Promise(ok=>fertig=ok));
const netz=fetch(e.request,{cache:'no-cache'}).then(r=>{if(r.ok){const k=r.clone();caches.open(C).then(c=>c.put(e.request,k)).catch(()=>{}).then(fertig)}else fertig();return r},x=>{fertig();throw x});
e.respondWith(Promise.race([netz,new Promise(ok=>setTimeout(ok,4000)).then(alt).then(r=>r||netz)]).catch(async()=>(await alt())||Response.error()))});
