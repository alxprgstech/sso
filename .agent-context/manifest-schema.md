# Схема manifest `.agent-context/manifest.json`

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Согласовано: 2026-12-16.
> Назначение: единый машиночитаемый интерфейс выбора контекста для ALXPRGS Code Agent и других агентов в проектах MP Ryazanskiy, ALXPRGS SSO и будущих.

## Версионирование

- `schema_version` — целое. Текущая общая версия: **1**.
- Обратно совместимые дополнения (новые необязательные поля, новые документы/подсказки) не повышают версию.
- Удаление/переименование/смена смысла общих полей, изменение типов или путей — повышение `schema_version`.
- Потребитель обязан:
  1. прочитать `schema_version`;
  2. если версия больше поддерживаемой — игнорировать неизвестные поля и использовать известные, либо откатиться к `entrypoint`;
  3. игнорировать поля, которых он не знает;
  4. читать `extensions` только если понимает ключ.

## Общие (core) поля

Обязательны для всех проектов:

| Поле | Тип | Смысл |
| --- | --- | --- |
| `schema_version` | int | Версия схемы |
| `name` | string | Идентификатор контекста, например `alxprgs-sso-agent-context` |
| `repository` | string | `owner/name` |
| `main_branch` | string | Основная ветка |
| `entrypoint` | string | Главный индекс, обычно `.agent-context/README.md` |
| `issue_index` | string | Индекс отчётов Issues |
| `state_file` | string | Файл состояния исследования |
| `source_revision` | string | Полный Git SHA, к которому привязан контекст |
| `audit_date` | string | `YYYY-MM-DD` |
| `language` | string | Язык документов (`ru`) |
| `generator` | string | Чем сгенерирован контекст |
| `documents` | array | Индекс документов (см. ниже) |
| `issue_reports` | object | `"<номер>": {report, group, comment_url?, issue_url?}` |
| `selection_hints` | object | `"<тип задачи>": ["<путь>", ...]` |

Необязательные общие расширения, которые рекомендуется использовать единообразно:

| Поле | Тип | Смысл |
| --- | --- | --- |
| `facts` | object | Числовые факты о репозитории на `source_revision` |
| `keywords` | array | Сквозные ключевые слова |
| `source_paths` | object | Категория → путь исходников |
| `issues_analyzed` | array[int] | Номера проанализированных Issues (дублирует ключи `issue_reports` для потребителей MP) |

## `documents[]`

Каждая запись:

```json
{
  "path": ".agent-context/architecture.md",
  "purpose": "Краткое назначение",
  "subsystems": ["architecture"],
  "keywords": ["OIDC", "PKCE"],
  "source_paths": ["backend/app", "frontend/src"],
  "related": ["backend.md"]
}
```

- `path` — от корня репозитория.
- `source_paths`/`source_files` — что проверить на изменения после `source_revision`.
- `related` — необязательное расширение.

## `selection_hints`

- Значения путей трактуются **относительно каталога `.agent-context/`** (как в MP Ryazanskiy), например `issues/<N>.md`, `backend.md`.
- `<N>` заменяется номером Issue потребителем.
- Подсказки не заменяют проверку фактических файлов.

## `issue_reports`

- Ключ — номер Issue строкой.
- `report` — путь от корня репозитория.
- `group` — тематическая группа для выбора.
- `comment_url`/`issue_url` — ссылки на опубликованные материалы (необязательны).
- Отчёты по закрытым историческим Issue допускаются как отдельный документ, но не в `issue_reports` без отчёта.

## `extensions`

Проектные данные, не входящие в общий интерфейс:

```json
"extensions": {
  "repository_url": "https://github.com/alxprgstech/sso",
  "product_version": "0.3.0",
  "migration_head": "0016_session_assurance",
  "subsystems": [ ... ],
  "proposals": { ... },
  "dependencies": { ... },
  "staleness": { ... },
  "constraints": { ... }
}
```

- Ключи `extensions` не должны дублировать core-поля.
- Потребитель, не знающий ключ, его игнорирует.

## Текущее соответствие MP и SSO

Общее ядро (schema_version, name, repository, main_branch, entrypoint, issue_index, state_file, source_revision, audit_date, language, generator, documents, issue_reports, selection_hints) совпадает по именам и смыслу.

Различия:
- MP хранит `facts` на верхнем уровне; SSO также использует `facts` (общее необязательное расширение).
- SSO хранит дополнительные данные (версия продукта, head миграций, proposals, staleness, constraints) в `extensions`, чтобы не расширять обязательное ядро.
- SSO `documents[].path` — от корня (как MP), `selection_hints` — от `.agent-context/` (как MP).

## Правила изменения

1. Сначала изменить этот документ и `schema_version` при необходимости.
2. Обновить `manifest.json` SSO и, при согласовании, manifest MP (в чужом репозитории изменения выполняет его владелец).
3. Проверить `python -m json.tool`.
4. Проверить, что `selection_hints` ссылаются на существующие файлы.
