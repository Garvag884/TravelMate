/* TravelMate frontend: chat with the crew, edit the trip, pick options, check live prices. */
{
  const $ = (id) => document.getElementById(id);
  const input = $('request');
  const sendButton = $('parseButton');

  // Everything the page knows about the current trip.
  const S = {
    state: null,            // shared TripState from the backend
    transport: null,        // Transport & Stay agent result
    sight: null,            // Sightseeing agent result
    live: null,             // live prices answer
    sel: { transport: null, stay: null },   // {kind: 'est' | 'live', i}
    form: { days: 1, people: 1, budget: '', start: '', pace: 'balanced' },
    liveEnabled: false,
    quota: null,
    running: false,
  };

  // ---------- helpers ----------
  // h('div', {class: 'x'}, 'text', node): strings always become text nodes (never HTML).
  function h(tag, props, ...children) {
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
  function money(value, currency = 'INR') {
    const n = num(value);
    if (n === null) return 'No price';
    return currency === 'INR' ? `₹${Math.round(n).toLocaleString('en-IN')}` : `${currency} ${Math.round(n).toLocaleString()}`;
  }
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
    clearTimeout(toast.timer); toast.timer = setTimeout(() => el.classList.remove('show'), 3800);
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
  // Makes a list item behave like a radio button (click, Enter or Space selects it).
  function radio(node, selected, onPick) {
    node.setAttribute('role', 'radio');
    node.setAttribute('tabindex', '0');
    node.setAttribute('aria-checked', selected ? 'true' : 'false');
    node.addEventListener('click', (e) => { if (e.target.closest('a')) return; onPick(); });
    node.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(); } });
    return node;
  }

  // ---------- crew status ----------
  const AGENT_TEXT = { idle: 'Ready', working: 'Working', done: 'Done', warn: 'Needs info', error: 'Unavailable' };
  function setAgent(name, state, text) {
    const pill = document.querySelector(`[data-agent="${name}"] .pill`);
    if (!pill) return;
    pill.className = `pill ${state === 'idle' ? '' : state === 'error' ? 'warn' : state}`.trim();
    pill.textContent = text || AGENT_TEXT[state];
  }
  async function loadStatus() {
    const el = $('apiStatus');
    try {
      const s = await (await fetch('/api/status')).json();
      S.liveEnabled = Boolean(s.live_prices);
      S.quota = s.live_quota || null;
      el.classList.toggle('off', !s.ready);
      el.querySelector('span').textContent = !s.ready ? 'Crew offline'
        : S.liveEnabled ? 'Crew online, live prices on' : 'Crew online, estimates only';
    } catch {
      el.classList.add('off'); el.querySelector('span').textContent = 'Crew offline';
    }
    updateLiveBar();
  }

  // ---------- chat ----------
  function addMessage(kind, ...content) {
    const box = $('messages');
    box.append(h('div', { class: `msg ${kind}` }, ...content));
    box.scrollTop = box.scrollHeight;
  }

  // ---------- trip brief (editable) ----------
  function monthFromAssumptions(state) {
    const hit = (state.assumptions || []).find((a) => /understood as|interpreted as/i.test(a));
    const m = hit && hit.match(/(January|February|March|April|May|June|July|August|September|October|November|December) (\d{4})/);
    return m ? { label: m[0], iso: isoDate(new Date(`${m[1]} 1, ${m[2]}`)) } : null;
  }
  function fillForm(state) {
    const c = state.constraints || {};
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
  function renderBrief(state) {
    const c = state.constraints || {};
    $('briefTitle').textContent = c.destination || 'Where to?';
    const month = !c.start_date && monthFromAssumptions(state);
    $('briefRoute').textContent = [c.origin ? `Leaving from ${c.origin}` : 'Starting city not given yet', month ? `sometime in ${month.label}` : null].filter(Boolean).join(', ');
    const tags = [...(c.interests || [])];
    $('briefInterests').replaceChildren(...tags.map((t) => h('span', null, t)));
    const todo = (state.missing_info || []).map((m) => String(m).replaceAll('_', ' '));
    const asks = (state.clarifying_questions || []).slice(0, 3);
    $('briefTodo').replaceChildren(
      ...(todo.length ? [h('p', null, 'Still to decide'), h('ul', null, todo.map((t) => h('li', null, t)))] : []),
      ...(asks.length ? [h('p', null, 'Questions from the crew'), h('ul', null, asks.map((q) => h('li', null, q)))] : []));
  }
  function editedState() {
    const state = JSON.parse(JSON.stringify(S.state));
    const c = state.constraints = state.constraints || {};
    c.duration_days = S.form.days;
    c.group_size = S.form.people;
    c.budget_total = num(S.form.budget);
    if (c.budget_total !== null) c.budget_currency = c.budget_currency || 'INR';
    c.pace = S.form.pace;
    c.start_date = S.form.start || null;
    c.end_date = S.form.start ? addDays(S.form.start, S.form.days - 1) : null;
    delete state.transport; delete state.stay; delete state.sightseeing;
    return state;
  }

  // ---------- transport ----------
  function transportCost(sel) {
    if (!sel) return null;
    if (sel.kind === 'live') return num(S.live?.flights?.options?.[sel.i]?.total_price);
    return num(S.transport?.transport_options?.[sel.i]?.estimated_cost);
  }
  function stayCost(sel) {
    if (!sel) return null;
    if (sel.kind === 'live') return num(S.live?.hotels?.options?.[sel.i]?.total_price);
    return num(S.transport?.stay_options?.[sel.i]?.estimated_total);
  }
  function pick(kind, sel) {
    S.sel[kind] = sel;
    renderTransport(); renderStays(); renderSpend();
  }
  function cheapest(list, field) {
    let best = null;
    (list || []).forEach((o, i) => { const v = num(o[field]); if (v !== null && (best === null || v < num(list[best][field]))) best = i; });
    return best;
  }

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
    $('transportRoute').textContent = routeBits.join(', ');

    // Live flights
    const lf = S.live?.flights;
    const liveBox = $('liveFlights');
    liveBox.classList.toggle('hidden', !lf);
    if (lf) {
      const when = [formatDate(lf.outbound_date), lf.return_date ? formatDate(lf.return_date) : null].filter(Boolean).join(' to ');
      $('liveFlightsHead').replaceChildren(h('span', { class: 'dot', 'aria-hidden': 'true' }),
        lf.status === 'ok' ? `Live on Google Flights, ${lf.trip_type}, ${when}` : 'Live flights');
      const list = $('liveFlightList'); list.replaceChildren();
      const min = Math.min(...(lf.options || []).map((o) => o.total_price));
      (lf.options || []).forEach((o, i) => {
        const selected = S.sel.transport?.kind === 'live' && S.sel.transport.i === i;
        list.append(radio(h('li', null,
          h('div', { class: 'mode-top' },
            h('b', null, o.airline_logo ? h('img', { class: 'logo-sm', src: o.airline_logo, alt: '', referrerpolicy: 'no-referrer', loading: 'lazy', onerror: (e) => e.target.remove() }) : null,
              o.airline, o.total_price === min ? h('span', { class: 'flag live' }, 'Cheapest') : null),
            h('strong', null, money(o.total_price))),
          h('small', null, `${timeOf(o.departs)} to ${timeOf(o.arrives)}, ${o.duration || ''}, ${o.stops ? `${o.stops} stop${o.stops > 1 ? 's' : ''}` : 'nonstop'}`),
          h('small', null, `${money(o.price_per_person)} per person × ${lf.travelers}${o.flight_numbers?.length ? `, ${o.flight_numbers.join(' + ')}` : ''}`)),
        selected, () => pick('transport', { kind: 'live', i })));
      });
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

    // Estimated modes
    const list = $('transportOptions'); list.replaceChildren();
    const costs = options.map((o) => num(o.estimated_cost)).filter((v) => v !== null);
    const max = Math.max(...costs, 1); const min = Math.min(...costs);
    options.forEach((o, i) => {
      const cost = num(o.estimated_cost);
      const selected = S.sel.transport?.kind === 'est' && S.sel.transport.i === i;
      list.append(radio(h('li', null,
        h('div', { class: 'mode-top' },
          h('b', null, o.mode, cost !== null && cost === min ? h('span', { class: 'flag' }, 'Lowest estimate') : null,
            o.preference_match ? h('span', { class: 'flag alt' }, 'Your pick') : null),
          h('strong', null, money(cost, o.currency))),
        cost !== null ? h('div', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: `width:${Math.max(6, (cost / max) * 100)}%` })) : null,
        o.summary ? h('small', null, o.summary) : null),
      selected, () => pick('transport', { kind: 'est', i })));
    });
    const empty = $('transportEmpty');
    const showEmpty = !options.length && !(lf && lf.options?.length);
    empty.classList.toggle('hidden', !showEmpty);
    empty.textContent = !c.origin ? 'Tell me which city you are leaving from to compare buses, trains and flights.'
      : result.status === 'unavailable' ? 'Map services did not answer, so there are no route estimates yet. Try again in a minute.'
        : 'No route estimate is available for this trip.';
  }

  // ---------- stays ----------
  function renderStays() {
    $('staysLoading').classList.add('hidden');
    const lh = S.live?.hotels;
    $('liveHotels').classList.toggle('hidden', !lh);
    if (lh) {
      $('liveHotelsHead').replaceChildren(h('span', { class: 'dot', 'aria-hidden': 'true' }),
        lh.status === 'ok' ? `Live on Google Hotels, ${lh.nights} night${lh.nights > 1 ? 's' : ''} from ${formatDate(lh.check_in)}` : (lh.message || 'No live hotel prices.'));
      const stack = $('liveHotelList'); stack.replaceChildren();
      (lh.options || []).forEach((o, i) => {
        const selected = S.sel.stay?.kind === 'live' && S.sel.stay.i === i;
        const link = safeHttps(o.link);
        stack.append(radio(h('article', { class: 'stay live' },
          h('div', { class: 'stay-top' }, h('h3', null, o.name), h('span', { class: 'price' }, `${money(o.price_per_night)}/night`)),
          h('p', { class: 'meta' }, [o.hotel_class || o.type, o.rating ? `rated ${o.rating}${o.reviews ? ` (${Number(o.reviews).toLocaleString('en-IN')} reviews)` : ''}` : null].filter(Boolean).join(', ')),
          h('p', null, `About ${money(o.total_price)} for the stay${lh.rooms_assumed > 1 ? ` (${lh.rooms_assumed} rooms)` : ''}`),
          link ? h('p', null, h('a', { href: link, target: '_blank', rel: 'noopener noreferrer' }, 'Hotel website')) : null),
        selected, () => pick('stay', { kind: 'live', i })));
      });
    }
    const stays = S.transport?.stay_options || [];
    const stack = $('stayOptions'); stack.replaceChildren();
    stays.forEach((s, i) => {
      const cat = String(s.category || '').toLowerCase();
      const kind = cat.includes('hostel') ? 'hostel' : cat.includes('guest') ? 'guest' : cat.includes('hotel') ? 'hotel' : 'other';
      const link = safeHttps(s.booking_url);
      const selected = S.sel.stay?.kind === 'est' && S.sel.stay.i === i;
      stack.append(radio(h('article', { class: `stay ${kind}` },
        h('div', { class: 'stay-top' }, h('h3', null, s.name),
          num(s.estimated_nightly_cost) !== null ? h('span', { class: 'price' }, `about ${money(s.estimated_nightly_cost, s.currency)}/night`) : null),
        h('p', null, [s.category, s.area].filter(Boolean).join(', ')),
        num(s.estimated_total) !== null ? h('p', null, `Estimated ${money(s.estimated_total, s.currency)} for the stay`) : null,
        link ? h('p', null, h('a', { href: link, target: '_blank', rel: 'noopener noreferrer' }, cat.includes('search') ? 'Search the map' : 'Visit website')) : null),
      selected, () => pick('stay', { kind: 'est', i })));
    });
    const empty = $('staysEmpty');
    empty.classList.toggle('hidden', stays.length > 0 || Boolean(lh?.options?.length));
    empty.textContent = !S.state?.constraints?.origin ? 'Places to stay appear once the destination and starting city are known.'
      : S.transport?.status === 'unavailable' ? 'Map services did not answer, so no places to stay are listed yet.'
        : 'No named places to stay were found near this destination on OpenStreetMap.';
  }

  // ---------- live prices ----------
  function liveStart() {
    if (S.form.start) return S.form.start;
    if (S.state?.constraints?.start_date) return S.state.constraints.start_date;
    return '';
  }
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
      button.disabled = true; hint.textContent = 'Pick a start date in the trip brief to check live flight and hotel prices.';
    } else if (left === 0) {
      button.disabled = true; hint.textContent = "Today's free live checks are used up. Saved results still show.";
    } else {
      button.disabled = S.running;
      button.textContent = `Check live prices for ${formatDate(start)}`;
      hint.textContent = left !== null ? `Free plan: ${left} live search${left === 1 ? '' : 'es'} left today. Each check uses up to 2.` : '';
    }
  }
  async function checkLive() {
    const start = liveStart();
    if (!S.state || !start) return;
    const button = $('liveButton');
    button.disabled = true; button.classList.add('busy');
    try {
      const state = editedState();
      const res = await postJSON('/api/live-prices', { trip_state: state, start_date: start });
      S.quota = res.quota || S.quota;
      if (res.status === 'not_configured') { S.liveEnabled = false; toast(res.message); return; }
      S.live = res;
      const f = cheapest(res.flights?.options, 'total_price');
      const s = cheapest(res.hotels?.options, 'total_price');
      if (f !== null) S.sel.transport = { kind: 'live', i: f };
      if (s !== null) S.sel.stay = { kind: 'live', i: s };
      renderTransport(); renderStays(); renderSpend(); renderNotes();
      const got = [f !== null ? 'flights' : null, s !== null ? 'hotels' : null].filter(Boolean);
      toast(got.length ? `Live ${got.join(' and ')} added. Trip spend now uses the cheapest live prices.` : (res.flights?.message || res.hotels?.message || 'No live prices found for those dates.'));
    } catch (error) {
      toast(error.message);
    } finally {
      button.classList.remove('busy');
      updateLiveBar();
    }
  }

  // ---------- days ----------
  function renderDays(result) {
    $('daysLoading').classList.add('hidden');
    const days = result.daily_itinerary || [];
    const badge = $('daysSource');
    const src = String(result.data_source || '');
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
    const maxCost = Math.max(...days.map((d) => num(d.daily_estimated_cost) || 0), 1);
    $('dayPicker').replaceChildren(...days.map((d, i) => {
      const pct = Math.round(((num(d.daily_estimated_cost) || 0) / maxCost) * 100);
      return h('button', { class: 'day-btn', role: 'tab', type: 'button', 'aria-selected': i === 0 ? 'true' : 'false', onclick: () => selectDay(days, i) },
        h('span', { class: 'ring', style: `--p:${pct}` }, h('span', null, d.day)),
        h('small', null, formatDate(d.date) || `Day ${d.day}`));
    }));
    selectDay(days, 0);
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
          a.opening_hours ? h('span', null, `Open ${a.opening_hours}`) : null));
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
      ? h('div', { class: 'alts' }, h('p', null, 'Swap ideas nearby'), h('div', null, d.alternatives.map((a) => h('span', null, a))))
      : null;
    $('dayDetail').replaceChildren(
      h('div', null, h('h3', null, d.theme || `Day ${d.day}`), h('p', { class: 'areas' }, (d.areas || []).join(', ') || 'Open day'), h('ol', { class: 'timeline' }, items)),
      h('div', { class: 'side' },
        h('div', { class: 'day-sum' }, h('span', null, `Day ${d.day} estimate for the group`), h('strong', null, money(d.daily_estimated_cost)), chart, labels),
        alts));
  }

  // ---------- spend ----------
  function renderSpend() {
    const c = S.state?.constraints || {};
    const inr = String(c.budget_currency || 'INR').toUpperCase() === 'INR';
    const parts = [
      ['Getting there', transportCost(S.sel.transport), '#F2876A', S.sel.transport?.kind === 'live'],
      ['Stay', stayCost(S.sel.stay), '#F5C84B', S.sel.stay?.kind === 'live'],
      ['Sightseeing', num(S.sight?.total_estimated_cost), '#6F6AF2', false],
    ];
    const known = parts.filter(([, v]) => v !== null);
    const total = known.reduce((s, [, v]) => s + v, 0);
    const budget = inr ? num(c.budget_total) : null;
    const scale = Math.max(budget || 0, total, 1);
    const R = 80, C = 2 * Math.PI * R;
    let offset = 0;
    const arcs = [`<circle cx="100" cy="100" r="${R}" fill="none" stroke="#FFFFFF" stroke-width="26"/>`];
    for (const [, v, color] of known) {
      const len = (v / scale) * C;
      arcs.push(`<circle cx="100" cy="100" r="${R}" fill="none" stroke="${color}" stroke-width="26" stroke-dasharray="${len} ${C - len}" stroke-dashoffset="${-offset}"/>`);
      offset += len;
    }
    $('gauge').innerHTML = arcs.join(''); // numbers and fixed colours only
    $('spendTotal').textContent = money(total);
    $('spendOf').textContent = budget ? `of ${money(budget)} budget` : 'estimated so far';
    const legend = parts.map(([label, v, color, live]) => h('li', null, h('i', { style: `background:${color}` }),
      h('span', null, label, live ? h('em', null, 'Live') : null), h('b', null, v === null ? 'Not chosen' : money(v))));
    if (budget) legend.push(h('li', null, h('i', { style: 'background:#FFFFFF' }), h('span', null, 'Left for food and extras'), h('b', null, money(Math.max(0, budget - total)))));
    $('spendLegend').replaceChildren(...legend);
    const note = $('spendNote');
    note.classList.toggle('over', Boolean(budget && total > budget));
    note.textContent = !budget
      ? (inr ? 'Add a budget in the trip brief to see what is left for food and extras.' : `Estimates are in rupees, so they are not compared with your ${c.budget_currency} budget.`)
      : total > budget
        ? `${money(total - budget)} over budget before food. Tap a cheaper route or stay to bring it down.`
        : parts.slice(0, 2).some(([, v]) => v === null)
          ? 'Route or stay is missing, so this total is incomplete. Food and shopping are not included.'
          : 'Tap any route or stay to swap it in. Food and shopping are not included.';
  }

  // ---------- notes ----------
  function renderNotes() {
    const notes = [...(S.state?.assumptions || []), ...(S.transport?.notes || []), ...(S.sight?.agent_notes || [])];
    if (S.live?.flights?.message) notes.push(S.live.flights.message);
    if (S.live?.hotels?.message) notes.push(S.live.hotels.message);
    $('notesList').replaceChildren(...[...new Set(notes)].map((n) => h('li', null, n)));
    $('stateJson').textContent = JSON.stringify(S.state, null, 2);
  }

  // ---------- the crew pipeline ----------
  function setBusy(busy) {
    S.running = busy;
    sendButton.disabled = busy;
    sendButton.classList.toggle('busy', busy);
    sendButton.setAttribute('aria-label', busy ? 'Planning your trip' : 'Plan my trip');
    $('replanButton').disabled = true;
    updateLiveBar();
  }
  function showLoading() {
    for (const id of ['transportLoading', 'staysLoading', 'daysLoading']) $(id).classList.remove('hidden');
    for (const id of ['transportOptions', 'stayOptions', 'dayPicker', 'dayDetail', 'liveFlightList', 'liveHotelList']) $(id).replaceChildren();
    for (const id of ['transportEmpty', 'staysEmpty', 'daysEmpty', 'liveFlights', 'liveHotels', 'estimatesHead']) $(id).classList.add('hidden');
    $('transportRoute').textContent = ''; $('daysSource').textContent = '';
  }

  // Runs Transport & Stay, then Sightseeing, for the current S.state.
  async function runCrew() {
    showLoading();
    S.transport = null; S.sight = null; S.live = null; S.sel = { transport: null, stay: null };
    let state = S.state;
    const c = state.constraints || {};
    if (c.origin && c.destination) {
      try {
        setAgent('transport', 'working');
        const res = await postJSON('/api/transport-stay', { trip_state: state });
        S.transport = res.result || {};
        state = res.trip_state || state;
        const t = cheapest(S.transport.transport_options, 'estimated_cost');
        const s = cheapest(S.transport.stay_options, 'estimated_total');
        if (t !== null) S.sel.transport = { kind: 'est', i: t };
        if (s !== null) S.sel.stay = { kind: 'est', i: s };
        setAgent('transport', S.transport.status === 'ok' ? 'done' : 'warn', S.transport.status === 'ok' ? 'Done' : 'Partial');
      } catch (error) {
        setAgent('transport', 'error');
        S.transport = { status: 'unavailable' };
        addMessage('error', `Transport & stay is unavailable right now: ${error.message}`);
      }
    } else {
      setAgent('transport', 'warn');
      S.transport = { status: 'needs_input' };
    }
    S.state = state;
    renderTransport(); renderStays();

    try {
      setAgent('sightseeing', 'working');
      const res = await postJSON('/api/sightseeing', { trip_state: S.state });
      S.sight = res.result || {};
      S.state = res.trip_state || S.state;
      renderDays(S.sight);
      const generic = S.sight.data_source === 'generic_fallback';
      setAgent('sightseeing', S.sight.status === 'ok' ? (generic ? 'warn' : 'done') : 'warn',
        S.sight.status === 'ok' ? (generic ? 'General ideas' : 'Done') : 'Needs info');
    } catch (error) {
      setAgent('sightseeing', 'error');
      S.sight = { status: 'error', agent_notes: [`The day planner is unavailable right now: ${error.message}`] };
      renderDays(S.sight);
    }
    renderSpend(); renderNotes();
  }

  async function planTrip(event) {
    event?.preventDefault();
    if (S.running) return;
    const text = input.value.trim();
    if (text.length < 5) { toast('Tell me a little more: where, how many days and your budget.'); input.focus(); return; }
    setBusy(true);
    $('results').classList.add('hidden');
    for (const a of ['intake', 'transport', 'sightseeing']) setAgent(a, 'idle');
    addMessage('user', text);
    input.value = '';
    try {
      setAgent('intake', 'working');
      S.state = (await postJSON('/api/intake', { request: text })).trip_state;
    } catch (error) {
      setAgent('intake', 'error');
      addMessage('error', `I couldn't read that trip: ${error.message}`);
      setBusy(false);
      return;
    }
    const c = S.state.constraints || {};
    setAgent('intake', S.state.ready_for_planning ? 'done' : 'warn');
    const summary = [c.duration_days ? `${c.duration_days} days` : null, c.destination ? `in ${c.destination}` : null,
      c.origin ? `from ${c.origin}` : null, `for ${c.group_size || 1}`].filter(Boolean).join(' ');
    const questions = (S.state.clarifying_questions || []).slice(0, 4);
    addMessage('agent', c.destination ? `Got it: ${summary}. Passing it to the crew. You can adjust anything in the trip brief.` : "I didn't catch a destination yet.",
      questions.length ? h('div', { class: 'ask' }, questions.map((q) => h('span', null, q))) : null);
    fillForm(S.state);
    renderBrief(S.state);
    $('results').classList.remove('hidden');
    await runCrew();
    if (S.sight?.status === 'ok') addMessage('agent', `Your ${S.sight.daily_itinerary.length}-day plan is ready below. Tap a route or a stay to change the total.`);
    setBusy(false);
    $('results').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  async function replan() {
    if (!S.state || S.running) return;
    setBusy(true);
    S.state = editedState();
    const c = S.state.constraints;
    addMessage('user', `Change it to ${c.duration_days} day${c.duration_days > 1 ? 's' : ''}, ${c.group_size} traveller${c.group_size > 1 ? 's' : ''}${c.budget_total ? `, ${money(c.budget_total)}` : ''}${c.start_date ? `, from ${formatDate(c.start_date)}` : ''}, ${c.pace} pace.`);
    renderBrief(S.state);
    await runCrew();
    addMessage('agent', 'Updated. The route, stays and days below match your changes.');
    setBusy(false);
  }

  // ---------- wiring ----------
  $('composer').addEventListener('submit', planTrip);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); planTrip(); } });
  document.querySelectorAll('[data-prompt]').forEach((b) => b.addEventListener('click', () => { input.value = b.dataset.prompt; input.focus(); }));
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
  loadStatus();
}
