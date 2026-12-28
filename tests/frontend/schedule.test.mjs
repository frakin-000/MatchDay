import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {LEAGUES, todayKey, shiftDay, timeZoneOptions, timeZoneLabel, groupMatches, describeSchedule, syncDetails, matchStatus, matchResult, safeBroadcastUrl, createScheduleLoader} from '../../frontend/schedule.js';

const example = JSON.parse(await readFile(new URL('../../backend/examples/normal.json', import.meta.url), 'utf8')).body;
const selection = {date: '2026-12-19', tz: 'Asia/Yekaterinburg', league: ''};

test('timezone labels include signed GMT offsets, city names and fractional hours', () => {
  assert.equal(timeZoneLabel('Asia/Yekaterinburg', '2026-12-19'), 'GMT+5 (Yekaterinburg)');
  assert.equal(timeZoneLabel('Europe/Moscow', '2026-12-19'), 'GMT+3 (Moscow)');
  assert.equal(timeZoneLabel('UTC', '2026-12-19'), 'GMT+0 (UTC)');
  assert.equal(timeZoneLabel('America/New_York', '2026-12-19'), 'GMT-5 (New York)');
  assert.equal(timeZoneLabel('Asia/Kolkata', '2026-12-19'), 'GMT+5:30 (Kolkata)');
  assert.equal(timeZoneLabel('Asia/Kathmandu', '2026-12-19'), 'GMT+5:45 (Kathmandu)');
});

test('timezone offsets use the selected date, including summer and historical changes', () => {
  assert.equal(timeZoneLabel('Europe/Berlin', '2026-01-15'), 'GMT+1 (Berlin)');
  assert.equal(timeZoneLabel('Europe/Berlin', '2026-07-15'), 'GMT+2 (Berlin)');
  assert.equal(timeZoneLabel('Asia/Yekaterinburg', '2010-07-15'), 'GMT+6 (Yekaterinburg)');
});

test('timezone choices keep IANA values, sort by numeric offset, deduplicate and handle URL aliases', async () => {
  const options = timeZoneOptions('2026-12-19', ['Europe/Kyiv', 'Mars/City', 'Asia/Yekaterinburg'],
    ['Asia/Yekaterinburg', 'America/New_York', 'Asia/Tokyo']);
  assert.deepEqual(options.map(row => row.zone), ['America/New_York', 'UTC', 'Europe/Kyiv', 'Asia/Yekaterinburg', 'Asia/Tokyo']);
  assert.equal(options.find(row => row.zone === 'Europe/Kyiv').label, 'GMT+2 (Kyiv)');
  const html = await readFile(new URL('../../frontend/index.html', import.meta.url), 'utf8');
  assert.match(html, /<select id="tz"/);
  assert.doesNotMatch(html, /<input id="tz"|<datalist/);
});

test('Champions League is selectable, grouped and included in synchronization details', async () => {
  assert.equal(LEAGUES.find(league => league.code === 'CL').name, 'Лига чемпионов');
  const html = await readFile(new URL('../../frontend/index.html', import.meta.url), 'utf8');
  assert.match(html, /<option value="CL">Лига чемпионов<\/option>/);
  const match = {...example.matches[0], league: 'CL'};
  assert.deepEqual(groupMatches([match])[0].matches, [match]);
  assert.equal(syncDetails({CL: {state: 'pending', lastSuccessAt: null}}, 'UTC')[0].name, 'Лига чемпионов');
});

test('finished results handle zero goals, extra time and shootouts without counting penalties as match goals', () => {
  const result = score => matchResult({status: 'FINISHED', score});
  assert.deepEqual(result({home: 0, away: 0, duration: 'REGULAR'}), {text: '0 : 0', detail: ''});
  assert.deepEqual(result({home: 2, away: 1, duration: 'EXTRA_TIME'}), {text: '2 : 1', detail: 'После дополнительного времени'});
  assert.deepEqual(result({home: 7, away: 6, duration: 'PENALTY_SHOOTOUT', penalties: {home: 6, away: 5}}),
    {text: '1 : 1', detail: 'По пенальти 6 : 5'});
  assert.deepEqual(result({home: 7, away: 6, duration: 'PENALTY_SHOOTOUT', penalties: null}),
    {text: '7 : 6', detail: 'Итог с учётом пенальти'});
  assert.deepEqual(matchResult({status: 'AWARDED', score: {home: 3, away: 0}}), {text: '3 : 0', detail: ''});
});

