/* TravelMate frontend: chat with the crew, then show each agent's result as a card. */
{
  const $ = (id) => document.getElementById(id);
  const input = $('request');
  const sendButton = $('parseButton');
  let running = false;

  // ---------- small helpers ----------
  // h('div', {class: 'x'}, 'text', childNode): every string becomes a text node (never HTML).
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
    if (n === null) return 'Price not available';
    if (currency === 'INR') return `₹${Math.round(n).toLocaleString('en-IN')}`;
    return `${currency} ${Math.round(n).toLocaleString()}`;
  }
  function formatDate(raw) {
    if (!raw) return null;
    const d = new Date(`${raw}T00:00:00`);
    return Number.isNaN(d.getTime()) ? null : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  }
  function toast(message) {
    const el = $('toast'); el.textContent = message; el.classList.add('show');
    clearTimeout(toast.timer); toast.timer = setTimeout(() => el.classList.remove('show'), 3600);
  }
  function safeHttps(url) {
    try { const u = new URL(url); return u.protocol === 'https:' ? u.href : null; } catch { return null; }
  }
  async function postJSON(path, body) {
    const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    let data = {};
    try { data = await response.json(); } catch { /* non-JSON error page */ }
    if (!response.ok) {
      const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join('; ') : data.detail;
      throw new Error(detail || `The server answered ${response.status}. Try again in a moment.`);
    }
    return data;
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
      el.classList.toggle('off', !s.ready);
      el.querySelector('span').textContent = !s.ready ? 'Crew offline' : (s.ai_enabled ? 'Crew online, AI assist on' : 'Crew online, no AI key needed');
    } catch {
      el.classList.add('off'); el.querySelector('span').textContent = 'Crew offline';
    }
  }

  // ---------- chat ----------
  function addMessage(kind, ...content) {
    const box = $('messages');
    const msg = h('div', { class: `msg ${kind}` }, ...content);
    box.append(msg);
    box.scrollTop = box.scrollHeight;
    return msg;
  }

  // ---------- 1. trip brief ----------
  function renderBrief(state) {
    const c = state.constraints || {};
    $('briefTitle').textContent = c.destination || 'Where to?';
    $('briefRoute').textContent = c.origin ? `Leaving from ${c.origin}` : 'Starting city not given yet';
    const dates = c.start_date
      ? `${formatDate(c.start_date)}${c.end_date ? ` to ${formatDate(c.end_date)}` : ''}`
      : (monthFromAssumptions(state) || 'Flexible');
    const facts = [
      ['Days', c.duration_days || 'Not set'],
      ['Travellers', c.group_size || 1],
      ['Budget', num(c.budget_total) !== null ? money(c.budget_total, c.budget_currency || 'INR') : 'Not set'],
      ['When', dates],
    ];
    $('briefFacts').replaceChildren(...facts.map(([k, v]) => h('div', null, h('dt', null, k), h('dd', { class: String(v).length > 6 ? 'long' : null }, v))));
    const tags = [...(c.interests || []), c.pace && c.pace !== 'balanced' ? `${c.pace} pace` : null].filter(Boolean);
    $('briefInterests').replaceChildren(...tags.map((t) => h('span', null, t)));
    const todo = (state.missing_info || []).map((m) => String(m).replaceAll('_', ' '));
    const asks = (state.clarifying_questions || []).slice(0, 3);
    $('briefTodo').replaceChildren(
      ...(todo.length ? [h('p', null, 'Still to decide'), h('ul', null, todo.map((t) => h('li', null, t)))] : []),
      ...(asks.length ? [h('p', null, 'Questions from the crew'), h('ul', null, asks.map((q) => h('li', null, q)))] : []));
  }
  function monthFromAssumptions(state) {
    const hit = (state.assumptions || []).find((a) => /understood as|interpreted as/i.test(a));
    const m = hit && hit.match(/(January|February|March|April|May|June|July|August|September|October|November|December) \d{4}/);
    return m ? m[0] : null;
  }

  // ---------- 2. transport + stays ----------
  function renderTransport(result, state) {
    $('transportLoading').classList.add('hidden');
    $('staysLoading').classList.add('hidden');
    const c = state.constraints || {};
    const options = (result.transport_options || []).filter((o) => num(o.estimated_cost) !== null || o.summary);
    const withDistance = options.find((o) => num(o.distance_km) !== null);
    const routeBits = [`${c.origin} to ${c.destination}`];
    if (withDistance) {
      routeBits.push(`about ${Math.round(withDistance.distance_km).toLocaleString('en-IN')} km by road`);
      if (num(withDistance.duration_minutes)) routeBits.push(`${Math.round(withDistance.duration_minutes / 6) / 10} hours driving`);
    }
    $('transportRoute').textContent = routeBits.join(', ');

    const list = $('transportOptions'); list.replaceChildren();
    const costs = options.map((o) => num(o.estimated_cost)).filter((v) => v !== null);
    const max = Math.max(...costs, 1); const min = Math.min(...costs);
    for (const o of options) {
      const cost = num(o.estimated_cost);
      list.append(h('li', null,
        h('div', { class: 'mode-top' },
          h('b', null, o.mode, cost !== null && cost === min ? h('span', { class: 'flag' }, 'Lowest') : null,
            o.preference_match ? h('span', { class: 'flag alt' }, 'Your pick') : null),
          h('strong', null, money(cost, o.currency))),
        cost !== null ? h('div', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: `width:${Math.max(6, (cost / max) * 100)}%` })) : null,
        o.summary ? h('small', null, o.summary) : null));
    }
    const empty = $('transportEmpty');
    empty.classList.toggle('hidden', options.length > 0);
    empty.textContent = result.status === 'unavailable'
      ? 'Map services did not answer, so there are no route estimates yet. Try again in a minute.'
      : 'No route estimate is available for this trip.';

    const stays = (result.stay_options || []);
    const stack = $('stayOptions'); stack.replaceChildren();
    for (const s of stays) {
      const cat = String(s.category || '').toLowerCase();
      const kind = cat.includes('hostel') ? 'hostel' : cat.includes('guest') ? 'guest' : cat.includes('hotel') ? 'hotel' : 'other';
      const link = safeHttps(s.booking_url);
      stack.append(h('article', { class: `stay ${kind}` },
        h('div', { class: 'stay-top' }, h('h3', null, s.name),
          num(s.estimated_nightly_cost) !== null ? h('span', { class: 'price' }, `${money(s.estimated_nightly_cost, s.currency)}/night`) : null),
        h('p', null, [s.category, s.area].filter(Boolean).join(', ')),
        num(s.estimated_total) !== null ? h('p', null, `About ${money(s.estimated_total, s.currency)} for the whole stay`) : null,
        link ? h('p', null, h('a', { href: link, target: '_blank', rel: 'noopener noreferrer' }, cat.includes('search') ? 'Search the map' : 'Visit website')) : null));
    }
    const sEmpty = $('staysEmpty');
    sEmpty.classList.toggle('hidden', stays.length > 0);
    sEmpty.textContent = result.status === 'unavailable'
      ? 'Map services did not answer, so no places to stay are listed yet.'
      : 'No named places to stay were found near this destination on OpenStreetMap.';
  }

  // ---------- 3. days ----------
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
    const picker = $('dayPicker'); picker.replaceChildren();
    days.forEach((d, i) => {
      const pct = Math.round(((num(d.daily_estimated_cost) || 0) / maxCost) * 100);
      picker.append(h('button', { class: 'day-btn', role: 'tab', type: 'button', 'aria-selected': i === 0 ? 'true' : 'false', 'data-i': i, onclick: () => selectDay(days, i) },
        h('span', { class: 'ring', style: `--p:${pct}` }, h('span', null, d.day)),
        h('small', null, formatDate(d.date) || `Day ${d.day}`)));
    });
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
    if (d.lunch_break) items.splice(lunchIndex(d), 0, h('li', null, h('time', null, d.lunch_break.split('-')[0]), h('div', { class: 'lunch' }, 'Lunch break')));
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
  function lunchIndex(d) {
    const start = (d.lunch_break || '').split('-')[0];
    const i = (d.activities || []).findIndex((a) => (a.start_time || '') >= start);
    return i === -1 ? (d.activities || []).length : i;
  }

  // ---------- 4. spend ----------
  function renderSpend(state, sight) {
    const c = state.constraints || {};
    const inr = String(c.budget_currency || 'INR').toUpperCase() === 'INR';
    const parts = [
      ['Getting there', num(state.transport?.total_cost), '#F2876A'],
      ['Stay', num(state.stay?.total_cost), '#F5C84B'],
      ['Sightseeing', num(sight?.total_estimated_cost), '#6F6AF2'],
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
    const legend = parts.map(([label, v, color]) => h('li', null, h('i', { style: `background:${color}` }), h('span', null, label), h('b', null, v === null ? 'No estimate' : money(v))));
    if (budget) legend.push(h('li', null, h('i', { style: 'background:#FFFFFF' }), h('span', null, 'Left for food and extras'), h('b', null, money(Math.max(0, budget - total)))));
    $('spendLegend').replaceChildren(...legend);
    const note = $('spendNote');
    note.classList.toggle('over', Boolean(budget && total > budget));
    note.textContent = !budget
      ? (inr ? 'Add a budget to see how much is left for food and extras.' : `Estimates are in rupees, so they are not compared with your ${c.budget_currency} budget.`)
      : total > budget
        ? `These estimates are ${money(total - budget)} over budget before food. Try the cheapest route or a hostel.`
        : parts.slice(0, 2).some(([, v]) => v === null)
          ? 'Route or stay prices are missing, so this total is incomplete. Food and shopping are not included.'
          : 'Uses the lowest route and stay estimates. Food and shopping are not included.';
  }

  // ---------- notes ----------
  function renderNotes(state, transport, sight) {
    const notes = [...(state.assumptions || []), ...(transport?.notes || []), ...(sight?.agent_notes || [])];
    $('notesList').replaceChildren(...[...new Set(notes)].map((n) => h('li', null, n)));
    $('stateJson').textContent = JSON.stringify(state, null, 2);
  }

  // ---------- the crew pipeline ----------
  function resetResults() {
    $('results').classList.add('hidden');
    for (const id of ['transportLoading', 'staysLoading', 'daysLoading']) $(id).classList.remove('hidden');
    for (const id of ['transportOptions', 'stayOptions', 'dayPicker', 'dayDetail']) $(id).replaceChildren();
    for (const id of ['transportEmpty', 'staysEmpty', 'daysEmpty']) $(id).classList.add('hidden');
    $('transportRoute').textContent = ''; $('daysSource').textContent = '';
    for (const a of ['intake', 'transport', 'sightseeing']) setAgent(a, 'idle');
  }
  function setBusy(busy) {
    running = busy;
    sendButton.disabled = busy;
    sendButton.classList.toggle('busy', busy);
    sendButton.setAttribute('aria-label', busy ? 'Planning your trip' : 'Plan my trip');
  }

  async function planTrip(event) {
    event?.preventDefault();
    if (running) return;
    const text = input.value.trim();
    if (text.length < 5) {
      toast('Tell me a little more: where, how many days and your budget.');
      input.focus();
      return;
    }
    resetResults();
    setBusy(true);
    addMessage('user', text);
    input.value = '';

    let state;
    try {
      setAgent('intake', 'working');
      state = (await postJSON('/api/intake', { request: text })).trip_state;
    } catch (error) {
      setAgent('intake', 'error');
      addMessage('error', `I couldn't read that trip: ${error.message}`);
      setBusy(false);
      return;
    }
    const c = state.constraints || {};
    setAgent('intake', state.ready_for_planning ? 'done' : 'warn');
    const summary = [c.duration_days ? `${c.duration_days} days` : null, c.destination ? `in ${c.destination}` : null,
      c.origin ? `from ${c.origin}` : null, `for ${c.group_size || 1}`].filter(Boolean).join(' ');
    const questions = (state.clarifying_questions || []).slice(0, 4);
    addMessage('agent', c.destination ? `Got it: ${summary}. Passing it to the crew.` : "I didn't catch a destination yet.",
      questions.length ? h('div', { class: 'ask' }, questions.map((q) => h('span', null, q))) : null);
    renderBrief(state);
    $('results').classList.remove('hidden');
    renderNotes(state);

    // Transport & stay
    let transport = null;
    if (c.origin && c.destination) {
      try {
        setAgent('transport', 'working');
        const res = await postJSON('/api/transport-stay', { trip_state: state });
        transport = res.result || {};
        state = res.trip_state || state;
        renderTransport(transport, state);
        setAgent('transport', transport.status === 'ok' ? 'done' : 'warn', transport.status === 'ok' ? 'Done' : 'Partial');
      } catch (error) {
        setAgent('transport', 'error');
        renderTransport({ status: 'unavailable' }, state);
        addMessage('error', `Transport & stay is unavailable right now: ${error.message}`);
      }
    } else {
      setAgent('transport', 'warn');
      renderTransport({ status: 'needs_input' }, state);
      $('transportEmpty').textContent = 'Tell me which city you are leaving from to compare buses, trains and flights.';
      $('staysEmpty').textContent = 'Places to stay appear once the destination and starting city are known.';
    }

    // Sightseeing & route
    let sight = null;
    try {
      setAgent('sightseeing', 'working');
      const res = await postJSON('/api/sightseeing', { trip_state: state });
      sight = res.result || {};
      state = res.trip_state || state;
      renderDays(sight);
      setAgent('sightseeing', sight.status === 'ok' ? (sight.data_source === 'generic_fallback' ? 'warn' : 'done') : 'warn',
        sight.status === 'ok' ? (sight.data_source === 'generic_fallback' ? 'General ideas' : 'Done') : 'Needs info');
    } catch (error) {
      setAgent('sightseeing', 'error');
      renderDays({ status: 'error', agent_notes: [`The day planner is unavailable right now: ${error.message}`] });
    }

    renderSpend(state, sight);
    renderNotes(state, transport, sight);
    if (sight?.status === 'ok') addMessage('agent', `Your ${sight.daily_itinerary.length}-day plan is ready below. Every price is an estimate.`);
    setBusy(false);
    $('results').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  // ---------- wiring ----------
  $('composer').addEventListener('submit', planTrip);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); planTrip(); } });
  document.querySelectorAll('[data-prompt]').forEach((b) => b.addEventListener('click', () => { input.value = b.dataset.prompt; input.focus(); }));
  loadStatus();
}
