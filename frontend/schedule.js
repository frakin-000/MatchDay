export const LEAGUES = [
  {code: 'PL', name: 'Премьер-лига', country: 'Англия'},
  {code: 'PD', name: 'Ла Лига', country: 'Испания'},
  {code: 'SA', name: 'Серия А', country: 'Италия'},
  {code: 'BL1', name: 'Бундеслига', country: 'Германия'},
  {code: 'FL1', name: 'Лига 1', country: 'Франция'},
  {code: 'CL', name: 'Лига чемпионов', country: 'Европа'},
];

const pad = value => String(value).padStart(2, '0');

const FALLBACK_ZONES = ['UTC', 'Europe/London', 'Europe/Berlin', 'Europe/Moscow', 'Europe/Kaliningrad',
  'Europe/Samara', 'Asia/Yekaterinburg', 'Asia/Omsk', 'Asia/Krasnoyarsk', 'Asia/Irkutsk',
  'Asia/Yakutsk', 'Asia/Vladivostok', 'Asia/Magadan', 'Asia/Kamchatka', 'Asia/Kolkata',
  'Asia/Kathmandu', 'Asia/Tokyo', 'America/New_York', 'America/Los_Angeles', 'Australia/Sydney'];

function timeZoneDetails(zone, day) {
  const date = new Date(`${day}T12:00:00Z`);
  const offset = new Intl.DateTimeFormat('en', {timeZone: zone, timeZoneName: 'shortOffset'})
    .formatToParts(date).find(part => part.type === 'timeZoneName').value;
  const parts = /^GMT([+-])(\d{1,2})(?::(\d{2}))?$/.exec(offset);
  const offsetMinutes = parts ? (parts[1] === '-' ? -1 : 1) * (Number(parts[2]) * 60 + Number(parts[3] || 0)) : 0;
  const name = zone.split('/').at(-1).replaceAll('_', ' ');
  return {zone, offsetMinutes, label: `${offset === 'GMT' ? 'GMT+0' : offset} (${name})`};
}

export function timeZoneLabel(zone, day) {
  return timeZoneDetails(zone, day).label;
}

export function timeZoneOptions(day, extraZones = [], zones = Intl.supportedValuesOf?.('timeZone') || FALLBACK_ZONES) {
  const options = [];
  for (const zone of new Set(['UTC', ...zones, ...extraZones])) {
    try { options.push(timeZoneDetails(zone, day)); }
    catch { /* Invalid URL zones are omitted; the browser's zone remains selectable. */ }
  }
  return options.sort((a, b) => a.offsetMinutes - b.offsetMinutes || a.label.localeCompare(b.label, 'en'));
}

export function todayKey(now = new Date(), zone) {
  if (!zone) return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const parts = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'}).formatToParts(now);
  const value = type => parts.find(part => part.type === type).value;
  return `${value('year')}-${value('month')}-${value('day')}`;
}

