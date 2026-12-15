# 6. Публикация в Yandex Cloud через PowerShell

## Подготовить входные параметры

Работать из корня репозитория в PowerShell 7. Перед первой публикацией проверить `yc version`, `yc config get folder-id`, `docker version` и `git rev-parse --short HEAD`. Подготовить профиль Yandex CLI с доступом к учебному каталогу. Локальную конфигурацию создать из будущего шаблона `infra/config.example.json`.

| Параметр | Откуда взять |
|---|---|
| `folderId`, профиль CLI | Выбранный каталог и профиль из `yc init` |
| `prefix`, `bucketName` | Для ресурсов использовать префикс `matchday`; для бакета добавить уникальный суффикс каталога |
| `secretId`, `secretVersionId`, `secretKey` | В Lockbox создать секрет со значением API-ключа football-data.org. В конфиге сохранить идентификаторы и название поля. Связать поле с переменной импортёра. [Передача секрета в функцию](https://yandex.cloud/ru/docs/functions/operations/function/lockbox-secret-transmit) |
| `version` | По умолчанию брать короткий идентификатор Git-коммита. Подставить его в статику и обе ревизии |

ID создаваемых ресурсов, адреса контейнеров и параметры YDB скрипт получает из JSON-вывода `yc`. При каждом запуске проверяет каталог и ищет ресурсы по согласованным именам. Обрабатывать ненулевой код завершения внешней команды сразу и выводить имя незавершённого шага.

## Порядок первой публикации

1. Создать приватный бакет, Container Registry, Serverless YDB и сервисные аккаунты. Дождаться готовности базы и собрать параметры подключения. Аккаунт шлюза читает объекты и вызывает маршрутизатор; аккаунт таймера вызывает импортёр. Импортёру требуется запись в YDB и чтение секрета, маршрутизатору — изменение счётчика и вызов двух контейнеров, репликам — чтение YDB и получение образа из реестра. Дать права в границах ресурсов проекта. [Настройка YDB](https://yandex.cloud/ru/docs/ydb/quickstart) · [Ревизия и права на образ](https://yandex.cloud/ru/docs/serverless-containers/operations/manage-revision)
2. Запустить команду схемы. Обёртка получает endpoint через `yc ydb database get` и вызывает Python в отдельном режиме применения схемы с учётными данными оператора. В этом режиме создать таблицы, индекс и начальную строку из [плана хранения](03-storage-sync.md).
3. Настроить Docker для Yandex Container Registry, собрать образ для Linux amd64, присвоить тег версии и отправить в реестр. Создать контейнеры A и B. Для каждого выполнить `yc serverless container revision deploy` с адресом образа, его сервисным аккаунтом, версией, ID реплики и параметрами YDB. Сохранить выданные платформой URL обоих контейнеров. [Публикация контейнерного приложения](https://yandex.cloud/ru/docs/container-registry/tutorials/deploy-app-container)
4. Собрать отдельные ZIP-пакеты маршрутизатора и импортёра с Python-кодом и списком зависимостей. Создать функции, затем опубликовать версии через `yc serverless function version create`. Настроить runtime Python 3.12, точку входа, память, таймаут, аккаунт и переменные. Передать URL контейнеров маршрутизатору, привязку Lockbox — импортёру. [Создание версии функции](https://yandex.cloud/ru/docs/functions/operations/function/version-manage)
5. Запустить импорт и проверить пять записей в `sync_state`. Затем загрузить проверенный каталог трансляций. Создать таймер раз в шесть часов с целью «функция импорта». Проверить фактическое время срабатывания по логам. [Создание таймера](https://yandex.cloud/ru/docs/functions/operations/trigger/timer-create)
6. Загрузить CSS, JS и HTML с правильными MIME-типами в бакет через `yc storage s3`. Использовать версионные имена ресурсов, главный HTML загружать последним. Сформировать OpenAPI из шаблона. Маршрут `/` читает `index.html`, `/assets/{file}` читает соответствующий объект, `GET /api/matches` вызывает маршрутизатор. Создать или обновить Gateway. Вывести служебный HTTPS-адрес. [Раздача статики](https://yandex.cloud/ru/docs/api-gateway/concepts/extensions/object-storage) · [Вызов функции из шлюза](https://yandex.cloud/ru/docs/api-gateway/concepts/extensions/cloud-functions)

## Интерфейс будущих скриптов

Все команды принимать с параметром `-Config`. Первая вызывает остальные по зависимостям. Отдельные команды пригодятся для изменений и проверки преподавателем.

```powershell
./scripts/Deploy-All.ps1 -Config ./infra/config.local.json
./scripts/Initialize-Schema.ps1 -Config ./infra/config.local.json
./scripts/Update-Containers.ps1 -Config ./infra/config.local.json
./scripts/Update-Functions.ps1 -Config ./infra/config.local.json
./scripts/Publish-Broadcasts.ps1 -Config ./infra/config.local.json -File ./data/broadcasts.ru.json
```

Для первого импорта допускается пустой каталог ссылок. После получения реальных ID матчей заполнить JSON и запустить только `Publish-Broadcasts.ps1`. При сбое второго контейнера или одной функции исправить причину и повторить соответствующую команду. Проверять достижение нужной версии у обоих ресурсов. Повторный запуск должен использовать ранее созданные базу, бакет и таймер.

**Готовность этапа.** В новом окне браузера открывается публичный сайт, видны версии, выдаются реальные матчи. Сохранить URL и перейти к [приёмке](07-acceptance.md).
