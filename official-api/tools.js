'use strict';
const byId = id => document.getElementById(id);
const mode = byId('mode'), textMode = byId('text-mode'), light = byId('light');
const toast = message => { byId('toast').textContent = message; };
const epoch = () => Date.now()/1000;
const duration = seconds => seconds == null ? 'sin datos' : Math.ceil(seconds/60) + ' min';
const savedKey = 'transmichat.v2';
let prefs = {};
try { prefs = JSON.parse(localStorage.getItem(savedKey)) || {}; } catch {}
function save() {
  try { localStorage.setItem(savedKey, JSON.stringify(prefs)); toast('Guardado en este navegador.'); }
  catch { toast('El navegador bloqueó el almacenamiento.'); }
}
function applySettings() {
  document.documentElement.classList.toggle('light', light.checked);
  document.documentElement.classList.toggle('text', textMode.checked);
}
mode.value = prefs.mode || '30';
light.checked = !!prefs.light;
textMode.checked = !!prefs.text;
applySettings();
for (const el of [mode,light,textMode]) el.onchange = () => {
  applySettings();
  if (el === light) return;
  if (el === mode && !Number(mode.value)) { clearTimeout(timer); return; }
  if (el === textMode && !Number(mode.value)) { if(currentData) render(currentData); return; }
  refresh();
};
for (const nav of document.querySelectorAll('nav button')) {
  nav.setAttribute('aria-expanded','false');
  nav.onclick = () => {
    const show = nav.getAttribute('aria-expanded') !== 'true';
    for (const b of document.querySelectorAll('nav button')) {
      const visible = b === nav && show;
      b.setAttribute('aria-expanded',String(visible));
      byId(b.dataset.show).hidden = !visible;
      if (b.dataset.show === 'planner') planner.open = visible;
    }
  };
}
function restoreAvoid() {
  for (const select of document.querySelectorAll('[data-corridor]')) {
    const key = select.closest('.avoid-grid').id + select.dataset.corridor;
    select.value = prefs.avoid?.[key] || 'none';
    select.dispatchEvent(new Event('change'));
  }
}
restoreAvoid();
byId('save-settings').onclick = () => {
  Object.assign(prefs,{mode:mode.value, text:textMode.checked, light:light.checked});
  save();
};
byId('save-plan').onclick = () => {
  prefs.avoid = {};
  for (const select of document.querySelectorAll('[data-corridor]'))
    prefs.avoid[select.closest('.avoid-grid').id + select.dataset.corridor] = select.value;
  const dest = byId('destination').value.trim();
  if (stationChoice.has(dest)) prefs.destinations = [...new Set([dest,...(prefs.destinations||[])])].slice(0,15);
  prefs.walk = byId('walk').value;
  save(); showStars();
};
if (prefs.walk) byId('walk').value = prefs.walk;
function showStars() {
  const box = byId('stars');
  box.replaceChildren();
  for (const row of prefs.stars || []) {
    html(box,'button',row.code + ' · ' + row.name).onclick = () => {
      selectCode(row.code); requestedStop = row.stop; boardRoute = null; changeRoute();
    };
  }
  for (const name of prefs.destinations || []) {
    html(box,'button','Viajar a ' + name).onclick = () => {
      document.querySelector('[data-show=planner]').click();
      byId('destination').value = name;
    };
  }
}
showStars();
byId('star').onclick = () => {
  if (!currentData || !station.value || route.value === 'CORREDORES') return toast('Selecciona una ruta y una parada.');
  const row = {code:route.value, stop:station.value, name:station.selectedOptions[0].textContent};
  prefs.stars = [row,...(prefs.stars||[]).filter(s=>s.code!==row.code || s.stop!==row.stop)].slice(0,30);
  save(); showStars();
};
byId('forget').onclick = () => {
  try { localStorage.removeItem(savedKey); prefs={}; showStars(); restoreAvoid(); toast('Datos locales borrados.'); }
  catch { toast('No se pudo borrar.'); }
};
const toward = byId('toward'), mobile = byId('mobile');
let alarm;
function options(select, entries, title) {
  const value = select.value;
  select.replaceChildren(new Option(title,''));
  for (const [k,v] of entries) select.add(new Option(v,k));
  if (entries.has(value)) select.value = value;
}
function alarmChoices(vehicles) {
  options(toward,new Map(vehicles.filter(b=>b.destination).map(b=>[b.destination.stop_id,b.destination.name])), 'Cualquier destino');
  options(mobile,new Map(vehicles.filter(b=>!toward.value || toward.value===b.destination?.stop_id)
    .map(b=>[b.vehicle_id,'Bus '+b.vehicle_id])), 'Cualquier vehículo');
}
toward.onchange = () => alarmChoices([...plotted.values()]);
const registration = navigator.serviceWorker?.register('/sw.js').catch(()=>null);
byId('arm').onclick = async () => {
  if (!station.value || route.value==='CORREDORES') return toast('Selecciona una ruta y una parada.');
  alarm = {code:route.value, stop:station.value, toward:toward.value, bus:mobile.value, threshold:Number(byId('threshold').value)};
  byId('alarm-state').textContent = 'Aviso único activo · '+alarm.code+' · '+station.selectedOptions[0].textContent+
    ' · '+byId('threshold').selectedOptions[0].textContent+' · '+(Number(mode.value)?'con la pestaña visible':'solo al actualizar');
  if ('Notification' in window && Notification.permission==='default') {
    try { await Notification.requestPermission(); } catch {}
  }
  checkAlarm([...plotted.values()]);
};
byId('disarm').onclick = () => {alarm=null; byId('alarm-state').textContent='Sin aviso activo.';};
function checkAlarm(vehicles) {
  if (!alarm || document.hidden || alarm.code !== route.value) return;
  for (const bus of vehicles) {
    if (!bus.fresh || !(epoch()-bus.reported_at<=90) || (alarm.bus && alarm.bus!==bus.vehicle_id)
      || (alarm.toward && alarm.toward!==bus.destination?.stop_id)) continue;
    const stop = bus.upcoming_stations.find(s=>s.stop_id===alarm.stop &&
      (bus.map_final_stop_sequence==null || s.stop_sequence<=bus.map_final_stop_sequence));
    if (!stop) continue;
    const eta = stop.arrival, left = eta?.arrival_at - epoch();
    const reached = alarm.threshold ? eta?.valid_until>epoch() && left>0 && left<=alarm.threshold*60 :
      stop.route_distance_m != null && stop.route_distance_m>=0 && stop.route_distance_m<=300;
    if (!reached) continue;
    const body = alarm.code+' · Bus '+bus.vehicle_id+' · '+stop.name+' · '+
      (alarm.threshold ? duration(left)+' · '+sourceLabel(eta.source) : stop.route_distance_m+' m por el trazado');
    alarm=null;
    toast(body); byId('alarm-state').textContent='Aviso emitido una vez.';
    if ('Notification' in window && Notification.permission==='granted')
      registration?.then(reg=>reg?.showNotification('TransmiChat', {body,tag:'transmichat'})).catch(()=>{});
    break;
  }
}
function expire() {
  const now = epoch();
  for (const el of document.querySelectorAll('[data-until]'))
    if (now>=Number(el.dataset.until)) {el.textContent='Reporte vencido. Vuelve a consultar.'; delete el.dataset.until;}
  if (currentData && [...plotted.values()].some(b=>now-b.reported_at>90)) render(currentData);
}
function showCompare(data) {
  if (!data.comparison) {
    if (data.comparison_error) html(planResult,'p','Sin GPS. Solo se muestran conexiones del catálogo.');
    return;
  }
  const c = data.comparison, block=html(planResult,'div','');
  html(block,'h2',c.reason || 'No hay dos opciones con tiempos completos para recomendar.');
  html(block,'p','Ida · recorridos programados y caminatas aproximadas. Solo se comparan totales completos. Regreso estático.');
  const list = html(block,'div',''); list.className='stack';
  const expiry = [];
  for (const e of c.estimates) {
    if (e.valid_until) expiry.push(e.valid_until);
    const cell=html(list,'div',''); cell.className='cell';
    const legs = [data.legs,...data.alternatives][e.option];
    const lines = legs.flat().map(s=>s.route || 'A pie').join(' → ');
    html(cell,'strong',(c.recommended===e.option?'★ ':'')+'Opción '+(e.option+1)+' · '+lines);
    html(cell,'p','Total '+duration(e.total_seconds)+' · confianza '+({low:'baja',medium:'media',insufficient:'insuficiente'})[e.confidence]);
    html(cell,'p','A pie '+duration(e.walk_seconds)+' · espera '+duration(e.wait_seconds)+' · viaje '+duration(e.ride_seconds)+' · '+e.transfers+' transbordos ('+duration(e.transfer_seconds)+')');
    for (const b of e.boardings) html(cell,'p','Bus '+b.vehicle_id+' · '+clock.format(b.arrival_at*1000)+' · '+sourceLabel(b.source));
  }
  if (expiry.length) {block.dataset.until=Math.min(...expiry);expire();}
}
async function fetchPanel(view, id, display) {
  const box=byId(id);
  box.textContent='Consultando el reporte…';
  const button=byId('load-'+view); button.disabled=true;
  try {
    const data=await getFleet({view},AbortSignal.timeout(20000));
    box.replaceChildren();box.dataset.until=data.feed_timestamp+90;
    html(box,'p','Corte oficial '+clock.format(data.feed_timestamp*1000)+' · Bogotá');
    display(box,data);expire();
  } catch { box.textContent='No se pudo obtener un reporte vigente.'; }
  finally {button.disabled=false;}
}
byId('load-stats').onclick=()=>fetchPanel('stats','stats',(box,d)=>{
  html(box,'h2',d.total+' vehículos únicos reportados');
  html(box,'p','No confirma servicio comercial. GPS hasta 30 s · '+(d.freshness.under_30s||0)+
    ' / 30 a 90 s · '+(d.freshness['30_to_90s']||0)+' / vencidos · '+(d.freshness.stale||0)+' / inválidos · '+(d.freshness.invalid||0));
  function bars(title,items,open=false) {
    const section=html(box,'details',''); section.open=open;
    html(section,'summary',title);
    const list=Object.entries(items).sort((a,b)=>b[1]-a[1]);
    const draw=()=>{
      if (!section.open || section.children.length>1) return;
      for (const [key,value] of list) {
        const label=html(section,'label',key+' · '+value);
        const meter=html(label,'meter','');meter.max=list[0][1]||1;meter.value=value;
      }
    };
    section.ontoggle=draw;draw();
  }
  bars('Por componente',d.components,true);bars('Por ruta',d.by_route);
  bars('GPS recientes junto a corredores',d.fresh_by_corridor);
  bars('Distribución por celdas de 0,02° · latitud y longitud',d.fresh_grid);
});
byId('load-airport').onclick=()=>fetchPanel('airport','flights',(box,d)=>{
  const cards=html(box,'div','');cards.className='stack';
  for (const s of d.services) {
    const cell=html(cards,'div','');cell.className='cell';
    html(cell,'strong',s.code+' · '+s.name);
    html(cell,'p',s.vehicles.length+' GPS al corte · '+s.vehicles.map(v=>v.vehicle_id).join(', '));
    for (const a of s.arrivals) {
      const row=html(cell,'p','Bus '+a.vehicle_id+' → '+a.destination+' · ');
      showArrival(html(row,'strong',''),a);
    }
    if(!s.arrivals.length) html(cell,'p','Sin ETA confirmable al aeropuerto.');
    for (const stop of s.stops) {
      html(cell,'button','Ver parada '+stop).onclick=()=>{
        selectCode(s.code);requestedStop=stop;boardRoute=null;changeRoute();
        document.querySelector('[data-show=airport]').click();
      };
      const st=d.stations.find(e=>e.stop_id===stop);
      html(cell,'p','En esta parada · '+st.connections.join(', '));
      html(cell,'button','Planear hasta aquí').onclick=async()=>{
        document.querySelector('[data-show=planner]').click();
        await loadNetwork();
        byId('destination').value=[...stationChoice].find(([,id])=>id===st.group)?.[0]||'';
      };
    }
  }
});

