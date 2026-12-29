# Проверка ссылок на трансляции — 28 декабря 2026

Проверены рабочий каталог и 1896 матчей из YDB каталога `matchday`. До изменения было 1 прямое событие, 5 программ и 144 матча CL без ссылки. После изменения — 12 прямых событий, 6 программ, 1884 матча с программой и 0 без ссылки в текущем сохранённом расписании. Наличие программы не означает, что для конкретного матча уже опубликована отдельная карточка эфира.

## Прямые карточки

У каждой карточки сопоставлены ID football-data.org, команды, турнир, дата и время начала. В таблице — московское время, совпадающее с публичными карточками. Существующая ссылка 565919 сохранена, добавлены 11 новых.

| ID | Турнир | Матч и карточка | Дата и время, Москва |
|---|---|---|---|
| 560716 | PL | [Халл — Лидс](https://sportcast.online/event/hall_lids_epl_18_tur_291226) | 29.12.2026 22:30 |
| 560719 | PL | [Тоттенхэм — Брайтон](https://sportcast.online/event/tottenhem_brayton_epl_18_tur_291226) | 29.12.2026 22:30 |
| 560720 | PL | [Эвертон — Манчестер Сити](https://sportcast.online/event/everton_siti_epl_18_tur_291226) | 29.12.2026 23:15 |
| 559591 | FL1 | [Париж — Гавр](https://okko.sport/sport/live_event/paris-fc-havre-athletic-club-ligue-1-mcdonalds-26-27) | 03.01.2027 19:15 |
| 565917 | BL1 | [Аугсбург — Мёнхенгладбах](https://okko.sport/sport/live_event/fc-augsburg-borussia-mgladbach-bundesliga-26-27) | 12.01.2027 22:30 |
| 565919 | BL1 | [Кёльн — Дортмунд](https://okko.sport/sport/live_event/1-fc-koln-borussia-dortmund-bundesliga-26-27) | 12.01.2027 22:30 |
| 559582 | FL1 | [Страсбург — Ле-Ман](https://okko.sport/sport/live_event/rc-strasbourg-alsace-le-mans-ligue-1-mcdonalds-26-27) | 16.01.2027 22:45 |
| 575320 | CL | [Сабах — Наполи](https://okko.sport/sport/live_event/sabah-napoli-uefa-champions-league-26-27) | 20.01.2027 20:45 |
| 575287 | CL | [Слован — Интер](https://okko.sport/sport/live_event/slovan-bratislava-inter-milan-uefa-champions-league-26-27) | 27.01.2027 23:00 |
| 575306 | CL | [Рома — Лилль](https://okko.sport/sport/live_event/roma-losc-lille-uefa-champions-league-26-27) | 27.01.2027 23:00 |
| 575319 | CL | [Наполи — Викинг](https://okko.sport/sport/live_event/napoli-viking-uefa-champions-league-26-27) | 27.01.2027 23:00 |
| 565946 | BL1 | [Бавария — Шальке](https://okko.sport/sport/live_event/fc-bayern-munchen-fc-schalke-04-bundesliga-26-27) | 30.01.2027 20:30 |

Даты Sportcast сверены с датой 29/12 в [программе футбола](https://sportcast.online/sport/football), постоянными адресами событий и расписанием YDB; относительная подпись «Сегодня» не использовалась как календарная дата. Поисковые выдержки Okko для «Бавария — Шальке» и «Страсбург — Ле-Ман» содержали прежние слоты; сверены актуальные карточки 20:30 и 22:45 соответственно, совпадающие с YDB.

## Программы вещателей

Все пять существующих правил программ сохранены, адреса перепроверены; `checkedOn` обновлено. Добавлена программа CL → [календарь Okko](https://okko.sport/sport/calendar). [Справка Okko](https://help.okko.tv/sport/sports) подтверждает показ всех матчей Лиги чемпионов сезона 2026/27 в России и Беларуси, наличие записей и использование этого календаря. Окно 01.08.2026–30.06.2027 — внутренние границы применения к сезону, как у SA/PD.

| Турнир | Программа | Источник |
|---|---|---|
| PL | [Sportcast](https://sportcast.online/sport/football) | Программа с конкретными матчами АПЛ |
| SA | [Матч ТВ](https://matchtv.ru/tvguide) | [Объявление вещателя](https://matchtv.ru/football/matchtvnews_NI2086306_Ves_italjanskij_futbol__tolko_na_Match_TV) |
| PD | [Матч ТВ](https://matchtv.ru/tvguide) | [Объявление вещателя](https://matchtv.ru/football/matchtvnews_NI2081961_Smotri_ves_ispanskij_futbol_na_Match_TV) |
| BL1 | [Okko](https://okko.sport/sport/calendar) | [Список Бундеслиги](https://www.bundesliga.com/en/bundesliga/info/broadcasters/russian-federation/ru) и [сезон вещателя](https://okko.sport/tournament/bundesliga-26-27) |
| FL1 | [Okko](https://okko.sport/sport/calendar) | [Сезон вещателя](https://okko.sport/tournament/ligue-1-mcdonalds-26-27) |
| CL | [Okko](https://okko.sport/sport/calendar) | [Справка вещателя](https://help.okko.tv/sport/sports) |

Проверены публичные страницы и соответствие события расписанию. Воспроизведение не подтверждалось: эфиры ещё не начались, Okko показывает региональное ограничение в исследовательском доступе и требует подходящую подписку. Прямые ссылки ведут на страницы событий. Программы сохраняют тип `guide`.

## Валидация

- Снимок для проверки всех ID: `data/fixtures/verified-broadcast-matches.json`; исходный одиночный снимок сохранён для исторических отчётов.
- `python -m data.validate_broadcasts data/broadcasts.ru.json --schedule data/fixtures/verified-broadcast-matches.json`: 12 match entries, 6 guide entries.
- `pytest -q tests/test_broadcasts.py tests/test_storage.py`: 49 passed, 21 skipped (не запускалась локальная YDB; код хранилища не менялся).
- Дополнительная проверка API с рабочим каталогом и снимком всех 1896 матчей: правильные URL всех 12 прямых событий, переход к программе во всех шести турнирах и перенос московского вечера на следующие сутки в Екатеринбурге.

## Публикация

Перед записью подтверждено, что рабочие таблицы ссылок не изменились после начала проверки. Каталог атомарно применён в существующей YDB `matchday`: 12 записей событий и 6 программ. Расписание матчей, таймер и код приложения 0.8.0 не менялись.

После публикации семь запросов к публичному `/api/matches` за соответствующие дни PL/FL1/BL1/CL подтвердили точные адреса и провайдеров всех 12 событий, тип `match`. Дополнительный запрос CL за 09.12.2026 подтвердил для 575422 новый календарь Okko с типом `guide`. Все проверки завершились успешно.