export function shiftDay(key, amount) {
  const [year, month, day] = key.split('-').map(Number);
  const date = new Date(Date.UTC(year, month - 1, day + amount));
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`;
}

export function groupMatches(matches) {
  return LEAGUES.map(league => ({...league, matches: matches.filter(match => match.league === league.code)
    .sort((a, b) => Date.parse(a.kickoffUtc) - Date.parse(b.kickoffUtc) || a.id - b.id)}))
    .filter(group => group.matches.length);
}

export function matchStatus(status) {
  const values = {
    TIMED: ['Начало подтверждено', 'normal', true],
    SCHEDULED: ['Время уточняется', 'muted', false],
    POSTPONED: ['Перенесён', 'warning', false],
    CANCELLED: ['Отменён', 'warning', false],
    FINISHED: ['Завершён', 'muted', true],
    IN_PLAY: ['Идёт матч', 'live', true],
    PAUSED: ['Перерыв', 'live', true],
    SUSPENDED: ['Матч приостановлен', 'warning', false],
    EXTRA_TIME: ['Дополнительное время', 'live', true],
    PENALTY_SHOOTOUT: ['Серия пенальти', 'live', true],
    AWARDED: ['Технический результат', 'muted', false],
  };
  const [label, tone, showTime] = values[status] || ['Статус уточняется', 'muted', false];
  return {label, tone, showTime};
}

export function matchResult(match) {
  if (!['FINISHED', 'AWARDED'].includes(match.status)) return null;
  const score = match.score;
  const valid = value => Number.isSafeInteger(value) && value >= 0;
  if (!score || !valid(score.home) || !valid(score.away)) return null;
  let home = score.home, away = score.away, detail = '';
  if (score.duration === 'EXTRA_TIME') detail = 'После дополнительного времени';
  if (score.duration === 'PENALTY_SHOOTOUT') {
    const penalties = score.penalties;
    // football-data.org fullTime includes goals from the shootout.
    if (penalties && valid(penalties.home) && valid(penalties.away) && home >= penalties.home && away >= penalties.away) {
      home -= penalties.home;
      away -= penalties.away;
      detail = `По пенальти ${penalties.home} : ${penalties.away}`;
    } else detail = 'Итог с учётом пенальти';
  }
  return {text: `${home} : ${away}`, detail};
}

export function safeBroadcastUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

export function describeSchedule(data) {
  const states = Object.values(data.sync);
  const missing = states.some(state => !state.lastSuccessAt);
  const stale = states.some(state => state.state === 'failed' && state.lastSuccessAt);
  if (data.matches.length) return {title: `Матчей: ${data.matches.length}`, detail: missing ? 'Часть расписания ещё недоступна. Состояние каждой лиги — внизу страницы.' : stale ? 'Показаны сохранённые данные. Обновление части лиг не удалось.' : 'Время начала указано в выбранном часовом поясе.'};
  const known = states.some(state => state.lastSuccessAt);
  if (!known) return states.some(state => state.state === 'pending')
    ? {title: 'Расписание загружается', detail: 'Календарь выбранных лиг ещё не загружен. Попробуйте позже.'}
    : {title: 'Расписание пока недоступно', detail: 'Первую загрузку выполнить не удалось. Попробуйте позже.'};
  if (missing) return {title: 'В загруженных лигах матчей нет', detail: 'Часть лиг ещё недоступна. Проверьте их состояние ниже или выберите другую дату.'};
  if (stale) return {title: 'В сохранённом расписании матчей нет', detail: 'Обновление части лиг не удалось. Время последних успешных загрузок указано ниже.'};
  return {title: 'В этот день матчей нет', detail: data.nextMatchDate ? 'Можно перейти к ближайшему дню с матчами.' : 'Попробуйте другую дату или другой чемпионат.'};
}

export function syncDetails(sync, zone) {
  const formatter = new Intl.DateTimeFormat('ru-RU', {timeZone: zone, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  return LEAGUES.filter(league => sync[league.code]).map(league => {
    const state = sync[league.code];
    if (state.state === 'pending') return {...league, tone: 'pending', label: 'Расписание загружается'};
    if (state.state === 'failed') return {...league, tone: 'warning', label: state.lastSuccessAt ? `Данные на ${formatter.format(new Date(state.lastSuccessAt))} · обновление не удалось` : 'Расписание пока недоступно · загрузка не удалась'};
    return {...league, tone: 'normal', label: `Обновлено ${formatter.format(new Date(state.lastSuccessAt))}`};
  });
}

export function createScheduleLoader({fetchImpl = globalThis.fetch, onLoading = () => {}, onSuccess = () => {}, onFailure = () => {}}) {
  let generation = 0;
  let active;
  let activeKey;
  let pending = false;
  let promise;
  function load(value, {background = false} = {}) {
    const selected = {...value};
    const params = new URLSearchParams({date: selected.date, tz: selected.tz});
    if (selected.league) params.set('league', selected.league);
    const key = params.toString();
    // Native date controls can emit change and submit for the same action.
    if (pending && key === activeKey) return promise;
    active?.abort();
    const controller = new AbortController();
    active = controller;
    activeKey = key;
    pending = true;
    const current = ++generation;
    onLoading(selected, {background});
    promise = (async () => {
      try {
        const response = await fetchImpl(`/api/matches?${params}`, {signal: controller.signal, cache: 'no-store'});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (controller.signal.aborted || current !== generation) return;
        if (!Array.isArray(data.matches) || !data.sync || typeof data.sync !== 'object') throw new Error('Invalid schedule response');
        onSuccess(data, selected, {background});
        return data;
      } catch (error) {
        if (controller.signal.aborted || current !== generation || error.name === 'AbortError') return;
        onFailure(error, selected, {background});
      } finally {
        if (current === generation) pending = false;
      }
    })();
    return promise;
  }
  return {load, cancel() {++generation; active?.abort(); pending = false; activeKey = null;}};
}
