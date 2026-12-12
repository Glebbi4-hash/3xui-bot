# 3x-ui Telegram Bot & GleBot App

Telegram-бот и встроенное **Telegram Mini App (GleBot App)** для управления VPN-подписками, клиентами и сервером на базе панели [3x-ui](https://github.com/MHSanaei/3x-ui).

## Совместимость

| Версия 3x-ui | Статус |
|---|---|
| 2.x | Поддерживается |
| 3.x (3.6.0 — **3.12.0**) | Поддерживается (Bearer `API_TOKEN`, включая `settings` как JSON-объект и `clientStats: null`) |

## Возможности

### Для администратора (Telegram-бот)

| Функция | Описание |
|---|---|
| 👥 Управление клиентами (`handlers/admin_clients.py`) | Поиск по имени/TG ID/`@username`, группы, смена срока/устройств/лимита, пауза, привязка профилей к инбаундам, ссылка/QR, сброс трафика, удаление |
| 📋 Инбаунды | Обзор всех инбаундов с трафиком и количеством клиентов |
| ➕ Добавить клиента | Тип (Подписка/Доступ), email, устройства, срок, группа |
| 🔑 Одобрение заявок | Инбаунд → Срок → Устройства → клиент получает подписку и QR; защита длины `callback_data` (≤ 64 байт UTF-8) и проверка доставки админам |
| ⏳ Продление подписки | Одобрение запроса на продление от клиента |
| 🖥 Статистика сервера | CPU, RAM, диск, сеть, аптайм, инбаунды и активные клиенты |
| 📊 Сводка подписок | `/subscription_stats` в личном чате администратора — уникальные `subId` по Telegram ID (включая истёкшие и отключённые) |
| 📊 Мониторинг | Топ-15 клиентов по трафику + статус 🟢 онлайн / 🔴 офлайн / ⚫ отключён |
| 🔔 Автонапоминания | Уведомление клиенту за 3 и за 1 день до конца подписки с кнопкой «Продлить» |
| 📁 Бэкап и восстановление | Выгрузка `x-ui.db`; восстановление с проверкой целостности SQLite (`PRAGMA quick_check` + таблица `inbounds`), подтверждением кнопкой, остановкой `x-ui` и очисткой `-wal`/`-shm` |
| 🔄 Перезапуск | Перезапуск Xray или панели |
| 💳 Платежи | Карточка «Платёж №N» с кнопками «Подтвердить» / «Отклонить», восстановление зависшего статуса `applying`, `/payments` |
| 📨 Рассылка «Клуб» | `/club_test` — объявление себе, `/club_send` — предпросмотр получателей и рассылка всем клиентам с `tgId` |

### Для пользователя (Telegram-бот)

| Функция | Описание |
|---|---|
| 🔑 Запросить доступ | Имя → Срок → Количество устройств → Заявка администратору |
| 📋 Мои активные подписки | Список всех подписок с деталями, ссылкой подписки и QR-кодом |
| ⏳ Продлить подписку | Правила клуба → оплата взноса по СБП с кодом платежа → «Я оплатил» |
| 📜 `/terms`, `/paysupport` | Полные правила клуба и связь по вопросам оплаты |
| 🔔 Напоминание об окончании | Автоуведомление за 3 и за 1 день с кнопкой «Продлить» |
| 📱 Инструкция | Установка Happ для Android и iOS |
| 🔍 Ревизия доступов | Проверка всех учётных записей, привязанных к Telegram ID |

## GleBot App (Telegram Mini App)

Встроенный веб-интерфейс на `aiohttp` (`mini_app.py`, `miniapp_workflows.py`, фронтенд в `miniapp/`), запускается вместе с ботом на `127.0.0.1:18791` и публикуется через Nginx по HTTPS (`/bot-admin/`).

- **Авторизация:** проверка подписи Telegram WebApp `initData` (`HMAC-SHA256` с ключом от `BOT_TOKEN`, проверка свежести `auth_date` и принадлежности к `ADMIN_IDS` для административных разделов).
- **Разделы администратора:**
  - **Клиенты** — поиск, фильтр по группам, карточка клиента, смена срока/лимита устройств/группы, пауза, привязка и отвязка профилей по инбаундам, ссылки профилей/подписок и QR-код, сброс трафика, удаление и создание новых записей.
  - **Очередь** — заявки на доступ и платежи (одобрение, отклонение, сверка зависшего статуса `applying`).
  - **Сервер** — загрузка CPU/RAM/диска, аптайм, список инбаундов, топ клиентов по трафику с онлайн-индикаторами, сводка по подпискам, перезапуск Xray и панели, скачивание и валидируемое восстановление `x-ui.db`.
  - **Рассылка** — редактирование текста объявления, выбор получателей, тестовая отправка и отчёт о доставке.
- **Разделы пользователя:**
  - **Подписки** — статус, ссылка подписки, сохранение/просмотр QR-кода, учёт трафика за текущий месяц и за всё время (`miniapp_traffic` в `club.db`), принятие правил клуба и оплата взноса по СБП.
  - **Доступ** — подача заявки на подключение с выбором числа устройств и срока.
  - **Помощь** — контакты поддержки и правила клуба.

### Reverse proxy в Nginx для GleBot App

```nginx
location = /bot-admin {
    return 308 /bot-admin/;
}
location = /bot-admin/api/server/restore {
    client_max_body_size 12m;
    proxy_intercept_errors off;
    proxy_set_header Host $host;
    proxy_http_version 1.1;
    proxy_pass http://127.0.0.1:18791/api/server/restore;
}
location ^~ /bot-admin/ {
    client_max_body_size 16k;
    proxy_intercept_errors off;
    proxy_set_header Host $host;
    proxy_http_version 1.1;
    proxy_pass http://127.0.0.1:18791/;
}
```

## Автоматические уведомления и учёт трафика

- **Напоминания об истечении:** планировщик `AsyncIOScheduler` ежедневно в **18:00 МСК** проверяет сроки подписок и отправляет уведомление **за 3 и за 1 день** до окончания (`tasks.py`). Бессрочные и отключённые подписки не проверяются.
- **Учёт трафика Mini App:** фоновая задача в `miniapp_workflows.py` каждые 5 минут обновляет накопительную статистику (`miniapp_traffic` в `club.db`) для отображения трафика за месяц и за всё время.

## Членский взнос (оплата)

Логика оплаты хранится в SQLite `club.db` (таблицы `payments`, `rules_accept`, `miniapp_access_requests`, `miniapp_traffic`):

1. «⏳ Продлить» → правила клуба (`RULES_VERSION`).
2. Экран оплаты: сумма `CLUB_FEE`, СБП `PAY_PHONE`, банк `PAY_BANK`, получатель `PAY_NAME`, комментарий «Взнос N» → «✅ Я оплатил».
3. Админ подтверждает платёж в боте или в GleBot App: продление применяется на `CLUB_PERIOD_DAYS` через 3x-ui API с сохранением UUID и `subId`. Статус `applying` сохраняет целевой `new_expiry` для безопасной сверки при сбое.

## Быстрый старт

### 1. Развернуть на сервере

```bash
git clone https://github.com/Glebbi4-hash/3xui-bot.git /opt/3xui-bot
cd /opt/3xui-bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && nano .env
```

### 2. Заполнить `.env`

```env
BOT_TOKEN=1234567890:AAxxxx...
ADMIN_IDS=123456789

PANEL_URL=https://your-domain.com:PORT/WEBPATH
API_TOKEN=ваш_api_токен
SUB_URL=https://your-domain.com:SUB_PORT/SUB_PATH/

DEFAULT_TRAFFIC_GB=0
DEFAULT_EXPIRE_DAYS=30
```

Для 3x-ui v3.x API-токен создаётся в `Settings → Security → API Token → New Token`.

### 3. Запустить через systemd

```bash
cp 3xui-bot.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now 3xui-bot
systemctl status 3xui-bot
journalctl -u 3xui-bot -f
```

## Структура проекта

```text
3xui-bot/
├── bot.py                        # Точка входа, роутеры, APScheduler и запуск Mini App
├── config.py                     # Загрузка конфигурации из .env
├── mini_app.py                   # aiohttp-сервер GleBot App и проверка Telegram initData
├── miniapp_workflows.py          # API-обработчики и бизнес-логика Mini App
├── miniapp/                      # Статика фронтенда GleBot App (HTML, CSS, JS, иконки)
├── tasks.py                      # Ежедневная проверка истекающих подписок (18:00 МСК)
├── requirements.txt
├── .env.example
├── 3xui-bot.service
├── handlers/
│   ├── start.py                  # Главное меню, инбаунды, бэкап/валидируемое восстановление, рестарт
│   ├── admin_clients.py          # Расширенное меню управления клиентами для админа
│   ├── clients.py                # Операции с клиентами
│   ├── requests.py               # Заявки на доступ, инструкции, пользовательские подписки
│   ├── club.py                   # Рассылка клуба, ревизия доступов, /subscription_stats
│   ├── payments.py               # Приём и подтверждение членских взносов (SQLite club.db)
│   ├── server_stats.py           # Системная и 3x-ui статистика
│   ├── monitoring.py             # Топ клиентов по трафику и онлайн-статус
│   ├── connection.py             # Ссылки подключения
│   └── states.py                 # FSM-состояния
├── services/
│   ├── xui_client.py             # Асинхронный клиент API 3x-ui v2/v3.x
│   ├── client_directory.py       # Универсальный каталог ClientRecord (3x-ui 3.x)
│   └── subscriptions.py          # Агрегация подписок по Telegram ID и subId
├── keyboards/
│   └── inline.py
└── utils/
    └── helpers.py                # AdminMiddleware и форматирование
```

## Безопасность

- Все административные роутеры (`start`, `admin_clients`, `clients`, `connection`, `monitoring`, `server_stats`, `requests.admin_router`) защищены `AdminMiddleware` с проверкой `ADMIN_IDS`; команды `club` и `payments` также проверяют `ADMIN_IDS`.
- В GleBot App каждый запрос проверяет HMAC-SHA256 подпись `X-Telegram-Init-Data` и срок действия `auth_date`; административные маршруты (`/api/queue`, `/api/server`, `/api/broadcast`, `/api/clients/*`) отклоняют не-админов.
- Восстановление `x-ui.db` проверяет целостность SQLite (`PRAGMA quick_check`), структуру схемы и требует явного подтверждения.
- Если сервер находится в сети с блокировкой `api.telegram.org`, задайте `HTTPS_PROXY=socks5://127.0.0.1:10808` в `.env` (требует `aiohttp-socks`). На зарубежных серверах (например, PRX-NEW) прокси не нужен.