test('missing scores and unfinished games never become a fabricated zero draw', () => {
  for (const score of [null, undefined, {home: null, away: null}, {home: 1, away: null}, {home: -1, away: 0}]) {
    assert.equal(matchResult({status: 'FINISHED', score}), null);
  }
  for (const status of ['TIMED', 'IN_PLAY', 'PAUSED', 'POSTPONED', 'CANCELLED']) {
    assert.equal(matchResult({status, score: {home: 2, away: 1}}), null);
  }
});
const response = (data) => new Response(JSON.stringify(data), {status: 200});
function deferred() {
  let resolve;
  const promise = new Promise((done) => {resolve = done;});
  return {promise, resolve};
}

test('calendar shifts cross midnight, month/year and leap day without changing date through UTC conversion', () => {
  assert.equal(shiftDay('2026-12-31', 1), '2027-01-01');
  assert.equal(shiftDay('2027-01-01', -1), '2026-12-31');
  assert.equal(shiftDay('2028-03-01', -1), '2028-02-29');
  assert.equal(shiftDay('2026-03-29', 1), '2026-03-30');
  assert.equal(todayKey(new Date('2026-12-18T21:30:00Z'), 'Asia/Yekaterinburg'), '2026-12-19');
  assert.equal(todayKey(new Date('2026-12-19T01:00:00Z'), 'America/New_York'), '2026-12-18');
});

test('groups by league and sorts kickoff then ID without mutating server response', () => {
  const matches = [
    {...example.matches[0], id: 8},
    {...example.matches[2], id: 5},
    {...example.matches[0], id: 2},
  ];
  const groups = groupMatches(matches);
  assert.deepEqual(groups.map(group => [group.code, group.matches.map(match => match.id)]), [['PL', [2, 8]], ['BL1', [5]]]);
  assert.deepEqual(matches.map(match => match.id), [8, 5, 2]);
});

test('empty day is declared only when schedule is known; missing and failed leagues are qualified', () => {
  assert.equal(describeSchedule({matches: [], sync: {PL: {state: 'ok', lastSuccessAt: '2026-12-18T18:00:00Z'}}}).title, 'В этот день матчей нет');
  assert.match(describeSchedule({matches: [], sync: example.sync}).title, /загруженных лигах/);
  assert.equal(describeSchedule({matches: [], sync: {PL: {state: 'pending', lastSuccessAt: null}}}).title, 'Расписание загружается');
  assert.equal(describeSchedule({matches: [], sync: {PL: {state: 'failed', lastSuccessAt: null}}}).title, 'Расписание пока недоступно');
  assert.match(describeSchedule({matches: [], sync: {PL: {state: 'failed', lastSuccessAt: '2026-12-18T18:00:00Z'}}}).title, /сохранённом расписании/);
});

test('sync details distinguish pending, stale and first failure and use the selected zone', () => {
  const details = syncDetails({
    PL: {state: 'pending', lastSuccessAt: null},
    BL1: {state: 'failed', lastSuccessAt: '2026-12-18T21:30:00Z'},
    PD: {state: 'failed', lastSuccessAt: null},
  }, 'Asia/Yekaterinburg');
  assert.equal(details.find(row => row.code === 'PL').label, 'Расписание загружается');
  assert.match(details.find(row => row.code === 'BL1').label, /Данные на .*19\.12\.2026.*02:30/);
  assert.match(details.find(row => row.code === 'PD').label, /недоступно/);
});

test('uncertain, postponed and cancelled matches cannot display a confirmed start', () => {
  assert.equal(matchStatus('TIMED').label, 'Начало подтверждено');
  for (const [status, label] of [['SCHEDULED', 'Время уточняется'], ['POSTPONED', 'Перенесён'], ['CANCELLED', 'Отменён']]) {
    assert.equal(matchStatus(status).label, label);
    assert.equal(matchStatus(status).showTime, false);
  }
});

