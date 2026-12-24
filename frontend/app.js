const byId = (id) => document.getElementById(id);
const query = new URLSearchParams(location.search);
const now = new Date();
byId('date').value = query.get('date') || `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
byId('tz').value = query.get('tz') || Intl.DateTimeFormat().resolvedOptions().timeZone;
const leagues = {PL: 'АПЛ', BL1: 'Бундеслига', SA: 'Серия А', FL1: 'Лига 1', PD: 'Ла Лига'};
const statuses = {TIMED: 'Начало подтверждено', SCHEDULED: 'Время уточняется', POSTPONED: 'Перенесён', CANCELLED: 'Отменён', FINISHED: 'Завершён', IN_PLAY: 'Идёт матч', PAUSED: 'Перерыв'};
let active;
let nextDate;

async function load() {
  active?.abort();
  const controller = new AbortController();
  active = controller;
  const tz = byId('tz').value;
  const params = new URLSearchParams({date: byId('date').value, tz});
  if (byId('league').value) params.set('league', byId('league').value);
  byId('matches').replaceChildren();
  byId('versions').textContent = '';
  byId('sync').textContent = '';
  byId('retry').hidden = byId('next').hidden = true;
  byId('status').textContent = 'Загрузка…';
  try {
    const response = await fetch(`/api/matches?${params}`, {signal: controller.signal, cache: 'no-store'});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (controller.signal.aborted) return;
    byId('notice').textContent = data.dataMode === 'demo'
      ? 'Учебный пример: искусственные матчи в памяти до перезапуска. Ссылки example.org не ведут на трансляции.'
      : 'Показано сохранённое расписание. Ссылки example.org, если они есть, относятся только к учебным примерам.';
    const formatter = new Intl.DateTimeFormat('ru-RU', {timeZone: tz, hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
    for (const match of data.matches) {
      const card = document.createElement('article');
      const info = document.createElement('p');
      info.className = 'meta';
      info.textContent = `${leagues[match.league]} · ${formatter.format(new Date(match.kickoffUtc))} · ${statuses[match.status] || match.status}`;
      const title = document.createElement('h2');
      title.textContent = `${match.home} — ${match.away}`;
      const broadcast = document.createElement('p');
      if (match.broadcast) {
        const link = document.createElement('a');
        link.textContent = match.broadcast.kind === 'match' ? 'Смотреть матч' : 'Программа вещателя';
        link.href = match.broadcast.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.setAttribute('aria-label', `${link.textContent}: ${match.home} — ${match.away}, ${match.broadcast.provider}`);
        broadcast.append(link, document.createTextNode(` · ${match.broadcast.provider}`));
      } else {
        broadcast.textContent = 'Информации о трансляции пока нет';
      }
      card.append(info, title, broadcast);
      byId('matches').append(card);
    }
    const pending = Object.values(data.sync).some((state) => state.state === 'pending');
    byId('status').textContent = data.matches.length ? `Матчей: ${data.matches.length}` : (pending ? 'В загруженных лигах матчей нет. Остальные лиги ещё не загружены.' : 'В этот день матчей нет');
    nextDate = data.nextMatchDate;
    byId('next').hidden = !nextDate;
    byId('versions').textContent = `Frontend: dev · Backend: ${data.backendVersion} · Реплика: ${data.replicaId}`;
    byId('sync').textContent = Object.entries(data.sync).map(([league, state]) => `${leagues[league]}: ${state.lastSuccessAt ? new Date(state.lastSuccessAt).toLocaleString('ru-RU', {timeZone: tz}) : 'ещё не загружена'}`).join(' · ') + ` (${tz})`;
  } catch (error) {
    if (error.name === 'AbortError' || controller.signal.aborted) return;
    byId('status').textContent = 'Не удалось загрузить расписание. Проверьте дату, часовой пояс и доступность сервера.';
    byId('retry').hidden = false;
  }
}
byId('filters').addEventListener('submit', (event) => { event.preventDefault(); load(); });
byId('league').addEventListener('change', load);
byId('next').addEventListener('click', () => { byId('date').value = nextDate; load(); });
byId('retry').addEventListener('click', load);
load();
