const $ = (id) => document.getElementById(id);
const input = $('request');
const button = $('parseButton');
function toast(message) { const el = $('toast'); el.textContent = message; el.classList.add('show'); setTimeout(() => el.classList.remove('show'), 3200); }
function setStatus(ready) { const el = $('apiStatus'); el.classList.toggle('off', !ready); el.querySelector('span').textContent = ready ? 'INTAKE AGENT CONNECTED' : 'AI KEY NOT CONFIGURED'; }
async function getStatus() { try { const response = await fetch('/api/status'); setStatus((await response.json()).ready); } catch { setStatus(false); } }
function formatDate(raw) { if (!raw) return null; const date = new Date(`${raw}T00:00:00`); return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }); }
function renderList(id, items, emptyText) {
  const list = $(id); list.replaceChildren();
  const values = items?.length ? items : [emptyText];
  for (const value of values) { const li = document.createElement('li'); li.textContent = value; list.append(li); }
}
let lastState = null;
let parsedText = null;
// Marks the shown result as outdated: the text changed, a new parse started, or validation failed.
function markStale(message) {
  if (!lastState) return;
  lastState = null;
  for (const id of ['result', 'transportPreview', 'sightseeingPanel']) $(id).classList.add('stale');
  const pill = $('readyPill'); pill.textContent = message || 'OUTDATED · RE-RUN'; pill.classList.remove('ready'); pill.classList.add('stale-pill');
  $('planDaysButton').disabled = true;
  $('daysHint').textContent = 'Your trip description changed. Click “Understand my trip” again before planning the days.';
}
function renderState(state) {
  lastState = state;
  for (const id of ['result', 'transportPreview', 'sightseeingPanel']) $(id).classList.remove('stale');
  $('readyPill').classList.remove('stale-pill');
  const c = state.constraints || {};
  const destination = c.destination || 'Destination not set';
  const duration = c.duration_days ? `${c.duration_days} days` : 'Dates / duration needed';
  const origin = c.origin ? `from ${c.origin}` : 'origin to confirm';
  $('tripSummary').textContent = `${duration} in ${destination}, ${origin}. ${state.ready_for_planning ? 'The trip has the key details for a planning handoff.' : 'Add the essentials marked below before handing this trip to the next agents.'}`;
  const values = [
    ['Travel dates', c.start_date ? `${formatDate(c.start_date)}${c.end_date ? ` – ${formatDate(c.end_date)}` : ''}`
      : (c.travel_month ? `${new Date(`${c.travel_month}-01T00:00:00`).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })} (exact days open)` : 'Not specified')],
    ['Budget', c.budget_total ? `${c.budget_currency} ${Number(c.budget_total).toLocaleString()}` : 'Not specified'],
    ['Travelers', c.group_size || 1], ['Pace', c.pace || 'balanced'],
    ['Interests', c.interests?.length ? c.interests.join(', ') : 'Not specified'],
    ['Getting there', c.transport_preference?.length ? c.transport_preference.join(', ') : 'Flexible / not specified'],
    ['Stay preference', c.accommodation_preference || 'Not specified'],
    ['Travel vibe', c.travel_vibe || 'Not specified']
  ];
  const grid = $('detailGrid'); grid.replaceChildren();
  for (const [label, value] of values) { const card = document.createElement('div'); card.className = 'detail'; const name = document.createElement('span'); name.textContent = label; const data = document.createElement('b'); data.textContent = value; card.append(name, data); grid.append(card); }
  renderList('questionsList', state.clarifying_questions, 'No follow-up questions from this first pass. You can still change the trip request and parse it again.');
  renderList('missingList', state.missing_info, 'No essential details missing from this first pass.');
  renderList('assumptionList', state.assumptions, 'No defaults or assumptions applied.');
  $('stateJson').textContent = JSON.stringify(state, null, 2);
  const pill = $('readyPill'); pill.textContent = state.ready_for_planning ? 'READY FOR NEXT AGENTS' : 'NEEDS YOUR INPUT'; pill.classList.toggle('ready', state.ready_for_planning);
  $('result').classList.remove('hidden');
  const transportPreview = $('transportPreview');
  if (c.destination) {
    const route = c.origin ? `${c.origin} → ${c.destination}` : `Destination: ${c.destination}`;
    const timing = c.duration_days ? `${c.duration_days} days` : (c.start_date ? `Starting ${formatDate(c.start_date)}` : 'Dates to confirm');
    const travelers = `${c.group_size || 1} traveler${(c.group_size || 1) === 1 ? '' : 's'}`;
    const budget = c.budget_total ? `Budget ${c.budget_currency} ${Number(c.budget_total).toLocaleString()}` : 'Budget to confirm';
    $('handoffSummary').textContent = `${route} · ${timing} · ${travelers} · ${budget}. The next agent will use these constraints to compare options.`;
    transportPreview.classList.remove('hidden');
  } else {
    transportPreview.classList.add('hidden');
  }
  const days = $('sightseeingPanel');
  days.classList.toggle('hidden', !c.destination);
  $('daysGrid').replaceChildren(); $('daysFooter').classList.add('hidden');
  const canPlan = Boolean(c.destination && c.duration_days);
  $('planDaysButton').disabled = !canPlan;
  $('daysHint').textContent = canPlan
    ? `Ready: ${c.duration_days} days in ${c.destination} for ${c.group_size || 1} traveler${(c.group_size || 1) === 1 ? '' : 's'}.`
    : 'Add how many days you are travelling (or your dates) in step 01, then plan the days.';
}