// A temporary shortlist. Never serialized, synced or polled in the background.
const shortlist = new Map();
function showShortlist() {
  const box=byId('shortlist');
  box.replaceChildren();
  for (const [key,item] of shortlist) {
    html(box,'button',item.code+' · '+item.name+' ×').onclick=()=>{
      shortlist.delete(key); showShortlist(); byId('board').replaceChildren();
    };
  }
  byId('check-list').disabled=shortlist.size<2;
}
byId('pin').onclick=()=>{
  if (!station.value || route.value==='CORREDORES') return toast('Selecciona una ruta y una parada.');
  const key=route.value+'-'+station.value;
  if(shortlist.size>=3 && !shortlist.has(key)) return toast('Quita una opción para agregar otra.');
  shortlist.set(key,{code:route.value,stop:station.value,name:station.selectedOptions[0].textContent});
  showShortlist();
};
byId('check-list').onclick=async()=>{
  const box=byId('board');
  box.textContent='Comparando…';
  byId('check-list').disabled=true;
  const options=[...shortlist.values()];
  const reports=await Promise.allSettled(options.map(item=>
    getFleet({view:'live',q:item.code,limit:50,compact:1,stop:item.stop},AbortSignal.timeout(18000))));
  box.replaceChildren();
  for (const [i,r] of reports.entries()) {
    const opt=options[i], line=html(box,'p',opt.code+' · '+opt.name+' · ');
    if(r.status!=='fulfilled') {html(line,'span','Consulta no disponible');continue;}
    const next=r.value.vehicles.flatMap(bus=>bus.upcoming_stations
      .filter(s=>bus.fresh && epoch()-bus.reported_at<=90 && s.stop_id===opt.stop &&
        s.arrival?.valid_until>epoch() && (bus.map_final_stop_sequence==null || s.stop_sequence<=bus.map_final_stop_sequence))
      .map(stop=>({bus,eta:stop.arrival}))).sort((a,b)=>a.eta.arrival_at-b.eta.arrival_at)[0];
    if(!next) html(line,'span','Sin estimación vigente');
    else {
      html(line,'span','Bus '+next.bus.vehicle_id+' → '+(next.bus.destination?.name || 'destino por confirmar')+' · ');
      showArrival(html(line,'strong',''),next.eta);
    }
  }
  showShortlist();
};
