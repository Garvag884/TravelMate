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
}
async function parseRequest() {
  const request = input.value.trim();
  if (request.length < 5) { toast('Tell the Intake Agent a little about your trip first.'); input.focus(); return; }
  button.disabled = true; button.innerHTML = 'Intake Agent thinking… <b>◌</b>';
  try {
    const response = await fetch('/api/intake', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ request }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'The Intake Agent could not parse that request.');
    renderState(result.trip_state);
    $('result').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; button.innerHTML = 'Understand my trip <b>↗</b>'; }
}
button.addEventListener('click', parseRequest);
document.querySelectorAll('[data-prompt]').forEach(el => el.addEventListener('click', () => { input.value = el.dataset.prompt; input.focus(); }));
document.addEventListener('keydown', event => { if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') parseRequest(); });
getStatus();
