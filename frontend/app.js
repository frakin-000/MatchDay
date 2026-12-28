const byId = id => document.getElementById(id);
const FRONTEND_VERSION = document.querySelector('meta[name="matchday-version"]').content;
const {LEAGUES, todayKey, shiftDay, groupMatches, describeSchedule, syncDetails, matchStatus, matchResult, safeBroadcastUrl, createScheduleLoader} = await import(`./schedule.js?v=${encodeURIComponent(FRONTEND_VERSION)}`);
const form = byId('filters');
const query = new URLSearchParams(location.search);
const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
byId('tz').value = query.get('tz') || localZone;
function selectedToday() {
  try { return todayKey(new Date(), byId('tz').value.trim()); }
  catch { return todayKey(); }
}
byId('date').value = query.get('date') || selectedToday();
if (!byId('date').value) byId('date').value = selectedToday();
byId('league').value = LEAGUES.some(league => league.code === query.get('league')) ? query.get('league') : '';
byId('frontend-version').textContent = FRONTEND_VERSION;
const zones = new Set(['UTC', localZone, 'Europe/Moscow', 'Asia/Yekaterinburg', ...(Intl.supportedValuesOf?.('timeZone') || [])]);
for (const zone of [...zones].sort()) {
  const option = document.createElement('option');
  option.value = zone;
  byId('timezones').append(option);
}
let nextDate;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function selection() {
  return {date: byId('date').value, tz: byId('tz').value.trim(), league: byId('league').value};
}
function updateHeading(selected) {
  const date = new Date(`${selected.date}T12:00:00Z`);
  byId('selected-day').textContent = new Intl.DateTimeFormat('ru-RU', {timeZone: 'UTC', day: 'numeric', month: 'long', year: 'numeric'}).format(date);
  byId('weekday').textContent = new Intl.DateTimeFormat('ru-RU', {timeZone: 'UTC', weekday: 'long'}).format(date).toLocaleUpperCase('ru-RU');
  byId('selected-zone').textContent = `${selected.tz} · местное время матчей`;
  byId('previous-day').disabled = selected.date <= byId('date').min;
  byId('next-day').disabled = selected.date >= byId('date').max;
}
function feedback(title, detail, kind = '') {
  byId('feedback').className = `feedback ${kind}`;
  byId('status').className = kind === 'populated' ? 'sr-only' : '';
  byId('status').textContent = title;
  byId('status-detail').textContent = detail;
}
function makeMatch(match, formatter) {
  const state = matchStatus(match.status);
  const row = element('article', 'match-row');
  row.setAttribute('aria-labelledby', `match-${match.id}`);
  const timeBlock = element('div', 'time-block');
  const time = element(state.showTime ? 'time' : 'span', 'match-time', state.showTime ? formatter.format(new Date(match.kickoffUtc)) : '—:—');
  if (state.showTime) time.dateTime = match.kickoffUtc;
  timeBlock.append(time, element('p', 'time-caption', state.showTime ? 'начало' : 'нет времени'));
  const teams = element('div', 'teams');
  const title = element('h4', 'team-heading');
  title.id = `match-${match.id}`;
  title.append(element('span', 'home-team', match.home), element('span', 'sr-only', ' против '), element('span', 'away-team', match.away));
  teams.append(title);
  const result = matchResult(match);
  if (result) {
    const score = element('p', 'match-score', result.text);
    score.setAttribute('aria-label', `Счёт ${match.home} — ${match.away}: ${result.text}`);
    teams.append(score);
    if (result.detail) teams.append(element('p', 'score-detail', result.detail));
  }
  const statusLabel = !result && ['FINISHED', 'AWARDED'].includes(match.status)
    ? `${state.label} · счёт пока недоступен` : state.label;
  teams.append(element('p', `match-status ${state.tone}`, statusLabel));
  const broadcast = element('div', 'broadcast');
  const url = safeBroadcastUrl(match.broadcast?.url);
  if (match.broadcast && url) {
    const direct = match.broadcast.kind === 'match';
    const label = direct ? 'Смотреть матч' : 'Программа вещателя';
    const link = element('a', `button ${direct ? 'primary' : 'secondary'}`);
    link.append(document.createTextNode(label), element('span', '', '↗'));
    link.lastChild.setAttribute('aria-hidden', 'true');
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.setAttribute('aria-label', `${label}: ${match.home} — ${match.away}, ${match.broadcast.provider}. Откроется в новой вкладке.`);
    broadcast.append(link, element('p', 'provider', match.broadcast.provider));
    if (!direct) broadcast.append(element('p', 'guide-hint', 'Найдите матч в программе'));
  } else {
    broadcast.append(element('p', 'no-broadcast', 'Информации о трансляции пока нет'));
  }
  row.append(timeBlock, teams, broadcast);
  return row;
}
function render(data, selected) {
  const formatter = new Intl.DateTimeFormat('ru-RU', {timeZone: selected.tz, hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  const fragment = document.createDocumentFragment();
  for (const group of groupMatches(data.matches)) {
    const section = element('section', 'league-section');
    const heading = element('div', 'league-heading');
    const title = element('h3', '', group.name);
    title.id = `league-${group.code}`;
    section.setAttribute('aria-labelledby', title.id);
    heading.append(element('span', 'league-marker'), title, element('span', 'country', group.country), element('span', 'league-count', String(group.matches.length)));
    section.append(heading, ...group.matches.map(match => makeMatch(match, formatter)));
    fragment.append(section);
  }
  const updates = document.createDocumentFragment();
  for (const state of syncDetails(data.sync, data.tz)) {
    const row = element('li', state.tone);
    row.append(element('strong', '', state.name), element('span', '', state.label));
    updates.append(row);
  }
  const message = describeSchedule(data);
  byId('matches').replaceChildren(fragment);
  byId('matches').setAttribute('aria-busy', 'false');
  byId('loading').hidden = true;
  byId('match-count').hidden = !data.matches.length;
  byId('match-count').textContent = `Матчей: ${data.matches.length}`;
  feedback(message.title, message.detail, data.matches.length ? 'populated' : 'empty');
  nextDate = data.nextMatchDate;
  byId('next').hidden = !nextDate;
  byId('retry').hidden = true;
  byId('notice').hidden = data.dataMode !== 'demo';
  byId('notice').textContent = 'Учебное расписание. Команды и ссылки example.org используются для примера и не ведут на трансляции.';
  byId('sync').replaceChildren(updates);
  byId('sync-zone').textContent = `Часовой пояс: ${data.tz}`;
  byId('response-context').textContent = `Последний успешный ответ: расписание за ${data.date}, ${data.tz}.`;
  byId('backend-version').textContent = data.backendVersion;
  byId('replica-id').textContent = data.replicaId;
}
const loader = createScheduleLoader({
  onLoading(selected) {
    updateHeading(selected);
    byId('matches').replaceChildren();
    byId('matches').setAttribute('aria-busy', 'true');
    byId('loading').hidden = false;
    byId('match-count').hidden = true;
    byId('next').hidden = byId('retry').hidden = true;
    feedback('Загрузка расписания…', 'Получаем матчи на выбранный день.');
  },
  onSuccess: render,
  onFailure() {
    byId('matches').replaceChildren();
    byId('matches').setAttribute('aria-busy', 'false');
    byId('loading').hidden = true;
    byId('match-count').hidden = byId('next').hidden = true;
    feedback('Не удалось загрузить расписание', 'Проверьте подключение и часовой пояс, затем повторите запрос. Выбранные дата и чемпионат сохранены.', 'error');
    byId('retry').hidden = false;
  },
});
function refresh() {
  byId('tz').setCustomValidity('');
  try { new Intl.DateTimeFormat('ru-RU', {timeZone: byId('tz').value.trim()}); }
  catch { byId('tz').setCustomValidity('Укажите часовой пояс IANA, например Europe/Moscow.'); }
  if (!form.reportValidity()) {
    loader.cancel();
    byId('matches').replaceChildren();
    byId('matches').setAttribute('aria-busy', 'false');
    byId('loading').hidden = true;
    byId('match-count').hidden = byId('next').hidden = byId('retry').hidden = true;
    feedback('Проверьте дату и часовой пояс', 'Исправьте отмеченное поле, чтобы загрузить расписание.', 'error');
    return;
  }
  byId('tz').value = byId('tz').value.trim();
  loader.load(selection());
}
function setDay(key) {
  if (key < byId('date').min || key > byId('date').max) return;
  byId('date').value = key;
  refresh();
}
form.addEventListener('submit', event => {event.preventDefault(); refresh();});
byId('date').addEventListener('change', refresh);
byId('tz').addEventListener('change', refresh);
byId('tz').addEventListener('input', () => byId('tz').setCustomValidity(''));
byId('league').addEventListener('change', refresh);
byId('previous-day').addEventListener('click', () => setDay(shiftDay(byId('date').value || selectedToday(), -1)));
byId('next-day').addEventListener('click', () => setDay(shiftDay(byId('date').value || selectedToday(), 1)));
byId('today').addEventListener('click', () => setDay(selectedToday()));
byId('next').addEventListener('click', () => {if (nextDate) {byId('date').focus(); setDay(nextDate);}});
byId('retry').addEventListener('click', () => {byId('date').focus(); refresh();});
refresh();
