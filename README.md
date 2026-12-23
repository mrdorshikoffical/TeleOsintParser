# TeleOsint Parser v4

Веб-приложение для поиска заведений в выбранном городе, у которых **нет сайта**, **нет соцсетей** или **нет логотипа**. Источники данных: OpenStreetMap (Overpass), Nominatim, Wikidata, поисковые системы и DNS. Только стандартная библиотека Python — внешних зависимостей нет.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/mrdorshikoffical/TeleOsintParser)

## Быстрый старт на Render (бесплатно)

1. Нажмите кнопку **Deploy to Render** выше (или откройте <https://render.com/deploy?repo=https://github.com/mrdorshikoffical/TeleOsintParser>).
2. Войдите в Render через GitHub и разрешите доступ к репозиторию `mrdorshikoffical/TeleOsintParser`.
3. Render прочитает `render.yaml` и создаст веб-сервис `teleosint-parser` на плане **Free**. Нажмите **Apply / Deploy**.
4. Через 1–2 минуты сайт будет доступен по адресу вида `https://teleosint-parser.onrender.com`.

Render сам задаёт переменную `PORT`; приложение в режиме хостинга слушает `0.0.0.0:$PORT`, не открывает браузер и корректно завершается по `SIGTERM`. Health-check — `GET /api/init`.

### Настройки сервиса (уже в `render.yaml`)

| Параметр | Значение |
| --- | --- |
| Type / Runtime | Web Service, Python |
| Region | Frankfurt |
| Plan | Free |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `python teleosint/app.py` |
| Health Check Path | `/api/init` |
| Env | `TELEOSINT_HOST=0.0.0.0`, `PYTHONUNBUFFERED=1` |

Если создавать сервис вручную (New → Web Service → подключить репозиторий), укажите те же Build/Start команды и Health Check.

> **Особенности бесплатного плана Render:** сервис засыпает после ~15 минут без запросов (первый запрос после сна поднимается ~30–60 секунд), а файловая система эфемерна — кэш и сохранённые вкладки в SQLite сбрасываются при каждом деплое/перезапуске. Для постоянного хранения подключите платный Persistent Disk и задайте `TELEOSINT_CACHE_DIR` на точку монтирования (например, `/data`).

## Локальный запуск

Нужен Python 3.10+ (проверено на 3.14). Установка зависимостей не требуется.

```bash
# из корня репозитория
python teleosint/app.py
```

или на Windows просто запустите `teleosint\start.bat`. Откроется <http://127.0.0.1:5077>. Если браузер не открылся — вставьте адрес вручную. Остановить сервер: `Ctrl+C` или закрыть окно.

Windows-сборка в один `.exe` (PyInstaller) описана в `build_exe.ps1` и `teleosint/README.txt`.

## Переменные окружения

| Переменная | Назначение | По умолчанию |
| --- | --- | --- |
| `PORT` | Порт HTTP-сервера. Если задан — включается режим хостинга (слушать `0.0.0.0`, без браузера). Render задаёт её сам. | `5077` |
| `TELEOSINT_HOST` | Адрес прослушивания | `0.0.0.0` в режиме хостинга, иначе `127.0.0.1` |
| `RENDER` | Флаг платформы Render; тоже включает режим хостинга | — |
| `TELEOSINT_CACHE_DIR` | Папка для SQLite-кэша и состояния | `<папка приложения>/cache` |
| `TELEOSINT_BROWSER` | Чем открывать страницу локально: `edge`, `chrome`, `default`, `none` | `edge` |

## Структура проекта

```
teleosint/
  app.py            HTTP-сервер и API (только стандартная библиотека)
  jobs.py           фоновые задания поиска и выдача результатов порциями
  tele_parser.py    поиск кандидатов: Overpass, Nominatim, Wikidata, категории
  site_check.py     проверка сайта / соцсетей / логотипа у заведения
  cache.py          SQLite-кэш и состояние вкладок
  runtime.py        пути ресурсов (обычный запуск и PyInstaller)
  static/           style.css, script.js
  templates/        index.html
  README.txt        подробное описание для пользователя
assets/             иконка и версия для Windows-сборки
signing/            локальная подпись .exe (см. ниже)
render.yaml         Blueprint для Render
Procfile            альтернативная команда запуска (web: ...)
requirements.txt    пусто: внешних зависимостей нет
build_exe.ps1       сборка TeleOsintParser.exe
```

## API

| Метод | Путь | Описание |
| --- | --- | --- |
| `GET` | `/` | Веб-интерфейс |
| `GET` | `/api/init` | Справочник стран/городов, ниши, лимиты (используется как health-check) |
| `GET` | `/api/state` | Сохранённое состояние интерфейса и вкладок |
| `POST` | `/api/state` | Сохранить состояние интерфейса |
| `POST` | `/api/tab` | Сохранить вкладку |
| `POST` | `/api/tab/<id>/delete` | Удалить вкладку |
| `POST` | `/search` | Запустить поиск (одно активное задание на процесс) |
| `GET` | `/api/job/<id>?from=0&limit=60` | Статус задания и очередная порция результатов |
| `POST` | `/api/job/<id>/cancel` | Остановить поиск |

## Безопасность и подпись

- В репозиторий **не попадают** приватный ключ подписи и пароль от него: `signing/*.pfx` и `signing/password.txt` исключены через `.gitignore`. Не добавляйте их принудительно (`git add -f`) и не выкладывайте в публичный доступ.
- Публичный сервис на Render не имеет авторизации: любой, у кого есть ссылка, может пользоваться интерфейсом и запускать поиск. Состояние вкладок общее для всех посетителей. Если нужен закрытый доступ — ограничьте доступ на уровне Render или добавьте аутентификацию перед публичным использованием.
- Поиск выполняет исходящие HTTP-запросы к OpenStreetMap, Wikidata, поисковикам и проверяемым сайтам. Часть поисковиков может ограничивать запросы с IP-адресов дата-центров (Render) — это нормально и не является ошибкой приложения.

## Лицензия и ответственность

Проект предоставляется «как есть», без гарантий. Используйте собранные данные в соответствии с законодательством вашей страны, правилами источников (OpenStreetMap, Wikidata и др.) и уважая приватность.
