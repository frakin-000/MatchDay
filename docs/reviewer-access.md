# Доступ проверяющего

Проверяющему нужен доступ к инфраструктуре и запуску скриптов обновления. Права назначает владелец; само приложение не требует входа.

## Через консоль

1. В [Yandex Cloud Center](https://center.yandex.cloud/) откройте организацию, раздел пользователей и пригласите `digisturm@yandex.ru`, если его ещё нет. Проверяющий должен принять приглашение.
2. В правах доступа облака `learn` (`b1gghdupu4rdnd5frrb0`) назначьте этому пользователю `resource-manager.clouds.member`: она позволяет открыть облако в консоли.
3. В [каталоге matchday](https://console.yandex.cloud/folders/b1gmcif8um82g22bfu1e) откройте **Права доступа → Настроить доступ**, выберите пользователя и добавьте роли:
   - `editor` — просмотр и обновление ресурсов учебного каталога, включая функции, контейнеры, Registry и YDB;
   - `iam.serviceAccounts.user` — использование сервисных аккаунтов при публикации версий и ревизий.
4. Сохраните изменения. Если пользователь не находится в списке, проверьте принятие приглашения в организацию.

Это простой набор прав для проверки уже развёрнутого учебного проекта, а не минимальный набор отдельных сервисных ролей. `editor` позволяет также удалять ресурсы каталога, поэтому назначайте её именно на `matchday`. Для просмотра без запуска скриптов достаточно более узких прав, но условие задания требует проверить и обновление приложения.

## Через PowerShell и Yandex CLI

Приглашение в организацию выполняется отдельно, как описано выше. Следующие команды запускает владелец со своим профилем `matchday`:

```powershell
$folderId = 'b1gmcif8um82g22bfu1e'
$cloudId = 'b1gghdupu4rdnd5frrb0'
$ycOptions = @('--profile', 'matchday', '--folder-id', $folderId, '--endpoint', 'api.cloud.yandex.net:443')
$reviewerJson = yc iam user-account get --login digisturm@yandex.ru --format json @ycOptions
if ($LASTEXITCODE -ne 0) { throw 'Не удалось найти аккаунт проверяющего' }
$reviewer = $reviewerJson | ConvertFrom-Json
if (-not $reviewer.id) { throw 'В ответе нет идентификатора пользователя' }
$subject = 'userAccount:' + $reviewer.id

yc resource-manager cloud add-access-binding $cloudId --role resource-manager.clouds.member --subject $subject @ycOptions
if ($LASTEXITCODE -ne 0) { throw 'Не удалось назначить роль на облако' }
foreach ($role in @('editor', 'iam.serviceAccounts.user')) {
    yc resource-manager folder add-access-binding $folderId --role $role --subject $subject @ycOptions
    if ($LASTEXITCODE -ne 0) { throw "Не удалось назначить роль $role" }
}
```

Посмотреть назначения:

```powershell
yc resource-manager folder list-access-bindings $folderId @ycOptions
yc resource-manager cloud list-access-bindings $cloudId @ycOptions
```

`add-access-binding` добавляет назначение, сохраняя права остальных пользователей и сервисных аккаунтов.

## Что передать проверяющему

- [Сайт MatchDay](https://d5dqkumvd5fv4f6bsokv.pzzsjmlr.apigw.yandexcloud.net).
- [Репозиторий](https://github.com/frakin-000/MatchDay).
- Каталог `matchday`, ID `b1gmcif8um82g22bfu1e`, и облако `learn`.
- Инструкцию из README: собственный профиль CLI `matchday`, локальный конфиг и три команды `Initialize-Schema.ps1`, `Update-Containers.ps1`, `Update-Functions.ps1`.

Проверяющий авторизует CLI своим аккаунтом. Личные токены владельца и содержимое `.env` передавать не требуется. Первичное создание ресурсов и назначение прав выполняет владелец; существующие назначения сервисных аккаунтов скрипты обновления переиспользуют.

После выдачи ролей проверяющий должен подтвердить доступ и запуск команд под своей учётной записью. Если скрипт сообщает об отсутствующей привязке IAM, владелец восстанавливает её до проверки: `editor` не предназначена для назначения ролей другим субъектам.

## Документация Yandex Cloud

- [Приглашение пользователя](https://yandex.cloud/ru/docs/organization/add-account-and-assign-roles).
- [Назначение роли на каталог и доступ к консоли](https://yandex.cloud/ru/docs/resource-manager/operations/folder/set-access-bindings).
- [Справочник ролей](https://yandex.cloud/ru/docs/iam/roles-reference).
