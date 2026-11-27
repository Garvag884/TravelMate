const $ = (id) => document.getElementById(id);
const input = $('request');
const button = $('parseButton');
function toast(message) { const el = $('toast'); el.textContent = message; el.classList.add('show'); setTimeout(() => el.classList.remove('show'), 3200); }
function setStatus(status) { const el = $('apiStatus'); const ready = Boolean(status?.ready); el.classList.toggle('off', !ready); el.querySelector('span').textContent = !ready ? 'APP SERVICE UNAVAILABLE' : status.ai_enabled ? 'OPTIONAL AI ENABLED' : 'LOCAL INTAKE · NO KEY'; }
async function getStatus() { try { const response = await fetch('/api/status'); setStatus(await response.json()); } catch { setStatus({ ready: false }); } }
function formatDate(raw) { if (!raw) return null; const date = new Date(`${raw}T00:00:00`); return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }); }
function money(value, currency = 'INR') {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return 'Price unavailable';
  return `${currency} ${Number(value).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}
function addText(parent, tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = value ?? '';
  parent.append(element);
  return element;
}
function renderTransportStay(result) {
  const section = $('transportPreview');
  section.classList.remove('hidden');
  $('transportLoading').classList.add('hidden');
  $('transportError').classList.add('hidden');
  $('transportResults').classList.remove('hidden');
  const data = result.result || {};
  if (result.trip_state) $('stateJson').textContent = JSON.stringify(result.trip_state, null, 2);
  $('transportStatus').textContent = (data.status || 'partial').replaceAll('_', ' ').toUpperCase();

  const overview = $('transportOverview');
  overview.replaceChildren();
  if (data.estimated_total !== null && data.estimated_total !== undefined) {
    const estimate = addText(overview, 'div', 'estimate-total', '');
    addText(estimate, 'span', '', 'LOWEST COMBINED SAMPLE ESTIMATE');
    addText(estimate, 'strong', '', money(data.estimated_total, data.currency));
    if (data.budget_total !== null && data.budget_total !== undefined) {
      addText(estimate, 'small', '', `${data.over_budget ? 'Above' : 'Within'} ${money(data.budget_total, data.currency)} trip budget (excludes food, activities and local travel)`);
    }
  }

  const transport = $('transportOptions');
  transport.replaceChildren();
  if (data.transport_options?.length) {
    for (const option of data.transport_options) {
      const card = addText(transport, 'div', 'option-item', '');
      const title = addText(card, 'div', 'option-title', '');
      addText(title, 'b', '', option.mode);
      addText(title, 'strong', '', money(option.estimated_cost, option.currency));
      if (option.preference_match) addText(card, 'span', 'match-tag', 'MATCHES YOUR PREFERENCE');
      addText(card, 'p', '', option.summary);
      if (option.distance_km !== null && option.distance_km !== undefined) {
        const time = option.duration_minutes ? ` · ${Math.round(option.duration_minutes / 60 * 10) / 10} hr driving time, one way` : '';
        addText(card, 'small', 'source-line', `${option.distance_km.toLocaleString()} km road distance, one way${time}`);
      }
    }
  } else {
    addText(transport, 'p', 'empty-options', 'No fare estimate is available for this route.');
  }

  const stays = $('stayOptions');
  stays.replaceChildren();
  if (data.stay_options?.length) {
    for (const option of data.stay_options) {
      const card = addText(stays, 'div', 'option-item', '');
      const title = addText(card, 'div', 'option-title', '');
      addText(title, 'b', '', option.name);
      addText(card, 'span', 'stay-category', option.category || 'Stay');
      if (option.area) addText(card, 'small', 'source-line', option.area);
      if (option.estimated_nightly_cost !== null && option.estimated_nightly_cost !== undefined) {
        addText(card, 'p', 'stay-cost', `${money(option.estimated_nightly_cost, option.currency)} / night · ${money(option.estimated_total, option.currency)} estimated stay total`);
      } else if (option.source) {
        addText(card, 'p', 'stay-cost', option.source);
      }
      if (option.booking_url) {
        try {
          const url = new URL(option.booking_url);
          if (url.protocol === 'https:') {
            const link = addText(card, 'a', 'stay-link', option.category === 'OpenStreetMap search' ? 'Search map for stays ↗' : 'Property website ↗');
            link.href = url.href;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
          }
        } catch { /* Ignore malformed map URLs. */ }
      }
    }
  } else {
    addText(stays, 'p', 'empty-options', 'No named stay listings were found near this destination.');
  }
  $('transportNotes').textContent = (data.notes || []).join(' ');
}
async function loadTransportStay(state) {
  const section = $('transportPreview');
  const constraints = state.constraints || {};
  if (!constraints.origin || !constraints.destination) { section.classList.add('hidden'); return state; }
  const timing = constraints.duration_days ? `${constraints.duration_days} days` : (constraints.start_date ? `Starting ${formatDate(constraints.start_date)}` : 'Dates to confirm');
  const travelers = `${constraints.group_size || 1} traveler${(constraints.group_size || 1) === 1 ? '' : 's'}`;
  const budget = constraints.budget_total ? `Budget ${constraints.budget_currency} ${Number(constraints.budget_total).toLocaleString()}` : 'Budget to confirm';
  $('handoffSummary').textContent = `${constraints.origin} → ${constraints.destination} · ${timing} · ${travelers} · ${budget}. Estimates are for planning only.`;
  section.classList.remove('hidden');
  $('transportLoading').classList.remove('hidden');
  $('transportResults').classList.add('hidden');
  $('transportError').classList.add('hidden');
  $('transportStatus').textContent = 'LOOKING UP OPTIONS';
  try {
    const response = await fetch('/api/transport-stay', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trip_state: state })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Transport & Stay could not load options.');
    renderTransportStay(result);
    return result.trip_state || state;
  } catch (error) {
    $('transportLoading').classList.add('hidden');
    $('transportStatus').textContent = 'LOOKUP UNAVAILABLE';
    const box = $('transportError');
    box.replaceChildren();
    addText(box, 'span', '', 'i');
    addText(box, 'p', '', `${error.message} Your intake result is still available.`);
    box.classList.remove('hidden');
    return state;
  }
}
function renderSightseeing(response) {
  const data = response.result || {};
  const section = $('sightseeingPreview');
  section.classList.remove('hidden');
  $('sightseeingLoading').classList.add('hidden');
  $('sightseeingResults').classList.remove('hidden');
  const status = data.status === 'ok' ? (data.data_source === 'generic_fallback' ? 'PLACE DATA NEEDED' : 'PLAN READY') : 'NEEDS INPUT';
  $('sightseeingStatus').textContent = status;
  $('sightseeingSummary').textContent = data.route_summary || (data.needs_input || []).join(', ') || 'The sightseeing plan is ready.';
  const grid = $('daysGrid');
  grid.replaceChildren();
  for (const day of data.daily_itinerary || []) {
    const card = addText(grid, 'article', 'day-card', '');
    const heading = addText(card, 'div', 'day-card-head', '');
    const label = day.date ? `DAY ${day.day} · ${formatDate(day.date)}` : `DAY ${day.day}`;
    addText(heading, 'span', 'day-label', label);
    addText(heading, 'span', 'day-cost', money(day.daily_estimated_cost, 'INR'));
    addText(card, 'h3', '', day.theme || 'Explore');
    const list = addText(card, 'ol', 'activity-list', '');
    for (const activity of day.activities || []) {
      const item = addText(list, 'li', 'activity-item', '');
      const time = addText(item, 'span', 'activity-time', `${activity.start_time || ''}${activity.end_time ? `–${activity.end_time}` : ''}`);
      time.setAttribute('aria-label', 'Activity time');
      const body = addText(item, 'div', 'activity-body', '');
      addText(body, 'b', '', activity.name);
      addText(body, 'small', '', `${activity.area || 'Area not specified'} · ${activity.category || 'Activity'}`);
      if (activity.description) addText(body, 'p', '', activity.description);
      const estimate = Number(activity.estimated_entry_cost || 0) + Number(activity.estimated_local_transport_cost || 0);
      addText(body, 'small', 'activity-estimate', `Est. ${money(estimate, 'INR')} for the group`);
    }
    if (day.lunch_break) addText(card, 'p', 'lunch-note', `Lunch break · ${day.lunch_break}`);
    if (day.alternatives?.length) addText(card, 'p', 'alternative-note', `Alternatives: ${day.alternatives.join(', ')}`);
  }
  const notes = [
    ...(data.agent_notes || []),
    data.total_estimated_cost !== undefined ? `Total sightseeing estimate: ${money(data.total_estimated_cost, 'INR')}.` : '',
    data.budget_guidance?.how_calculated || '',
  ].filter(Boolean);
  $('sightseeingNotes').textContent = notes.join(' ');
  $('sightseeingJson').textContent = JSON.stringify(response.trip_state || data, null, 2);
  if (response.trip_state) $('stateJson').textContent = JSON.stringify(response.trip_state, null, 2);
}
async function loadSightseeing(state) {
  const section = $('sightseeingPreview');
  const constraints = state.constraints || {};
  section.classList.remove('hidden');
  $('sightseeingResults').classList.add('hidden');
  $('sightseeingLoading').classList.remove('hidden');
  $('sightseeingStatus').textContent = 'BUILDING ROUTE';
  const duration = constraints.duration_days;
  if (!constraints.destination || !duration) {
    $('sightseeingLoading').classList.add('hidden');
    $('sightseeingResults').classList.remove('hidden');
    $('sightseeingStatus').textContent = 'NEEDS TRIP LENGTH';
    $('sightseeingSummary').textContent = 'Add the destination and number of days to build a day-by-day sightseeing plan.';
    $('daysGrid').replaceChildren();
    $('sightseeingNotes').textContent = 'No API key is needed. The planner will use curated local places or free OpenStreetMap data.';
    return;
  }
  try {
    const response = await fetch('/api/sightseeing', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trip_state: state })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Sightseeing could not build the route.');
    renderSightseeing(result);
  } catch (error) {
    $('sightseeingLoading').classList.add('hidden');
    $('sightseeingStatus').textContent = 'LOOKUP UNAVAILABLE';
    $('sightseeingResults').classList.remove('hidden');
    $('sightseeingSummary').textContent = `${error.message} Intake and transport results are still available.`;
    $('daysGrid').replaceChildren();
    $('sightseeingNotes').textContent = '';
  }
}
function renderList(id, items, emptyText) {
  const list = $(id); list.replaceChildren();
  const values = items?.length ? items : [emptyText];
  for (const value of values) { const li = document.createElement('li'); li.textContent = value; list.append(li); }
}
function renderState(state) {
  const c = state.constraints || {};
  const destination = c.destination || 'Destination not set';
  const duration = c.duration_days ? `${c.duration_days} days` : 'Dates / duration needed';
  const origin = c.origin ? `from ${c.origin}` : 'origin to confirm';
  $('tripSummary').textContent = `${duration} in ${destination}, ${origin}. ${state.ready_for_planning ? 'The trip has the key details for a planning handoff.' : 'Add the essentials marked below before handing this trip to the next agents.'}`;
  const values = [
    ['Travel dates', c.start_date ? `${formatDate(c.start_date)}${c.end_date ? ` – ${formatDate(c.end_date)}` : ''}` : 'Not specified'],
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
}
async function parseRequest() {
  const request = input.value.trim();
  $('result').classList.add('hidden');
  $('transportPreview').classList.add('hidden');
  $('sightseeingPreview').classList.add('hidden');
  if (request.length < 5) { toast('Tell the Intake Agent a little about your trip first.'); input.focus(); return; }
  button.disabled = true; button.innerHTML = 'Intake Agent thinking… <b>◌</b>';
  try {
    const response = await fetch('/api/intake', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ request }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'The Intake Agent could not parse that request.');
    renderState(result.trip_state);
    const sharedState = await loadTransportStay(result.trip_state);
    await loadSightseeing(sharedState);
    $('result').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; button.innerHTML = 'Understand my trip <b>↗</b>'; }
}
button.addEventListener('click', parseRequest);
document.querySelectorAll('[data-prompt]').forEach(el => el.addEventListener('click', () => { input.value = el.dataset.prompt; input.focus(); }));
document.addEventListener('keydown', event => { if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') parseRequest(); });
getStatus();
