# Развёртывание на сервере

Всё в контейнерах. На сервере нужен только Docker — ни Python, ни
PostgreSQL, ни настройки автозапуска ставить не надо.

---

## Что понадобится

VPS 2 ядра / 4 ГБ, Ubuntu 22.04 или новее. Хватит на сотню мастеров с
запасом. Домен не нужен: бот работает опросом, а не вебхуком.

---

## 1. Docker на сервере

```bash
curl -fsSL https://get.docker.com | sh
```

```bash
sudo usermod -aG docker $USER && newgrp docker
```

Проверить:

```bash
docker compose version
```

---

## 2. Забрать код

```bash
git clone <адрес-репозитория> okno && cd okno
```

---

## 3. Настройки

```bash
cp .env.example .env && nano .env
```

Обязательно заполнить:

| Переменная | Что вписать |
|---|---|
| `BOT_TOKEN` | токен от @BotFather |
| `BOT_USERNAME` | имя бота без `@` |
| `POSTGRES_PASSWORD` | придумать длинный пароль |
| `ADMIN_IDS` | ваш Telegram id — узнать командой `/id` |
| `PAY_CONTACT` | ваш ник для продления подписки |

Остальное можно оставить как есть. `WEBHOOK_BASE_URL` не трогайте —
пустой означает опрос.

За пределами России уберите зеркало образов, оно нужно только там, где
Docker Hub отвечает 403:

```bash
POSTGRES_IMAGE=postgres:16-alpine
REDIS_IMAGE=redis:7-alpine
```

---

## 4. Запуск

```bash
docker compose up -d
```

Поднимутся три контейнера: база, Redis и бот. Миграции накатятся сами.

Проверить:

```bash
docker compose ps
```

```bash
docker compose logs bot --tail 30
```

Ищите строку `polling_started`. После неё напишите боту `/ping` — ответит
«Работаю».

---

## 5. Бэкапы

Без них потеря диска означает потерю всех мастеров. Раз в сутки в 4 утра:

```bash
mkdir -p ~/okno/backups
crontab -e
```

Добавить строку:

```
0 4 * * * cd ~/okno && docker compose exec -T db pg_dump -U okno okno | gzip > backups/$(date +\%F).sql.gz && find backups -name '*.sql.gz' -mtime +30 -delete
```

Хранит 30 дней. Проверьте, что копия появилась:

```bash
ls -la ~/okno/backups
```

Восстановление:

```bash
gunzip -c backups/2026-08-19.sql.gz | docker compose exec -T db psql -U okno -d okno
```

---

## Обновление кода

```bash
git pull && docker compose build bot && docker compose up -d bot
```

Миграции накатятся при старте. Простой — несколько секунд.

---

## После перезагрузки сервера

Ничего делать не нужно: у контейнеров стоит `restart: unless-stopped`,
Docker поднимает их сам.

---

## Если что-то не так

| Симптом | Что смотреть |
|---|---|
| Бот молчит | `docker compose logs bot --tail 50` |
| `Conflict` в логе | где-то запущен второй бот с тем же токеном |
| `База недоступна` | `docker compose ps` — поднялся ли `db` |
| Кончилось место | `docker system prune -a` уберёт старые образы |

---

## Мини-приложение и вебхук — потом

Когда понадобится веб-интерфейс, добавляется домен и профиль `prod`:

```bash
DOMAIN=example.com docker compose --profile prod up -d
```

Тогда поднимутся ещё `api` и `caddy`, сертификат Caddy возьмёт сам.
Бот при этом надо перевести на вебхук, заполнив `WEBHOOK_BASE_URL`.
До этого момента ни домен, ни сертификат не нужны.
