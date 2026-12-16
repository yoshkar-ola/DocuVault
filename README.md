# DocuVault

DocuVault хранит текстовые документы, выполняет полнотекстовый поиск и ограничивает доступ к результатам по ролям и правам на отдельные документы. API написан на FastAPI.

## Быстрый запуск

Из каталога `DocuVault-project` в PowerShell с запущенным Docker Desktop:

```powershell
@(
  "POSTGRES_PASSWORD=$(python -c 'import secrets; print(secrets.token_hex(24))')"
  "MONGO_PASSWORD=$(python -c 'import secrets; print(secrets.token_hex(24))')"
  "JWT_SECRET=$(python -c 'import secrets; print(secrets.token_hex(32))')"
  "DOCUVAULT_PORT=8020"
) | Set-Content -Encoding ascii .env
docker compose up --build -d --wait
docker compose exec api python -m docuvault admin
```

Пароль администратора вводится в терминале. Swagger UI доступен по адресу [localhost:8020/docs](http://localhost:8020/docs).

1. Создайте вашу вторую учётную запись через `POST /auth/register`. Новому пользователю назначается роль `reader`.
2. Войдите администратором через `POST /auth/login`. В Swagger нажмите **Authorize** и вставьте значение `access_token`. Через `PATCH /accounts/{username}/role` назначьте новой учётной записи роль `editor`.
3. Войдите редактором, обновите токен в Swagger и отправьте в `POST /documents` документ, например `{"title":"Смета","category":"finance","body":"Бюджет на разработку"}`.
4. Найдите документ через `GET /documents?q=Бюджет&category=finance`. Для предоставления доступа зарегистрируйте ещё одного читателя и вызовите `PUT /documents/{id}/readers/{username}` от имени редактора.

## API и права

| Действие | Читатель | Редактор | Администратор |
|---|---|---|---|
| Читать и искать | Документы, к которым есть доступ | Собственные и предоставленные документы | Все документы |
| Создавать | — | Да | Да |
| Изменять, удалять и управлять доступом | — | Собственные документы | Все документы |
| Назначать роли `reader` и `editor` | — | — | Да |

У пониженного до читателя редактора сохраняется доступ на чтение собственных документов. API проверяет роль по PostgreSQL при каждом запросе.

- `GET /documents` принимает `q`, `category`, `limit` и `cursor`. Для следующей страницы передайте `next_cursor` с теми же фильтрами. Результаты упорядочены от новых идентификаторов к старым.
- `GET /documents/{id}` возвращает документ с телом, `PUT` полностью заменяет его, `DELETE` удаляет его из API.
- `DELETE /documents/{id}/readers/{username}` отзывает выданное разрешение.
- `POST /auth/refresh` принимает `{"refresh_token":"..."}` и выдаёт новую пару JWT. Использованный refresh-токен сразу отзывается. Access-токен действует 15 минут, refresh-токен — 7 дней. `POST /auth/logout` отзывает переданный refresh-токен. Уже выданный access-токен действует до истечения срока.

## Хранение и поиск

PostgreSQL хранит учётные записи, сеансы, права, метаданные документов и идентификатор актуальной версии. MongoDB хранит текст и копию заголовка для полнотекстового индекса. В поиске PostgreSQL сначала ограничивает выборку доступными документами и категорией. Затем MongoDB проверяет текст актуальных версий полученной выборки. Поиск поддерживает кириллицу и латиницу с настройкой индекса `default_language=none`, без морфологии.

Новая версия текста записывается в MongoDB до переключения ссылки в PostgreSQL. При сбое между этими операциями предыдущее содержимое остаётся доступным. Старые версии и записи без ссылки PostgreSQL остаются в MongoDB. Удаление через API убирает метаданные и права, а физическая очистка таких записей требует отдельной процедуры.

## Тесты, сборка и деплой

Интеграционные тесты создают документы и учётные записи в тестовых базах. Для первого прогона в локальном окружении из раздела «Быстрый запуск» выполните:

```powershell
docker compose exec postgres createdb -U docuvault docuvault_test
docker compose run --rm -e MONGO_DATABASE=docuvault_test --user 0 --volume "${PWD}:/source:ro" --workdir /source api sh -c 'export POSTGRES_URL="${POSTGRES_URL%/*}/docuvault_test"; python -m pip install --no-cache-dir -r requirements-test.txt && python -m pytest -q -p no:cacheprovider'
```

`.gitlab-ci.yml` запускает тесты с отдельными контейнерами PostgreSQL и MongoDB. Для основной ветки пайплайн собирает образ, отправляет его в GitLab Container Registry и обновляет Kubernetes Deployment. Для сборки нужен GitLab Runner с Docker executor и поддержкой Docker-in-Docker по TLS, с общим томом `/certs/client`.

Для деплоя задайте переменную `KUBE_NAMESPACE` и GitLab-переменную типа **File** с именем `KUBECONFIG`. В выбранном namespace создайте секрет `docuvault-config` с ключами `POSTGRES_URL`, `MONGO_URL`, `JWT_SECRET` (минимум 32 байта) и, при необходимости, `MONGO_DATABASE`. Секрет `docuvault-registry` должен разрешать скачивание образа из реестра. PostgreSQL и MongoDB развертываются отдельно. После деплоя Swagger можно открыть через `kubectl -n <namespace> port-forward svc/docuvault 8020:80`. Для внешнего доступа настройте HTTPS в инфраструктуре кластера.
