/* TravelMate frontend: a coordinator in the browser that runs the 4 agents, shows every handoff,
   and re-runs only the agents a change affects. */
{
  const $ = (id) => document.getElementById(id);
  const input = $('request');
  const sendButton = $('parseButton');
  const ORDER = ['transport', 'sightseeing', 'weather', 'budget'];
  const NAMES = { intake: 'Intake', transport: 'Transport & stay', sightseeing: 'Sightseeing & route', weather: 'Weather', budget: 'Budget & rebalancer', coordinator: 'Coordinator' };

  const S = {
    state: null,      // shared TripState (the single source of truth, as returned by the agents)
    transport: null,  // last Transport & Stay result
    sight: null,      // current sightseeing plan (may be trimmed by the rebalancer)
    budget: null,     // last Budget & Rebalancer result
    form: { days: 1, people: 1, budget: '', start: '', pace: 'balanced' },
    liveEnabled: false,
    quota: null,
    running: false,
  };

  // ---------- helpers ----------
  function h(tag, props, ...children) {  // strings always become text nodes (never HTML)
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'style') node.setAttribute('style', value);
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat()) {
      if (child === undefined || child === null || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }
  const num = (v) => (v === null || v === undefined || v === '' || Number.isNaN(Number(v)) ? null : Number(v));
  const money = (value) => { const n = num(value); return n === null ? 'No price' : `₹${Math.round(n).toLocaleString('en-IN')}`; };
  function formatDate(raw, opts = { day: 'numeric', month: 'short' }) {
    if (!raw) return null;
    const d = new Date(`${String(raw).slice(0, 10)}T00:00:00`);
    return Number.isNaN(d.getTime()) ? null : d.toLocaleDateString(undefined, opts);
  }
  const timeOf = (raw) => (raw ? String(raw).slice(-5) : '');
  const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  function addDays(iso, n) { const d = new Date(`${iso}T00:00:00`); d.setDate(d.getDate() + n); return isoDate(d); }
  function toast(message) {
    const el = $('toast'); el.textContent = message; el.classList.add('show');
    clearTimeout(toast.timer); toast.timer = setTimeout(() => el.classList.remove('show'), 4000);
  }
  const safeHttps = (url) => { try { const u = new URL(url); return u.protocol === 'https:' ? u.href : null; } catch { return null; } };
  async function postJSON(path, body) {
    const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    let data = {};
    try { data = await response.json(); } catch { /* not JSON */ }
    if (!response.ok) {
      const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join('; ') : data.detail;
      throw new Error(detail || `The server answered ${response.status}. Try again in a moment.`);
    }
    return data;
  }
  function radio(node, selected, onPick) {  // a list item that behaves like a radio button
    node.setAttribute('role', 'radio');
    node.setAttribute('tabindex', '0');
    node.setAttribute('aria-checked', selected ? 'true' : 'false');
    node.addEventListener('click', (e) => { if (e.target.closest('a')) return; onPick(); });
    node.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(); } });
    return node;
  }
  const refOf = (cat) => S.state?.selection?.[cat]?.ref || null;
  // Google Maps links (official "Maps URLs" format: free, no key, open in the app on phones).
  const dest = () => S.state?.constraints?.destination || '';
  const mapsSearch = (query) => `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`;
  const placeQuery = (name) => (dest() && !String(name).toLowerCase().includes(dest().toLowerCase()) ? `${name}, ${dest()}` : String(name));
  function mapsRoute(stops, mode = 'driving') {
    const q = stops.map(placeQuery);
    if (q.length < 2) return q.length ? mapsSearch(q[0]) : null;
    const params = new URLSearchParams({ api: '1', origin: q[0], destination: q[q.length - 1], travelmode: mode });
    if (q.length > 2) params.set('waypoints', q.slice(1, -1).slice(0, 8).join('|'));
    return `https://www.google.com/maps/dir/?${params.toString()}`;
  }
  // ---------- undo: snapshots taken before every change ----------
  const undoStack = [];
  function snapshot(label) {
    undoStack.push({ label, data: structuredClone({ state: S.state, transport: S.transport, sight: S.sight, budget: S.budget }) });
    if (undoStack.length > 15) undoStack.shift();
    updateUndo();
  }
  function updateUndo() {
    const b = $('undoButton'); const last = undoStack[undoStack.length - 1];
    b.classList.toggle('hidden', !last);
    if (last) b.textContent = `Undo: ${last.label.length > 28 ? `${last.label.slice(0, 27)}…` : last.label}`;
  }
  function undo() {
    if (S.running || !undoStack.length) return;
    const { label, data } = undoStack.pop();
    Object.assign(S, data);
    renderAll();
    addMessage('agent', `Undid “${label}”.`);
    trace('coordinator', 'restored the plan from before that change. No agent had to re-run.');
    updateUndo();
  }
  function renderAll() {
    fillForm(); renderBrief(); renderTransport(); renderStays(); renderDays(); renderSpend(); renderNotes();
    setAgent('intake', 'done'); setAgent('transport', S.transport?.status === 'ok' ? 'done' : 'warn', S.transport?.status === 'ok' ? 'Done' : 'Partial');
    setAgent('sightseeing', S.sight?.status === 'ok' ? 'done' : 'warn');
    const W = S.state?.weather; setAgent('weather', !W ? 'idle' : W.status === 'ok' ? 'done' : 'warn', !W ? undefined : W.status === 'ok' ? ((W.moves || []).length ? `Moved ${W.moves.length}` : 'Done') : 'Needs a date');
    const L = S.budget?.ledger; setAgent('budget', L?.status === 'over' ? 'warn' : 'done', L?.status === 'over' ? 'Over budget' : 'Done');
  }
  const extLink = (href, text, cls = 'maplink') => h('a', { class: cls, href, target: '_blank', rel: 'noopener noreferrer' }, text);

  // ---------- crew status + chat ----------
  const AGENT_TEXT = { idle: 'Ready', working: 'Working', done: 'Done', warn: 'Needs info', error: 'Unavailable' };
  function setAgent(name, state, text) {
    const pill = document.querySelector(`[data-agent="${name}"] .pill`);
    if (!pill) return;
    pill.className = `pill ${state === 'idle' ? '' : state === 'error' ? 'warn' : state}`.trim();
    pill.textContent = text || AGENT_TEXT[state];
  }
  function addMessage(kind, ...content) {
    const box = $('messages');
    box.append(h('div', { class: `msg ${kind}` }, ...content));
    box.scrollTop = box.scrollHeight;
  }
  const trace = (agent, text) => addMessage(`trace ${agent}`, h('b', null, NAMES[agent]), text);

  async function loadStatus() {
    const el = $('apiStatus');
    try {
      const s = await (await fetch('/api/status')).json();
      S.liveEnabled = Boolean(s.live_prices);
      S.quota = s.live_quota || null;
      el.classList.toggle('off', !s.ready);
      el.querySelector('span').textContent = !s.ready ? 'Crew offline' : S.liveEnabled ? 'Crew online, live prices on' : 'Crew online, estimates only';
    } catch {
      el.classList.add('off'); el.querySelector('span').textContent = 'Crew offline';
    }
    updateLiveBar();
  }

  // ---------- trip brief (editable) ----------
  function monthFromAssumptions(state) {
    const hit = (state.assumptions || []).find((a) => /understood as|interpreted as/i.test(a));
    const m = hit && hit.match(/(January|February|March|April|May|June|July|August|September|October|November|December) (\d{4})/);
    return m ? m[0] : null;
  }
  function fillForm() {
    const c = S.state.constraints || {};
    S.form = {
      days: Math.max(1, Number(c.duration_days) || 1),
      people: Math.max(1, Number(c.group_size) || 1),
      budget: num(c.budget_total) !== null ? String(Math.round(c.budget_total)) : '',
      start: c.start_date || '',
      pace: ['relaxed', 'balanced', 'packed'].includes(c.pace) ? c.pace : 'balanced',
    };
    syncForm(false);
  }
  function syncForm(dirty) {
    $('daysValue').textContent = S.form.days;
    $('peopleValue').textContent = S.form.people;
    $('budgetInput').value = S.form.budget;
    $('startInput').value = S.form.start;
    $('startInput').min = isoDate(new Date());
    document.querySelector('[data-step="days"][data-delta="-1"]').disabled = S.form.days <= 1;
    document.querySelector('[data-step="days"][data-delta="1"]').disabled = S.form.days >= 30;
    document.querySelector('[data-step="people"][data-delta="-1"]').disabled = S.form.people <= 1;
    document.querySelector('[data-step="people"][data-delta="1"]').disabled = S.form.people >= 30;
    document.querySelectorAll('.pace button').forEach((b) => b.setAttribute('aria-checked', b.dataset.pace === S.form.pace ? 'true' : 'false'));
    $('replanButton').disabled = !dirty || S.running;
    updateLiveBar();
  }
  function renderBrief() {
    const c = S.state.constraints || {};
    $('briefTitle').textContent = c.destination || 'Where to?';
    const month = !c.start_date && monthFromAssumptions(S.state);
    $('briefRoute').textContent = [c.origin ? `Leaving from ${c.origin}` : 'Starting city not given yet', month ? `sometime in ${month}` : null].filter(Boolean).join(', ');
    $('briefInterests').replaceChildren(...(c.interests || []).map((t) => h('span', null, t)));
    const todo = (S.state.missing_info || []).map((m) => String(m).replaceAll('_', ' '));
    const asks = (S.state.clarifying_questions || []).slice(0, 3);
    $('briefTodo').replaceChildren(
      ...(todo.length ? [h('p', null, 'Still to decide'), h('ul', null, todo.map((t) => h('li', null, t)))] : []),
      ...(asks.length ? [h('p', null, 'Questions from the crew'), h('ul', null, asks.map((q) => h('li', null, q)))] : []));
  }

  // ---------- transport ----------
  function renderTransport() {
    $('transportLoading').classList.add('hidden');
    const c = S.state?.constraints || {};
    const result = S.transport || {};
    const options = result.transport_options || [];
    const withDistance = options.find((o) => num(o.distance_km) !== null);
    const routeBits = c.origin ? [`${c.origin} to ${c.destination}`] : [];
    if (withDistance) {
      routeBits.push(`about ${Math.round(withDistance.distance_km).toLocaleString('en-IN')} km by road`);
      if (num(withDistance.duration_minutes)) routeBits.push(`${Math.round(withDistance.duration_minutes / 6) / 10} hours driving`);
    }
    $('transportRoute').replaceChildren(routeBits.join(', '), routeBits.length ? ' ' : '',
      c.origin && c.destination ? extLink(`https://www.google.com/maps/dir/?${new URLSearchParams({ api: '1', origin: c.origin, destination: c.destination }).toString()}`, 'See the route on Google Maps') : '');
    const chosen = refOf('transport');
    const locked = S.state?.selection?.transport?.locked;

    const lf = S.state?.live_prices?.flights;
    $('liveFlights').classList.toggle('hidden', !lf);
    if (lf) {
      const when = [formatDate(lf.outbound_date), lf.return_date ? formatDate(lf.return_date) : null].filter(Boolean).join(' to ');
      $('liveFlightsHead').replaceChildren(h('span', { class: 'dot', 'aria-hidden': 'true' }),
        h('span', null, lf.status === 'ok' ? `Live on Google Flights, ${lf.trip_type}, ${when}` : 'Live flights'));
      const min = Math.min(...(lf.options || []).map((o) => o.total_price));
      $('liveFlightList').replaceChildren(...(lf.options || []).map((o, i) => radio(h('li', null,
        h('div', { class: 'mode-top' },
          h('b', null, o.airline_logo ? h('img', { class: 'logo-sm', src: o.airline_logo, alt: '', referrerpolicy: 'no-referrer', loading: 'lazy', onerror: (e) => e.target.remove() }) : null,
            o.airline, o.total_price === min ? h('span', { class: 'flag live' }, 'Cheapest') : null),
          h('strong', null, money(o.total_price))),
        h('small', null, `${timeOf(o.departs)} to ${timeOf(o.arrives)}, ${o.duration || ''}, ${o.stops ? `${o.stops} stop${o.stops > 1 ? 's' : ''}` : 'nonstop'}`),
        h('small', null, `${money(o.price_per_person)} per person × ${lf.travelers}${o.flight_numbers?.length ? `, ${o.flight_numbers.join(' + ')}` : ''}`)),
      chosen === `live:${i}`, () => choose('transport', `live:${i}`))));
      const foot = $('liveFlightsFoot'); foot.replaceChildren();
      if (lf.status !== 'ok') foot.append(lf.message || 'No live flights found.');
      else {
        foot.append(`Fetched ${new Date(lf.fetched_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}${lf.from_cache ? ' (saved copy)' : ''}. Prices change; check before booking. `);
        if (lf.price_level) foot.append(`Google rates these fares ${lf.price_level}. `);
        const url = safeHttps(lf.search_url);
        if (url) foot.append(h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, 'Open in Google Flights'));
      }
    }
    $('estimatesHead').classList.toggle('hidden', !lf || !options.length);

    const costs = options.map((o) => num(o.estimated_cost)).filter((v) => v !== null);
    const max = Math.max(...costs, 1); const min = Math.min(...costs);
    $('transportOptions').replaceChildren(...options.map((o, i) => {
      const cost = num(o.estimated_cost);
      const ref = `est:${i}`;
      return radio(h('li', null,
        h('div', { class: 'mode-top' },
          h('b', null, o.mode, cost !== null && cost === min ? h('span', { class: 'flag' }, 'Lowest estimate') : null,
            o.preference_match ? h('span', { class: 'flag alt' }, 'Your pick') : null,
            chosen === ref && locked ? h('span', { class: 'flag alt' }, 'Kept') : null),
          h('strong', null, money(cost))),
        cost !== null ? h('div', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: `width:${Math.max(6, (cost / max) * 100)}%` })) : null,
        o.summary ? h('small', null, o.summary) : null),
      chosen === ref, () => choose('transport', ref));
    }));
    const empty = $('transportEmpty');
    empty.classList.toggle('hidden', options.length > 0 || Boolean(lf?.options?.length));
    empty.textContent = !c.origin ? 'Tell me which city you are leaving from to compare buses, trains and flights.'
      : result.status === 'unavailable' ? 'Map services did not answer, so there are no route estimates yet. Try again in a minute.'
        : 'No route estimate is available for this trip.';
  }

  // ---------- stays ----------
  function renderStays() {
    $('staysLoading').classList.add('hidden');
    const chosen = refOf('stay');
    const locked = S.state?.selection?.stay?.locked;
    const lh = S.state?.live_prices?.hotels;
    $('liveHotels').classList.toggle('hidden', !lh);
    if (lh) {
      $('liveHotelsHead').replaceChildren(h('span', { class: 'dot', 'aria-hidden': 'true' }),
        h('span', null, lh.status === 'ok' ? `Live on Google Hotels, ${lh.nights} night${lh.nights > 1 ? 's' : ''} from ${formatDate(lh.check_in)}` : (lh.message || 'No live hotel prices.')));
      $('liveHotelList').replaceChildren(...(lh.options || []).map((o, i) => {
        const link = safeHttps(o.link);
        return radio(h('article', { class: 'stay live' },
          h('div', { class: 'stay-top' }, h('h3', null, o.name), h('span', { class: 'price' }, `${money(o.price_per_night)}/night`)),
          h('p', { class: 'meta' }, [o.hotel_class || o.type, o.rating ? `rated ${o.rating}${o.reviews ? ` (${Number(o.reviews).toLocaleString('en-IN')} reviews)` : ''}` : null].filter(Boolean).join(', ')),
          h('p', null, `About ${money(o.total_price)} for the stay${lh.rooms_assumed > 1 ? ` (${lh.rooms_assumed} rooms)` : ''}`),
          h('p', { class: 'links' }, extLink(mapsSearch(placeQuery(o.name)), 'View on map'), link ? extLink(link, 'Hotel website') : null)),
        chosen === `live:${i}`, () => choose('stay', `live:${i}`));
      }));
    }
    const stays = S.transport?.stay_options || [];
    $('stayOptions').replaceChildren(...stays.map((s, i) => {
      const cat = String(s.category || '').toLowerCase();
      const kind = cat.includes('hostel') ? 'hostel' : cat.includes('guest') ? 'guest' : cat.includes('hotel') ? 'hotel' : 'other';
      const link = safeHttps(s.booking_url);
      const ref = `est:${i}`;
      return radio(h('article', { class: `stay ${kind}` },
        h('div', { class: 'stay-top' }, h('h3', null, s.name),
          num(s.estimated_nightly_cost) !== null ? h('span', { class: 'price' }, `about ${money(s.estimated_nightly_cost)}/night`) : null),
        h('p', null, (cat.includes('search') ? [s.area] : [s.category, s.area, chosen === ref && locked ? 'kept as your choice' : null]).filter(Boolean).join(', ')),
        num(s.estimated_total) !== null ? h('p', null, `Estimated ${money(s.estimated_total)} for the stay`) : null,
        cat.includes('search')
          ? h('p', { class: 'links' }, extLink(link || mapsSearch(`hotels in ${dest()}`), `Find hotels in ${dest()} on Google Maps`))
          : h('p', { class: 'links' }, extLink(mapsSearch(placeQuery(s.name)), 'View on map'), link ? extLink(link, 'Website') : null)),
      chosen === ref, () => choose('stay', ref));
    }));
    const empty = $('staysEmpty');
    empty.classList.toggle('hidden', stays.length > 0 || Boolean(lh?.options?.length));
    empty.textContent = !S.state?.constraints?.origin ? 'Places to stay appear once the destination and starting city are known.'
      : S.transport?.status === 'unavailable' ? 'Map services did not answer, so no places to stay are listed yet.'
        : 'No named places to stay were found near this destination on OpenStreetMap.';
  }

  // Tapping a route or stay locks it as the traveller's choice; only the Budget agent re-runs.
  async function choose(cat, ref) {
    if (S.running || refOf(cat) === ref && S.state.selection?.[cat]?.locked) return;
    snapshot(cat === 'stay' ? 'pick a stay' : 'pick a route');
    S.state.selection = { ...(S.state.selection || {}), [cat]: { ref, locked: true, by: 'you' } };
    await withBusy(() => runAgents(['budget'], { quiet: true }));
  }

  // ---------- live prices ----------
  const liveStart = () => S.form.start || S.state?.constraints?.start_date || '';
  function updateLiveBar() {
    const button = $('liveButton'); const hint = $('liveHint');
    if (!S.liveEnabled) {
      button.classList.add('hidden');
      hint.textContent = 'Prices below are estimates. Live prices are switched off on this server.';
      return;
    }
    button.classList.remove('hidden');
    const start = liveStart();
    const left = S.quota ? S.quota.searches_left_today : null;
    if (!start) {
      button.disabled = true; button.textContent = 'Check live prices';
      hint.textContent = 'Pick a start date in the trip brief to check live flight and hotel prices.';
    } else if (left === 0) {
      button.disabled = true; hint.textContent = "Today's free live checks are used up. Saved results still show.";
    } else {
      button.disabled = S.running;
      button.textContent = `Check live prices for ${formatDate(start)}`;
      hint.textContent = left !== null ? `Free plan: ${left} live search${left === 1 ? '' : 'es'} left today. Each check uses up to 2.` : '';
    }
  }
  function cheapestRef(list, field) {
    let best = null;
    (list || []).forEach((o, i) => { if (num(o[field]) !== null && (best === null || o[field] < list[best][field])) best = i; });
    return best === null ? null : `live:${best}`;
  }
  async function checkLive() {
    const start = liveStart();
    if (!S.state || !start || S.running) return;
    const button = $('liveButton');
    button.classList.add('busy');
    await withBusy(async () => {
      try {
        const res = await postJSON('/api/live-prices', { trip_state: S.state, start_date: start });
        S.quota = res.quota || S.quota;
        if (res.status === 'not_configured') { S.liveEnabled = false; toast(res.message); return; }
        snapshot('live prices');
        S.state.live_prices = res;
        const f = cheapestRef(res.flights?.options, 'total_price');
        const s = cheapestRef(res.hotels?.options, 'total_price');
        const sel = { ...(S.state.selection || {}) };
        if (f && !sel.transport?.locked) sel.transport = { ref: f, locked: false, by: 'live' };
        if (s && !sel.stay?.locked) sel.stay = { ref: s, locked: false, by: 'live' };
        S.state.selection = sel;
        const got = [f ? 'flights' : null, s ? 'hotels' : null].filter(Boolean);
        trace('transport', got.length ? `added live ${got.join(' and ')} from Google for ${formatDate(start)}.` : (res.flights?.message || res.hotels?.message || 'found no live prices for those dates.'));
        await runAgents(['budget']);
      } catch (error) {
        toast(error.message);
      }
    });
    button.classList.remove('busy');
    updateLiveBar();
  }

  // ---------- days ----------
  function renderDays() {
    const result = S.sight || {};
    $('daysLoading').classList.add('hidden');
    const days = result.daily_itinerary || [];
    const src = String(result.data_source || '');
    const badge = $('daysSource');
    badge.className = `badge ${src === 'generic_fallback' ? 'warn' : ''}`.trim();
    badge.textContent = src === 'local_dataset' ? 'Curated places' : src === 'openstreetmap' ? 'OpenStreetMap places'
      : src.startsWith('ai_generated') ? 'AI suggestions' : src === 'generic_fallback' ? 'General ideas, check locally' : '';
    const empty = $('daysEmpty');
    if (result.status !== 'ok' || !days.length) {
      $('dayPicker').replaceChildren(); $('dayDetail').replaceChildren();
      empty.classList.remove('hidden');
      empty.textContent = (result.agent_notes || [])[0] || 'Add a destination and the number of days to plan each day.';
      return;
    }
    empty.classList.add('hidden');
    const current = Number(document.querySelector('.day-btn[aria-selected="true"]')?.dataset.i || 0);
    const maxCost = Math.max(...days.map((d) => num(d.daily_estimated_cost) || 0), 1);
    $('dayPicker').replaceChildren(...days.map((d, i) => {
      const pct = Math.round(((num(d.daily_estimated_cost) || 0) / maxCost) * 100);
      return h('button', { class: 'day-btn', role: 'tab', type: 'button', 'data-i': i, 'aria-selected': 'false', onclick: () => selectDay(days, i) },
        h('span', { class: 'ring', style: `--p:${pct}` }, h('span', null, d.day)),
        h('small', null, formatDate(d.date) || `Day ${d.day}`),
        d.weather && d.weather.rain_chance !== undefined ? h('small', { class: `wx ${d.weather.wet ? 'wet' : ''}`.trim(), title: d.weather.summary },
          `${wxIcon(d.weather)} ${Math.round(d.weather.temp_max ?? 0)}°`) : null);
    }));
    selectDay(days, Math.min(current, days.length - 1));
  }
  async function swapIdea(dayNo, idea) {
    if (S.running) return;
    await withBusy(async () => {
      try {
        const res = await postJSON('/api/swap', { trip_state: S.state, day: dayNo, idea });
        snapshot(`add ${String(idea).replace(/\s*\(.*\)\s*$/, '')}`);
        S.state = res.trip_state;
        S.sight = S.state.sightseeing;
        trace('sightseeing', `${res.message.charAt(0).toLowerCase()}${res.message.slice(1)} Day ${dayNo} was re-timed.`);
        renderDays();
        await runAgents(['budget'], { quiet: true });
      } catch (error) {
        toast(error.message);
      }
    });
  }
  function wxIcon(w) {
    const s = String(w.summary || '').toLowerCase();
    return /thunder/.test(s) ? '⛈' : /rain|drizzle|shower/.test(s) ? '🌧' : /snow/.test(s) ? '❄' : /fog/.test(s) ? '🌫' : /cloudy/.test(s) && !/partly/.test(s) ? '☁' : /partly|mostly/.test(s) ? '⛅' : '☀';
  }
  function weatherLine(w) {
    if (!w || w.rain_chance === undefined) return null;
    const bits = [w.summary, w.rain_chance !== null ? `${Math.round(w.rain_chance)}% chance of rain` : null,
      w.temp_min !== null && w.temp_max !== null ? `${Math.round(w.temp_min)}–${Math.round(w.temp_max)}°C` : null].filter(Boolean);
    return h('p', { class: `wxline ${w.wet ? 'wet' : ''}`.trim() }, `${wxIcon(w)} ${bits.join(', ')}${w.wet && w.advice ? `. ${w.advice}` : ''}`);
  }
  function selectDay(days, index) {
    document.querySelectorAll('.day-btn').forEach((b, i) => b.setAttribute('aria-selected', i === index ? 'true' : 'false'));
    const d = days[index];
    const items = (d.activities || []).map((a) => {
      const fee = num(a.estimated_entry_cost) > 0 ? `entry ${money(a.estimated_entry_cost)}` : 'free entry';
      return h('li', null,
        h('time', null, a.start_time || '', h('small', null, a.end_time ? `until ${a.end_time}` : '')),
        h('div', null, h('b', null, a.name),
          h('span', null, [a.area, a.category].filter(Boolean).join(', ')),
          h('span', null, `${fee}, travel about ${money(a.estimated_local_transport_cost)}`),
          a.opening_hours ? h('span', null, `Open ${a.opening_hours}`) : null,
          extLink(mapsSearch(placeQuery(a.name)), 'Map', 'maplink small')));
    });
    if (d.lunch_break) {
      const start = d.lunch_break.split('-')[0];
      const at = (d.activities || []).findIndex((a) => (a.start_time || '') >= start);
      items.splice(at === -1 ? items.length : at, 0, h('li', null, h('time', null, start), h('div', { class: 'lunch' }, 'Lunch break')));
    }
    if (!items.length) items.push(h('li', null, h('time', null, ''), h('div', null, h('b', null, 'Free day'), h('span', null, 'Rest, wander, or pick one of the ideas on the right.'))));
    const maxCost = Math.max(...days.map((x) => num(x.daily_estimated_cost) || 0), 1);
    const chart = h('div', { class: 'chart', role: 'group', 'aria-label': 'Estimated cost per day' },
      days.map((x, i) => h('button', { type: 'button', 'aria-pressed': i === index ? 'true' : 'false', 'aria-label': `Day ${x.day}: ${money(x.daily_estimated_cost)}`,
        style: `height:${Math.max(8, ((num(x.daily_estimated_cost) || 0) / maxCost) * 100)}%`, onclick: () => selectDay(days, i) })));
    const labels = h('div', { class: 'chart-labels', 'aria-hidden': 'true' }, days.map((x) => h('span', null, `D${x.day}`)));
    const alts = (d.alternatives || []).length
      ? h('div', { class: 'alts' }, h('p', null, 'Swap ideas nearby'),
        h('div', null, d.alternatives.map((a) => h('button', { type: 'button', class: 'alt-chip', 'aria-label': `Add ${a} to day ${d.day}`, onclick: () => swapIdea(d.day, a) }, a))),
        h('p', { class: 'alt-hint' }, 'Tap an idea to add it to this day. If the day is full, the last stop makes room.'))
      : null;
    const stops = (d.activities || []).map((a) => a.name);
    const route = stops.length ? mapsRoute(stops) : null;
    renderMap(d);
    $('dayDetail').replaceChildren(
      h('div', null, h('h3', null, d.theme || `Day ${d.day}`), h('p', { class: 'areas' }, (d.areas || []).join(', ') || 'Open day'), weatherLine(d.weather),
        route ? extLink(route, stops.length > 1 ? `Open day ${d.day} route in Google Maps` : 'Open in Google Maps', 'maplink dayroute') : null,
        h('ol', { class: 'timeline' }, items)),
      h('div', { class: 'side' },
        h('div', { class: 'day-sum' }, h('span', null, `Day ${d.day} estimate for the group`), h('strong', null, money(d.daily_estimated_cost)), chart, labels),
        alts));
  }

  // ---------- day map: Leaflet + OpenStreetMap tiles, with a drawn sketch if the map library can't load ----------
  let lmap = null; let lmapLayer = null;
  function chosenStayPoint() {
    const ref = refOf('stay'); if (!ref) return null;
    const [kind, i] = ref.split(':');
    const s = kind === 'live' ? S.state?.live_prices?.hotels?.options?.[i] : S.transport?.stay_options?.[i];
    return s && num(s.latitude) !== null && num(s.longitude) !== null ? { lat: +s.latitude, lon: +s.longitude, name: s.name, stay: true } : null;
  }
  function renderMap(d) {
    const wrap = $('mapWrap'); const box = $('dayMap'); const note = $('mapNote');
    const pts = (d.activities || []).map((a, i) => ({ lat: num(a.latitude), lon: num(a.longitude), name: a.name, time: a.start_time, n: i + 1 }))
      .filter((p) => p.lat !== null && p.lon !== null);
    if (!pts.length) { wrap.classList.add('hidden'); return; }
    wrap.classList.remove('hidden');
    const stay = chosenStayPoint();
    const near = stay && pts.some((p) => Math.abs(p.lat - stay.lat) < 0.5 && Math.abs(p.lon - stay.lon) < 0.5) ? stay : null;
    if (window.L && typeof window.L.map === 'function') {
      box.querySelector('svg')?.remove();
      if (!lmap) {
        lmap = window.L.map(box, { scrollWheelZoom: false });
        window.L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
          maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        }).addTo(lmap);
        lmapLayer = window.L.layerGroup().addTo(lmap);
      }
      lmapLayer.clearLayers();
      const icon = (label, cls = '') => window.L.divIcon({ className: 'pin-icon', html: `<span class="pin ${cls}">${label}</span>`, iconSize: [30, 30], iconAnchor: [15, 15] });
      if (pts.length > 1) window.L.polyline(pts.map((p) => [p.lat, p.lon]), { color: '#2A2A2C', weight: 3, dashArray: '6 8' }).addTo(lmapLayer);
      for (const p of pts) {
        window.L.marker([p.lat, p.lon], { icon: icon(String(p.n)), title: p.name, alt: `${p.n}. ${p.name}` })
          .bindPopup(h('div', null, h('b', null, `${p.n}. ${p.name}`), p.time ? `Starts ${p.time}` : '')).addTo(lmapLayer);
      }
      if (near) window.L.marker([near.lat, near.lon], { icon: icon('S', 'stay'), title: near.name }).bindPopup(h('div', null, h('b', null, 'Your stay'), near.name)).addTo(lmapLayer);
      const all = [...pts, ...(near ? [near] : [])].map((p) => [p.lat, p.lon]);
      setTimeout(() => { lmap.invalidateSize(); lmap.fitBounds(all, { padding: [40, 40], maxZoom: 15 }); }, 0);
      note.textContent = `Numbers follow the day's order${near ? '; S is your stay' : ''}. Tap a pin for details.`;
    } else {
      drawSketch(box, pts, near);
      note.textContent = "The map couldn't load, so this is a simple sketch of where the stops are.";
    }
  }
  function drawSketch(box, pts, stay) {  // fallback: plot stops by their coordinates, no tiles needed
    const NS = 'http://www.w3.org/2000/svg';
    const W = box.clientWidth || 600; const H = box.clientHeight || 290; const pad = 46;
    const all = [...pts, ...(stay ? [stay] : [])];
    const lats = all.map((p) => p.lat); const lons = all.map((p) => p.lon);
    const [minLat, maxLat, minLon, maxLon] = [Math.min(...lats), Math.max(...lats), Math.min(...lons), Math.max(...lons)];
    const sx = (W - 2 * pad) / Math.max(maxLon - minLon, 0.002); const sy = (H - 2 * pad) / Math.max(maxLat - minLat, 0.002);
    const k = Math.min(sx, sy);
    const cx = (W - (maxLon - minLon) * k) / 2; const cy = (H - (maxLat - minLat) * k) / 2;
    const xy = (p) => [cx + (p.lon - minLon) * k, H - (cy + (p.lat - minLat) * k)];
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('aria-hidden', 'true');
    const el = (tag, attrs, text) => { const n = document.createElementNS(NS, tag); for (const [a, v] of Object.entries(attrs)) n.setAttribute(a, v); if (text !== undefined) n.textContent = text; svg.append(n); return n; };
    if (pts.length > 1) el('polyline', { points: pts.map((p) => xy(p).join(',')).join(' '), fill: 'none', stroke: '#F3F1EA', 'stroke-width': 3, 'stroke-dasharray': '6 8' });
    const marks = [...pts.map((p) => ({ ...p, label: String(p.n) })), ...(stay ? [{ ...stay, label: 'S' }] : [])];
    for (const p of marks) {
      const [x, y] = xy(p);
      el('circle', { cx: x, cy: y, r: 15, fill: p.stay ? '#F2876A' : '#F5C84B', stroke: '#2A2A2C', 'stroke-width': 3 });
      el('text', { x, y: y + 5, 'text-anchor': 'middle', 'font-family': 'Big Shoulders Display, sans-serif', 'font-weight': 800, 'font-size': 15, fill: '#2A2A2C' }, p.label);
      const right = x < W * 0.6;
      el('text', { x: right ? x + 22 : x - 22, y: y + 5, 'text-anchor': right ? 'start' : 'end', 'font-size': 12, fill: '#F3F1EA' }, p.stay ? 'Your stay' : (p.name.length > 26 ? `${p.name.slice(0, 25)}…` : p.name));
    }
    box.querySelector('svg')?.remove();
    box.append(svg);
  }

  // ---------- budget ledger ----------
  const LINE = {
    transport: { name: 'Getting there', color: '#F2876A' }, stay: { name: 'Stay', color: '#F5C84B' },
    activities: { name: 'Sightseeing', color: '#6F6AF2' }, food: { name: 'Food', color: '#2A2A2C' },
  };
  function renderSpend() {
    const L = S.budget?.ledger;
    if (!L) return;
    const scale = Math.max(L.budget || 0, L.total, 1);
    const R = 80, C = 2 * Math.PI * R;
    let offset = 0;
    const arcs = [`<circle cx="100" cy="100" r="${R}" fill="none" stroke="#FFFFFF" stroke-width="26"/>`];
    for (const line of L.lines) {
      if (line.amount === null) continue;
      const len = (Math.max(0, Number(line.amount) || 0) / scale) * C;
      arcs.push(`<circle cx="100" cy="100" r="${R}" fill="none" stroke="${LINE[line.category].color}" stroke-width="26" stroke-dasharray="${len} ${C - len}" stroke-dashoffset="${-offset}"/>`);
      offset += len;
    }
    $('gauge').innerHTML = arcs.join(''); // numbers and fixed colours only
    $('spendTotal').textContent = money(L.total);
    $('spendOf').textContent = L.budget ? `of ${money(L.budget)} budget` : 'estimated trip cost';
    const status = $('budgetStatus');
    status.className = `badge ${L.status === 'over' ? 'over' : L.status === 'within' ? 'within' : L.status === 'incomplete' ? 'warn' : ''}`.trim();
    status.textContent = L.status === 'over' ? `${money(-L.remaining)} over` : L.status === 'within' ? 'Fits the budget' : L.status === 'incomplete' ? 'Incomplete' : 'No budget set';
    const rows = L.lines.map((line) => h('li', null, h('i', { style: `background:${LINE[line.category].color}` }),
      h('span', null, LINE[line.category].name, line.source === 'live' ? h('em', null, 'Live') : null, h('span', { class: 'what' }, line.label)),
      h('b', null, line.amount === null ? 'Not priced' : money(line.amount))));
    rows.push(h('li', { class: 'total' }, h('i', { style: 'visibility:hidden' }), h('span', null, 'Total'), h('b', null, money(L.total))));
    if (L.budget) rows.push(h('li', null, h('i', { style: 'background:#FFFFFF' }), h('span', null, L.remaining >= 0 ? 'Buffer left' : 'Over by'), h('b', null, money(Math.abs(L.remaining)))));
    $('spendLegend').replaceChildren(...rows);
    $('spendNote').textContent = !L.budget ? 'Add a budget in the trip brief and the rebalancer will keep the plan inside it.'
      : L.status === 'incomplete' ? `Route or stay prices are missing, so this total is incomplete. ${S.liveEnabled ? 'Pick a start date and check live prices, or try' : 'Try'} again in a minute.`
      : L.status === 'over' ? 'Every safe change is made and the plan is still over. Raise the budget, cut a day, or travel with fewer stops.'
        : L.saved_by_rebalancer > 0 ? `The rebalancer saved ${money(L.saved_by_rebalancer)} to fit your budget. Tap any route or stay to override it.`
          : 'Tap any route or stay to swap it in; the budget updates instantly.';
    const changes = S.budget.adjustments || [];
    $('budgetChanges').classList.toggle('hidden', !changes.length);
    $('changeList').replaceChildren(...changes.map((a) => h('li', null, `${a.category === 'activities' ? 'Cut' : 'Swapped'} ${a.from} → ${a.to} `, h('span', { class: 'saved' }, `saves ${money(a.saved)}`))));
  }

  // ---------- notes ----------
  function renderNotes() {
    const notes = [...(S.state?.assumptions || []), ...(S.transport?.notes || []), ...(S.sight?.agent_notes || [])];
    for (const part of ['flights', 'hotels']) if (S.state?.live_prices?.[part]?.message) notes.push(S.state.live_prices[part].message);
    $('notesList').replaceChildren(...[...new Set(notes)].map((n) => h('li', null, n)));
    $('stateJson').textContent = JSON.stringify(S.state, null, 2);
  }

  // ---------- coordinator: run only the agents that are needed ----------
  function showLoading(agents) {
    if (agents.includes('transport')) {
      for (const id of ['transportLoading', 'staysLoading']) $(id).classList.remove('hidden');
      for (const id of ['transportOptions', 'stayOptions', 'liveFlightList', 'liveHotelList']) $(id).replaceChildren();
      for (const id of ['transportEmpty', 'staysEmpty', 'liveFlights', 'liveHotels', 'estimatesHead']) $(id).classList.add('hidden');
      $('transportRoute').textContent = '';
    }
    if (agents.includes('sightseeing')) {
      $('daysLoading').classList.remove('hidden');
      $('dayPicker').replaceChildren(); $('dayDetail').replaceChildren(); $('daysEmpty').classList.add('hidden'); $('daysSource').textContent = '';
    }
  }
  async function runAgents(agents, { quiet = false } = {}) {
    showLoading(agents);
    if (agents.includes('transport')) {
      delete S.state.live_prices;  // dates or group changed: old live prices no longer apply
      S.state.selection = {};
      const c = S.state.constraints || {};
      if (c.origin && c.destination) {
        try {
          setAgent('transport', 'working');
          const res = await postJSON('/api/transport-stay', { trip_state: S.state });
          S.transport = res.result || {};
          S.state = res.trip_state || S.state;
          const t = (S.transport.transport_options || []).length; const s = (S.transport.stay_options || []).length;
          setAgent('transport', S.transport.status === 'ok' ? 'done' : 'warn', S.transport.status === 'ok' ? 'Done' : 'Partial');
          trace('transport', S.transport.status === 'ok' ? `compared ${t} ways to travel and found ${s} places to stay.` : 'map services did not answer fully, so some estimates are missing.');
        } catch (error) {
          setAgent('transport', 'error'); S.transport = { status: 'unavailable' };
          trace('transport', `is unavailable right now (${error.message}).`);
        }
      } else {
        setAgent('transport', 'warn'); S.transport = { status: 'needs_input' };
        trace('transport', 'needs a starting city to compare routes and stays.');
      }
    }
    renderTransport(); renderStays();
    if (agents.includes('sightseeing')) {
      try {
        setAgent('sightseeing', 'working');
        const res = await postJSON('/api/sightseeing', { trip_state: S.state });
        S.sight = res.result || {};
        S.state = res.trip_state || S.state;
        const generic = S.sight.data_source === 'generic_fallback';
        setAgent('sightseeing', S.sight.status === 'ok' ? (generic ? 'warn' : 'done') : 'warn', S.sight.status === 'ok' ? (generic ? 'General ideas' : 'Done') : 'Needs info');
        const n = (S.sight.daily_itinerary || []).length;
        trace('sightseeing', S.sight.status === 'ok' ? `planned ${n} day${n === 1 ? '' : 's'} by area${generic ? ' using general ideas (no local place data)' : ''}, about ${money(S.sight.total_estimated_cost)} in entry fees and local travel.` : 'needs the destination and number of days.');
      } catch (error) {
        setAgent('sightseeing', 'error'); S.sight = { status: 'error', agent_notes: [`The day planner is unavailable right now: ${error.message}`] };
        trace('sightseeing', 'is unavailable right now.');
      }
      renderDays();
    }
    if (agents.includes('weather')) {
      try {
        setAgent('weather', 'working');
        const res = await postJSON('/api/weather', { trip_state: S.state });
        const W = res.result || {};
        S.state = res.trip_state || S.state;
        if (S.state.sightseeing && S.state.sightseeing.status === 'ok') S.sight = S.state.sightseeing;
        const moved = (W.moves || []).length;
        const pills = { ok: moved ? ['done', `Moved ${moved}`] : (W.warnings || []).length ? ['warn', 'Rain ahead'] : ['done', 'Done'],
          no_dates: ['warn', 'Needs a date'], too_far: ['warn', 'Too far ahead'], unavailable: ['warn', 'Offline'], no_location: ['warn', 'No location'], no_plan: ['idle'] };
        setAgent('weather', ...(pills[W.status] || ['warn', 'Check']));
        for (const line of W.logs || []) trace('weather', line);
      } catch (error) {
        setAgent('weather', 'error');
        trace('weather', `is unavailable right now (${error.message}). The day plan is unchanged.`);
      }
      renderDays();
    }
    if (agents.includes('budget')) {
      try {
        setAgent('budget', 'working');
        const res = await postJSON('/api/budget', { trip_state: S.state });
        S.budget = res.result;
        S.state = res.trip_state || S.state;
        if (S.state.sightseeing && S.state.sightseeing.status === 'ok') S.sight = S.state.sightseeing;
        const L = S.budget.ledger;
        setAgent('budget', L.status === 'over' ? 'warn' : 'done', L.status === 'over' ? 'Over budget' : 'Done');
        if (!quiet) for (const line of S.budget.logs || []) trace('budget', line);
        else trace('budget', (S.budget.logs || []).slice(-1)[0] || 'updated the totals.');
        if ((S.budget.adjustments || []).some((a) => a.category === 'activities')) renderDays();
      } catch (error) {
        setAgent('budget', 'error');
        trace('budget', `is unavailable right now (${error.message}).`);
      }
      renderTransport(); renderStays(); renderSpend();
    }
    renderNotes();
  }
  async function withBusy(fn) {
    S.running = true; setBusy(true);
    try { await fn(); } finally { S.running = false; setBusy(false); }
  }
  function setBusy(busy) {
    sendButton.disabled = busy;
    sendButton.classList.toggle('busy', busy);
    sendButton.setAttribute('aria-label', busy ? 'The crew is working' : 'Send');
    $('replanButton').disabled = true;
    updateLiveBar();
  }

  // ---------- new trip ----------
  async function newTrip(text) {
    $('results').classList.add('hidden');
    $('tweakChips').classList.add('hidden');
    $('shareButton').classList.add('hidden');
    undoStack.length = 0; updateUndo();
    for (const a of ['intake', ...ORDER]) setAgent(a, 'idle');
    try {
      setAgent('intake', 'working');
      S.state = (await postJSON('/api/intake', { request: text })).trip_state;
    } catch (error) {
      setAgent('intake', 'error');
      addMessage('error', `I couldn't read that trip: ${error.message}`);
      return;
    }
    S.transport = null; S.sight = null; S.budget = null;
    const c = S.state.constraints || {};
    setAgent('intake', S.state.ready_for_planning ? 'done' : 'warn');
    const summary = [c.duration_days ? `${c.duration_days} days` : null, c.destination ? `in ${c.destination}` : null,
      c.origin ? `from ${c.origin}` : null, `for ${c.group_size || 1}`, num(c.budget_total) ? `with ${money(c.budget_total)}` : null].filter(Boolean).join(' ');
    if (!c.destination) { addMessage('agent', "I didn't catch a destination. Where would you like to go?"); return; }
    trace('intake', `read the trip: ${summary}. Handing over to the crew.`);
    const questions = (S.state.clarifying_questions || []).slice(0, 3);
    if (questions.length) addMessage('agent', 'A few things I could not tell yet:', h('div', { class: 'ask' }, questions.map((q) => h('span', null, q))));
    fillForm(); renderBrief();
    $('results').classList.remove('hidden');
    await runAgents(ORDER);
    addMessage('agent', 'Your plan is ready below. Try a change, like the ideas under this message, or edit the trip brief.');
    $('tweakChips').classList.remove('hidden');
    $('shareButton').classList.remove('hidden');
    $('results').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  // ---------- follow-up changes ----------
  async function applyRevision(res, label) {
    snapshot(label);
    S.state = res.trip_state;
    if (S.state.sightseeing && S.state.sightseeing.status === 'ok') S.sight = S.state.sightseeing;
    addMessage('agent', res.reply);
    trace('coordinator', `re-running ${res.rerun.map((a) => NAMES[a]).join(', ')} only.`);
    fillForm(); renderBrief();
    if (!res.rerun.includes('sightseeing')) renderDays();
    await runAgents(res.rerun);
  }

  async function onSend(event) {
    event?.preventDefault();
    if (S.running) return;
    const text = input.value.trim();
    if (text.length < 2 || (!S.state && text.length < 5)) { toast('Tell me a little more: where, how many days and your budget.'); input.focus(); return; }
    addMessage('user', text);
    input.value = '';
    await withBusy(async () => {
      if (S.state) {
        try {
          const res = await postJSON('/api/revise', { trip_state: S.state, message: text });
          if (res.understood) { await applyRevision(res, text); return; }
          if (res.new_trip) { await newTrip(text); return; }
          if (res.reply) { addMessage('agent', res.reply); return; }
        } catch (error) {
          addMessage('error', `I couldn't apply that change: ${error.message}`); return;
        }
      }
      await newTrip(text);
    });
  }

  // Edits in the trip brief: work out which agents the change affects and re-run only those.
  async function replan() {
    if (!S.state || S.running) return;
    const c = S.state.constraints || {};
    const f = S.form;
    const changes = [];
    let agents = new Set();
    if (f.days !== (Number(c.duration_days) || 1)) { changes.push(`${f.days} days`); ['transport', 'sightseeing', 'budget'].forEach((a) => agents.add(a)); }
    if (f.people !== (Number(c.group_size) || 1)) { changes.push(`${f.people} travellers`); ['transport', 'sightseeing', 'budget'].forEach((a) => agents.add(a)); }
    if ((f.start || null) !== (c.start_date || null)) { changes.push(f.start ? `start ${formatDate(f.start)}` : 'no fixed start date'); ['sightseeing', 'budget'].forEach((a) => agents.add(a)); }
    if (f.pace !== (c.pace || 'balanced')) { changes.push(`${f.pace} pace`); ['sightseeing', 'budget'].forEach((a) => agents.add(a)); }
    if (num(f.budget) !== num(c.budget_total)) { changes.push(num(f.budget) ? `budget ${money(f.budget)}` : 'no budget'); agents.add('budget'); }
    if (!changes.length) { syncForm(false); return; }
    snapshot(`change to ${changes.join(', ')}`);
    c.duration_days = f.days; c.group_size = f.people; c.pace = f.pace;
    c.budget_total = num(f.budget); if (c.budget_total !== null) c.budget_currency = c.budget_currency || 'INR';
    c.start_date = f.start || null; c.end_date = f.start ? addDays(f.start, f.days - 1) : null;
    if (agents.has('sightseeing') && !agents.has('transport')) delete S.state.live_prices;  // dates moved
    S.state.constraints = c;
    if (agents.has('sightseeing')) agents.add('weather');
    agents = ORDER.filter((a) => agents.has(a));
    addMessage('user', `Change to ${changes.join(', ')}.`);
    await withBusy(async () => {
      trace('coordinator', `re-running ${agents.map((a) => NAMES[a]).join(', ')} only.`);
      renderBrief();
      await runAgents(agents);
      syncForm(false);
    });
  }

  // ---------- share: the whole plan is compressed into the link (no server storage, never expires) ----------
  const toB64 = (bytes) => { let bin = ''; for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000)); return btoa(bin).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, ''); };
  const fromB64 = (text) => { const bin = atob(text.replaceAll('-', '+').replaceAll('_', '/')); return Uint8Array.from(bin, (ch) => ch.charCodeAt(0)); };
  async function encodePlan() {
    const state = structuredClone(S.state);
    state.agent_logs = (state.agent_logs || []).slice(-12);
    const payload = { v: 1, state, transport: S.transport, budget: S.budget ? { ledger: S.budget.ledger, adjustments: S.budget.adjustments, logs: S.budget.logs } : null };
    let bytes = new TextEncoder().encode(JSON.stringify(payload)); let tag = 'j';
    if ('CompressionStream' in window) {
      bytes = new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate-raw'))).arrayBuffer()); tag = 'z';
    }
    return tag + toB64(bytes);
  }
  async function decodePlan(code) {
    let bytes = fromB64(code.slice(1));
    if (code[0] === 'z') bytes = new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw'))).arrayBuffer());
    const data = JSON.parse(new TextDecoder().decode(bytes));
    if (data.v !== 1 || !data.state?.constraints) throw new Error('unknown format');
    return data;
  }
  async function sharePlan() {
    if (!S.state) return;
    const link = `${location.origin}${location.pathname}#trip=${await encodePlan()}`;
    if (navigator.share && window.matchMedia('(pointer: coarse)').matches) {
      try { await navigator.share({ title: `TravelMate: ${S.state.constraints?.destination || 'trip'} plan`, url: link }); return; } catch { /* fall back to the dialog */ }
    }
    $('shareLink').value = link;
    $('shareDialog').showModal();
    $('shareLink').select();
  }
  async function copyShareLink() {
    try { await navigator.clipboard.writeText($('shareLink').value); toast('Link copied. Paste it anywhere to share the plan.'); $('shareDialog').close(); }
    catch { $('shareLink').select(); toast('Press Cmd+C (or Ctrl+C) to copy the selected link.'); }
  }
  async function openSharedPlan() {
    if (!location.hash.startsWith('#trip=')) return;
    try {
      const data = await decodePlan(location.hash.slice(6));
      S.state = data.state; S.transport = data.transport; S.sight = data.state.sightseeing || null;
      S.budget = data.budget ? { ...data.budget, selection: data.state.selection } : null;
      $('results').classList.remove('hidden');
      renderAll();
      $('tweakChips').classList.remove('hidden');
      $('shareButton').classList.remove('hidden');
      addMessage('agent', `You're looking at a shared plan for ${S.state.constraints.destination}. Change anything you like and the crew will re-plan.`);
    } catch {
      toast("This share link is incomplete or broken. Ask for the link again.");
    }
  }

  // ---------- wiring ----------
  $('composer').addEventListener('submit', onSend);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); onSend(); } });
  document.querySelectorAll('[data-prompt]').forEach((b) => b.addEventListener('click', () => { S.state = null; input.value = b.dataset.prompt; input.focus(); }));
  document.querySelectorAll('button[data-tweak]').forEach((b) => b.addEventListener('click', () => { input.value = b.dataset.tweak; onSend(); }));
  document.querySelectorAll('[data-step]').forEach((b) => b.addEventListener('click', () => {
    const key = b.dataset.step === 'days' ? 'days' : 'people';
    S.form[key] = Math.min(30, Math.max(1, S.form[key] + Number(b.dataset.delta)));
    syncForm(true);
  }));
  $('budgetInput').addEventListener('input', (e) => { S.form.budget = e.target.value; $('replanButton').disabled = S.running; });
  $('startInput').addEventListener('change', (e) => { S.form.start = e.target.value; syncForm(true); });
  document.querySelectorAll('.pace button').forEach((b) => b.addEventListener('click', () => { S.form.pace = b.dataset.pace; syncForm(true); }));
  $('tripForm').addEventListener('submit', (e) => { e.preventDefault(); replan(); });
  $('replanButton').addEventListener('click', replan);
  $('liveButton').addEventListener('click', checkLive);
  $('undoButton').addEventListener('click', undo);
  $('shareButton').addEventListener('click', sharePlan);
  $('copyLink').addEventListener('click', copyShareLink);
  loadStatus();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', openSharedPlan); else openSharedPlan();
}