test('broadcast links require HTTPS and cannot run scripts or contain credentials', () => {
  assert.equal(safeBroadcastUrl('https://example.org/events/12345'), 'https://example.org/events/12345');
  for (const url of ['javascript:alert(1)', 'http://example.org', 'https://user:pass@example.org', '/relative', null]) {
    assert.equal(safeBroadcastUrl(url), null);
  }
});

test('obsolete delayed JSON never replaces a newer selection, even if the transport ignores abort', async () => {
  const oldJson = deferred();
  const oldStarted = deferred();
  const requests = [], successes = [], failures = [];
  const loader = createScheduleLoader({
    fetchImpl: (url, options) => {
      requests.push({url, options});
      if (requests.length === 1) return Promise.resolve({ok: true, json: () => {oldStarted.resolve(); return oldJson.promise;}});
      return Promise.resolve(response({...example, date: '2026-12-20'}));
    },
    onSuccess: data => successes.push(data.date), onFailure: error => failures.push(error),
  });
  const old = loader.load(selection);
  await oldStarted.promise;
  await loader.load({...selection, date: '2026-12-20'});
  oldJson.resolve(example);
  await old;
  assert.equal(requests[0].options.signal.aborted, true);
  assert.deepEqual(successes, ['2026-12-20']);
  assert.deepEqual(failures, []);
});

test('background refresh preserves selection and reports failure as background while manual retry stays foreground', async () => {
  const events = [], requests = [];
  const loader = createScheduleLoader({
    fetchImpl: url => {requests.push(url); return Promise.resolve(new Response('', {status: 503}));},
    onLoading: (value, options) => events.push(['loading', value, options.background]),
    onFailure: (error, value, options) => events.push(['failed', value, options.background]),
  });
  await loader.load(selection, {background: true});
  await loader.load(selection);
  assert.deepEqual(events.map(event => [event[0], event[2]]), [['loading', true], ['failed', true], ['loading', false], ['failed', false]]);
  assert.deepEqual(events.map(event => event[1]), [selection, selection, selection, selection]);
  assert.equal(requests[0], requests[1]);
});

test('one pending selection is requested once and all-league filter is omitted', async () => {
  const gate = deferred();
  const requests = [], loading = [];
  const loader = createScheduleLoader({fetchImpl: (url, options) => {requests.push({url, options}); return gate.promise;}, onLoading: value => loading.push(value), onSuccess() {}, onFailure() {}});
  const first = loader.load(selection);
  const duplicate = loader.load({...selection});
  assert.equal(requests.length, 1);
  assert.equal(loading.length, 1);
  const params = new URL(requests[0].url, 'http://localhost').searchParams;
  assert.equal(params.get('tz'), 'Asia/Yekaterinburg');
  assert.equal(params.has('league'), false);
  assert.equal(requests[0].options.cache, 'no-store');
  gate.resolve(response(example));
  await Promise.all([first, duplicate]);
});

test('failure and retry keep current date, zone and league; cancelled requests do not show errors', async () => {
  const requests = [], events = [];
  const current = {...selection, league: 'PL'};
  const loader = createScheduleLoader({fetchImpl: (url) => {requests.push(url); return Promise.resolve(requests.length === 1 ? new Response('', {status: 503}) : response(example));}, onLoading() {}, onSuccess: () => events.push('success'), onFailure: () => events.push('failure')});
  await loader.load(current);
  await loader.load(current);
  assert.deepEqual(events, ['failure', 'success']);
  assert.equal(requests[0], requests[1]);
  assert.equal(new URL(requests[1], 'http://localhost').searchParams.get('league'), 'PL');
  const gate = deferred();
  const cancelled = createScheduleLoader({fetchImpl: () => gate.promise, onSuccess: () => events.push('wrong'), onFailure: () => events.push('wrong')});
  const pending = cancelled.load(current);
  cancelled.cancel();
  gate.resolve(response(example));
  await pending;
  assert.deepEqual(events, ['failure', 'success']);
});
