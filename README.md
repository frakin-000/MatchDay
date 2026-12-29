# MatchDay

Расписание футбольных матчей с выбором даты, лиги и часового пояса. Показывает результаты завершённых игр и ссылки на страницы трансляций или программы вещателей.

**[Открыть приложение](https://d5dqkumvd5fv4f6bsokv.pzzsjmlr.apigw.yandexcloud.net)** · Версия `0.9.0`

Поддерживаются АПЛ, Бундеслига, Серия А, Лига 1, Ла Лига и Лига чемпионов. Расписание и результаты обновляются каждые пять минут из football-data.org, ссылки на трансляции собираются каждый час. Доступность видео зависит от вещателя, региона и подписки.

## Как устроено

```mermaid
flowchart LR
    Browser[Браузер] --> Gateway[API Gateway]
    Gateway --> Static[Object Storage: HTML, CSS, JS]
    Gateway --> Router[Функция маршрутизации]
    Router --> A[Serverless Container A]
    Router --> B[Serverless Container B]
    Router --> YDB[(Serverless YDB)]
    A --> YDB
    B --> YDB
    Timer[Таймеры] --> Functions[Импорт расписания и сбор ссылок]
    Functions --> YDB
```

Фронтенд — HTML, CSS и JavaScript, API — Python и FastAPI. Реплики используют общую YDB; маршрутизатор хранит в ней очередь A/B. Последовательные запросы при отсутствии другого трафика чередуют реплики. Версии страницы, API и идентификатор реплики видны внизу страницы.

Сайт открыт без регистрации, внутренние контейнеры доступны через IAM. Секрет поставщика хранится в Lockbox. Постоянно подготовленные экземпляры не используются.

## Локальный запуск

Нужны Python 3.12 и PowerShell 7. Из корня проекта:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\scripts\run-demo.ps1
```

Открыть [демо с учебными матчами](http://127.0.0.1:8000/?date=2026-12-19&tz=Asia%2FYekaterinburg). Для демо не нужны облако, база и токен. Данные хранятся в памяти до остановки сервера, ссылки `example.org` служат примерами.

Для локальной YDB нужен Docker Desktop с Linux-контейнерами:

```powershell
docker compose up -d ydb
.\.venv\Scripts\python.exe -m db.manage schema
.\.venv\Scripts\python.exe -m data.import_schedule --fixture data/fixtures/storage-matches.json --league PL --league BL1
.\.venv\Scripts\python.exe -m db.manage catalog --file data/fixtures/broadcasts.ru.json
.\scripts\run-ydb.ps1
```

Дождитесь готовности YDB перед созданием схемы. API запустится на `http://127.0.0.1:8001`; база сохраняется в Docker-томе `ydb_data`.

## Развёртывание в Yandex Cloud

Дополнительно нужен Yandex CLI. Первый запуск выполняет владелец каталога `matchday`; [доступ проверяющего](docs/reviewer-access.md) настраивается отдельно.

1. Создать профиль командой `yc init --profile matchday` и выбрать учебное облако и каталог.
2. Скопировать `infra/config.example.json` в `infra/config.local.json`. Проверить `folderId`, профиль, префикс ресурсов и уникальное имя бакета. Скрипты ожидают каталог с именем `matchday`.
3. Указать `FOOTBALL_DATA_TOKEN` в окружении или локальном `.env`. Пример переменных — [.env.example](.env.example). Для существующего развёртывания используется прежний секрет Lockbox.
4. Выполнить:

```powershell
.\scripts\Deploy-All.ps1 -Config .\infra\config.local.json
```

Команда создаёт ресурсы и схему, публикует контейнеры и функции, загружает расписание и каталог ссылок, включает таймеры и публикует сайт.

Обязательные команды для обновления существующего приложения:

```powershell
.\scripts\Initialize-Schema.ps1 -Config .\infra\config.local.json
.\scripts\Update-Containers.ps1 -Config .\infra\config.local.json
.\scripts\Update-Functions.ps1 -Config .\infra\config.local.json
```

Публикация фронтенда и проверка сайта:

```powershell
.\.venv\Scripts\python.exe -m scripts.cloud site --config infra/config.local.json
.\.venv\Scripts\python.exe -m scripts.check_cloud --url https://d5dqkumvd5fv4f6bsokv.pzzsjmlr.apigw.yandexcloud.net
```

Для одного выпуска используйте одинаковое значение `version` в конфиге при обновлении контейнеров, функций и статики. Пустое значение заменяется коротким SHA текущего коммита. `.env`, локальный конфиг и каталог сборки `.build/` не попадают в Git.

Serverless уменьшает расходы при небольшом трафике, но не гарантирует бесплатную работу. За 30 дней таймеры дают 8640 запусков импорта и 720 запусков сборщика; итоговые расходы зависят от YDB, времени исполнения, хранения и свободных пакетов аккаунта. Проверять начисления следует в Billing.

## Проверки

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm test
```

Для JavaScript-тестов нужен Node.js; устанавливать npm-пакеты не требуется. Проверки YDB по умолчанию пропускаются. Для полного набора сначала запустите локальную YDB из `compose.yaml`, затем:

```powershell
$env:MATCHDAY_TEST_YDB = '1'
.\.venv\Scripts\python.exe -m pytest -q
```

## Структура

| Каталог | Содержимое |
| --- | --- |
| `frontend/` | Статическая страница |
| `backend/` | HTTP API и примеры ответов |
| `data/` | Получение расписания, каталог ссылок и тестовые данные |
| `db/` | Схема YDB и операции с данными |
| `functions/` | Обработчики облачных функций |
| `scripts/` | Развёртывание и диагностика |
| `infra/` | Пример конфигурации и зависимости облачных компонентов |
| `tests/` | Python- и JavaScript-тесты |
