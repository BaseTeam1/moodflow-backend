# Staging на Azure VM

Увесь стек на одній віртуальній машині: `postgres-db`, `fastapi-backend`, `companion-ml` і `caddy`.
Назовні відкрито лише Caddy на портах 80 і 443: він отримує HTTPS-сертифікат Let's Encrypt і передає
запити бекенду. База, бекенд і компаньйон доступні тільки всередині мережі Docker. Опис стеку:
[`../docker-compose.staging.yml`](../docker-compose.staging.yml).

Домену немає, тож використовуємо безкоштовне DNS-ім'я Azure:
`<мітка>.<регіон>.cloudapp.azure.com`, наприклад `moodflow-staging.polandcentral.cloudapp.azure.com`.

## 1. Створити VM

Розмір: **Standard_B2s** (2 vCPU, 4 GB) або щонайменше B1ms (2 GB), бо на 1 GB збірка образів не
вміститься. Образ: **Ubuntu 24.04 LTS**.

Через Azure CLI (`az login` перед цим), або так само в порталі:

```bash
az group create --name moodflow-staging --location polandcentral
az vm create --resource-group moodflow-staging --name moodflow-staging-vm \
  --image Ubuntu2404 --size Standard_B2s --admin-username azureuser --generate-ssh-keys \
  --public-ip-sku Standard --public-ip-address-dns-name moodflow-staging
az vm open-port --resource-group moodflow-staging --name moodflow-staging-vm --port 80,443 --priority 1010
```

- `--public-ip-address-dns-name` задає DNS-мітку. Вона має бути унікальною в регіоні. Повне ім'я
  показує `az vm show -d -g moodflow-staging -n moodflow-staging-vm --query fqdns -o tsv`.
  У порталі те саме налаштовується так: VM → Networking → Public IP → Configuration → DNS name label.
- IP із SKU Standard статичний, тож ім'я не «переїде».
- **SSH (порт 22)** у групі безпеки (NSG) обмеж своєю IP-адресою: VM → Networking → правило для порту 22
  → Source: My IP address. Порти 80 і 443 мають бути відкриті для всіх, інакше Let's Encrypt не видасть
  сертифікат.

## 2. Підготувати сервер

```bash
ssh azureuser@moodflow-staging.polandcentral.cloudapp.azure.com
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && exit   # перезайти, щоб група застосувалась
```

## 3. Забрати код і налаштувати

```bash
git clone https://github.com/BaseTeam1/moodflow-backend.git && cd moodflow-backend
cp .env.staging.example .env.staging
chmod 600 .env.staging
nano .env.staging
```

Заповни **нові** секрети: команди для генерації є в коментарях файлу. Не копіюй значення з ноутбука.
`STAGING_DOMAIN` — це повне DNS-ім'я з кроку 1. `ENCRYPTION_KEY` збережи в менеджері паролів: без нього
нотатки на staging не розшифрувати.

## 4. Запустити

```bash
docker compose -f docker-compose.staging.yml --env-file .env.staging up -d --build
docker compose -f docker-compose.staging.yml --env-file .env.staging ps
curl https://moodflow-staging.polandcentral.cloudapp.azure.com/health
```

Очікувана відповідь: `{"status":"ok","db_connected":true}`. Міграції застосовуються самі під час
старту бекенду. Перший сертифікат Caddy отримує за кілька секунд; якщо HTTPS не відповідає, дивись
`logs caddy` (найчастіше причина в закритому порту 80 або 443 у NSG).

Щоб не писати довгу команду щоразу:

```bash
echo "alias dcs='docker compose -f docker-compose.staging.yml --env-file .env.staging'" >> ~/.bashrc && . ~/.bashrc
```

Swagger: `https://<STAGING_DOMAIN>/docs`.

## Мобільний застосунок

```bash
flutter run --dart-define=API_BASE_URL=https://<STAGING_DOMAIN>/api/v1
```

## Щоденне

| Що | Команда |
|---|---|
| Оновити до свіжого `main` | `git pull && dcs up -d --build` |
| Логи | `dcs logs -f fastapi-backend` (або `companion-ml`, `caddy`) |
| Перезапуск | `dcs restart fastapi-backend` |
| Зупинити | `dcs down` (дані лишаються у volume; `down -v` їх **видаляє**) |
| Консоль БД | `dcs exec postgres-db psql -U moodflow -d moodflow` |

Після зміни `.env.staging` потрібен `dcs up -d`: простого `restart` недостатньо, бо він не перечитує змінні.

## Бекапи

Щоночі о 03:00 UTC, зберігаються 14 днів у `~/moodflow-backups`:

```bash
chmod +x deploy/backup.sh
(crontab -l 2>/dev/null; echo "0 3 * * * $HOME/moodflow-backend/deploy/backup.sh >> $HOME/moodflow-backup.log 2>&1") | crontab -
```

Бекап лежить на тому самому диску, що й база, і від втрати VM не захищає. Для цього раз на якийсь час
копіюй файли собі (`scp`) або в Azure Blob Storage.

Відновлення (поточні дані буде **замінено**):

```bash
dcs stop fastapi-backend
dcs exec -T postgres-db pg_restore -U moodflow -d moodflow --clean --if-exists < ~/moodflow-backups/<файл>.dump
dcs start fastapi-backend
```

Дамп розшифровується лише з тим `ENCRYPTION_KEY`, з яким його зроблено.

## Що враховано

- Rate limit на вхід, реєстрацію та коди з листів (`app/core/rate_limit.py`) рахує запити по IP
  клієнта, яку Caddy передає в `X-Forwarded-For`. Лічильники зберігаються в пам'яті одного воркера: якщо
  колись буде кілька воркерів чи реплік, їх треба перенести в Redis або Postgres.
- Версії залежностей зафіксовано в `constraints.txt`, тож образ на VM збирається з тих самих версій, на
  яких пройшли тести.
- Логи контейнерів ротуються (5 файлів по 10 MB на сервіс), тож диск ними не заповниться.