// ---------- 03 / Sightseeing & Route ----------
function el(tag, className, text) { const node = document.createElement(tag); if (className) node.className = className; if (text !== undefined && text !== null) node.textContent = text; return node; }
const rupees = (n) => `₹${Math.round(Number(n) || 0).toLocaleString('en-IN')}`;
function renderDays(result) {
  const grid = $('daysGrid'); grid.replaceChildren();
  for (const day of result.daily_itinerary || []) {
    const card = el('article', 'day-card');
    const top = el('div', 'day-top');
    top.append(el('span', 'day-num', `DAY ${day.day}${day.date ? ' · ' + formatDate(day.date) : ''}`), el('span', 'day-cost', rupees(day.daily_estimated_cost)));
    card.append(top, el('h3', null, day.theme), el('p', 'day-areas', (day.areas || []).join(' · ') || 'Free time'));
    const stops = el('ol', 'stops');
    for (const a of day.activities || []) {
      const li = el('li'); const info = el('div');
      const fee = a.estimated_entry_cost > 0 ? `entry ${rupees(a.estimated_entry_cost)}` : 'free entry';
      info.append(el('b', null, a.name), el('small', null, `${a.category} · ${a.area} · ${fee} · travel ${rupees(a.estimated_local_transport_cost)}`));
      if (a.opening_hours) info.append(el('small', null, `Open ${a.opening_hours}`));
      li.append(el('time', null, `${a.start_time}–${a.end_time}`), info); stops.append(li);
    }
    card.append(stops);
    if (day.lunch_break) card.append(el('div', 'lunch', `Lunch break ${day.lunch_break}`));
    if (day.alternatives?.length) { const alts = el('div', 'alts'); alts.append(el('b', null, 'Alternatives: '), document.createTextNode(day.alternatives.join(', '))); card.append(alts); }
    grid.append(card);
  }
  const g = result.budget_guidance || {}; const b = result.cost_breakdown || {};
  const totals = $('daysTotals'); totals.replaceChildren();
  const fits = g.within_suggestion === null || g.within_suggestion === undefined ? 'No budget given'
    : (g.within_suggestion ? `Within ${rupees(g.suggested_sightseeing_limit)} suggestion` : `Above ${rupees(g.suggested_sightseeing_limit)} suggestion`);
  for (const [label, value, cls] of [['Sightseeing total', rupees(result.total_estimated_cost)], ['Entry fees', rupees(b.entry_fees)],
    ['Local transport', rupees(b.local_transport)], ['Budget check', fits, g.within_suggestion === false ? 'over' : (g.within_suggestion ? 'within' : '')]]) {
    const card = el('div', 'detail'); card.append(el('span', null, label), el('b', cls, value)); totals.append(card);
  }
  $('routeSummary').textContent = result.route_summary || '';
  const source = String(result.data_source || '');
  $('sourcePill').textContent = source.startsWith('ai_generated') ? 'AI SUGGESTIONS · ESTIMATES' : (source === 'generic_fallback' ? 'GENERIC FALLBACK · ESTIMATES' : 'LOCAL DATA · ESTIMATES');
  renderList('daysNotes', result.agent_notes, 'No notes.');
  $('daysFooter').classList.remove('hidden');
}
async function planDays() {
  if (!lastState) { toast('Describe your trip in step 01 first.'); return; }
  const btn = $('planDaysButton'); btn.disabled = true; btn.innerHTML = 'Sightseeing Agent planning… <b>◌</b>';
  try {
    const response = await fetch('/api/sightseeing', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ trip_state: lastState }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'The Sightseeing Agent could not plan these days.');
    renderDays(result.sightseeing);
    $('sightseeingPanel').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) { toast(error.message); }
  finally { btn.disabled = false; btn.innerHTML = 'Plan my days <b>↗</b>'; }
}
$('planDaysButton').addEventListener('click', planDays);
async function parseRequest() {
  const request = input.value.trim();
  if (request.length < 5) { markStale('OUTDATED · NOT RE-PARSED'); toast('Tell the Intake Agent a little about your trip first.'); input.focus(); return; }
  markStale('UPDATING…');
  button.disabled = true; button.innerHTML = 'Intake Agent thinking… <b>◌</b>';
  try {
    const response = await fetch('/api/intake', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ request }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'The Intake Agent could not parse that request.');
    parsedText = request;
    renderState(result.trip_state);
    $('result').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (error) {
    toast(error.message);
    if (!$('result').classList.contains('hidden')) $('readyPill').textContent = 'OUTDATED · PARSE FAILED';
  }
  finally { button.disabled = false; button.innerHTML = 'Understand my trip <b>↗</b>'; }
}
button.addEventListener('click', parseRequest);
input.addEventListener('input', () => { if (lastState && input.value.trim() !== parsedText) markStale(); });
document.querySelectorAll('[data-prompt]').forEach(el => el.addEventListener('click', () => { input.value = el.dataset.prompt; input.focus(); }));
document.addEventListener('keydown', event => { if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') parseRequest(); });
getStatus();
