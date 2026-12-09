# deadlines

A Russian-language assignment dashboard for students following multiple Telegram chats. Each student sees approved deadlines from their sources and keeps personal completion records. Reviewers turn Telegram announcements into assignments and resolve deadline changes.

## Материалы проекта

- [План подготовки к защите](docs/defense/preparation-plan.txt) и [сценарий демонстрации с тестовыми сообщениями](docs/defense/demo-script.txt).
- [Черновая презентация PowerPoint](docs/defense/Deadlines-EDIT.pptx) — ранняя версия на 12 слайдов. Для защиты по методичке потребуется версия на 5–6 слайдов. Приведённые в черновике показатели требуют подтверждения результатами пилота.
- [Исходное техническое задание](docs/design/original-brief.md) и [референс кабинета](docs/design/dashboard-reference.jpg). На раннем этапе проект назывался «сроки».
- Главная страница на компьютере — [до](docs/design/before-desktop.png) и [после](docs/design/after-desktop.png). Мобильный экран — [до](docs/design/before-mobile.png) и [после](docs/design/after-mobile.png).
- [Инструкция для редизайна](skills/site-redesign/SKILL.md), которую применили при обновлении главной страницы.

## Start the local demo

From this directory, run:

```sh
./demo.sh
```

Open [the dashboard](http://127.0.0.1:8017/). The first visit signs in as **Алина Морозова**, the demo reviewer. The seed uses the current Moscow date and week. Open the profile at the top right (the avatar on mobile) to switch to **Анна Лебедева** or **Иван Соколов**. After signing out, select «Выбрать демо-профиль» on the home page.

The script runs on macOS or Linux with Bash, Python 3.11+, curl, tar and internet access for the first installation. It creates a Python virtual environment, installs the locked frontend dependencies, builds React, and serves the application with FastAPI. It uses Node.js 22.13+ with npm when available. Otherwise it downloads a checksum-verified Node distribution into the checkout. No global software installation or Telegram credentials are required.

Local demo storage uses **PGlite**, a WebAssembly distribution of PostgreSQL, in `.runtime/db`. FastAPI connects over a private Unix socket. Demo transactions are serialized for PGlite’s single backend. The Docker deployment uses a regular PostgreSQL server and native transaction locking. Both run the same SQL migrations and application code. Stop with Ctrl+C. Rerun the script to resume, or use `SROKI_RUNTIME=.runtime/second-demo PORT=8018 ./demo.sh` for a separate fresh cohort. After installation, `npm run demo` starts the existing build if Node and npm are on your PATH.

### Try Telegram → dashboard

1. In **Задания из Telegram**, choose **Новое задание** twice. Open **Очередь проверки**. Find the single draft for **Самостоятельная: ряды**, check its source and fields and select **Опубликовать выбранные**. The task now appears on the dashboard.
2. Choose **Перенос срока** in the same panel. Approve the proposed edit in **Очередь проверки**. The task then moves from **Ближайшие 7 дней** to **Позже**. Open its details to see the previous deadline. The new deadline is date-only.
3. Choose **На проверку** and open **Очередь проверки**. Locate the announcement about a database schema and a report. Edit the first task, select **Добавить задание**, fill the second task, set each date and leave unknown times blank. **Опубликовать выбранные** publishes the checked tasks together and resolves the draft. **Отклонить** dismisses it. The example also works with just one task selected.
4. To apply a separate rescheduling notice, choose the existing assignment in **Связать с заданием**, confirm the revised date/time and publish. Other tasks in the source message retain their previously published state.
5. Switch to Анна, complete a task due this week and check **Выполненные**. Switch to Иван to see the same assignment still open. The toast offers **Отменить** immediately. The completed view and details let a student reopen it later.

The three canned updates are stable across replays and use dates relative to the seed. Arbitrary local Bot API fixtures can be posted by a signed-in demo reviewer through the same parser:

```sh
base=http://127.0.0.1:8017
jar=$(mktemp)
curl -fsS -c "$jar" -X POST -H 'X-Sroki-Request: 1' "$base/api/demo/login/reviewer"
curl -fsS -b "$jar" -H 'X-Sroki-Request: 1' -H 'Content-Type: application/json' \
  --data-binary @fixtures/structured.json "$base/api/demo/ingest"
rm "$jar"
```

Raw files retain their literal dates. The panel and the corresponding JSON fixture share a Telegram update ID, so replaying both is idempotent. Use a separate demo runtime to start with a fresh message history.

## Docker with PostgreSQL

With Docker running and Docker Compose v2.24+ installed:

```sh
docker compose up --build
```

Open [localhost on port 8017](http://127.0.0.1:8017/). The application waits for PostgreSQL 17, runs versioned migrations under a transaction lock, and seeds demo data once. The database persists in the Compose data volume. It accepts local connections on a socket shared only with the app container. The web port binds to loopback. Use `docker compose down` to stop while retaining data.

## Connect a real Telegram group

Use a separate deployment/database for real students. The included HTTPS configuration uses a separate Compose project named `deadlines-production` with its own data volumes. The app can connect to an existing PostgreSQL database using `DATABASE_URL`. The database role needs schema migration and row access in the app’s dedicated schema. Run one bot configuration per deployment.

1. To host the app on your Mac, sign in to [ngrok Domains](https://dashboard.ngrok.com/domains) and copy your account's assigned development domain. Its HTTPS origin remains the same across tunnel restarts. Obtain the [agent authtoken](https://dashboard.ngrok.com/get-started/your-authtoken). The tunnel makes an outbound connection from Docker to ngrok. Keep the Mac awake, online and running Docker Desktop while the group uses it. The free plan has traffic limits and first-time browser visitors may see an ngrok confirmation page. [Free-plan limits](https://ngrok.com/docs/pricing-limits/free-plan-limits)
2. In BotFather select the bot, open **Login Widget** and register the ngrok HTTPS origin and its exact callback URL, `https://YOUR_ASSIGNED_DOMAIN/api/auth/callback`. Obtain the Client ID and Client Secret and keep the default RS256 signing algorithm. [Telegram Login and OIDC](https://core.telegram.org/bots/telegram-login)

   In the project directory, create a private `.env` from `.env.example` if one does not exist. Set file permissions to 600. Enter `APP_ENV=production`, `APP_MODE=connected`, `PUBLIC_ORIGIN` (the assigned HTTPS origin, without a path), `NGROK_AUTHTOKEN`, `TELEGRAM_CLIENT_ID`, `TELEGRAM_CLIENT_SECRET`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET`. For a new webhook secret use `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Keep credentials on the host.

   Select the production Compose configuration for this shell. Run the export again in later shells before executing administrator commands. Start the service, verify public health, set the Telegram display name and register the webhook:

   ```sh
   export COMPOSE_FILE=compose.yaml:compose.https.yaml
   docker compose up -d --build
   curl --fail https://YOUR_ASSIGNED_DOMAIN/api/health
   docker compose exec app python -m server.admin bot-name
   docker compose exec app python -m server.admin webhook
   ```

   The expected health response is `{"ok":true}`. The public configuration routes the tunnel to FastAPI on the internal container network and uses a separate database volume. The tunnel container receives only its ngrok credential. For deployments that already have an HTTPS reverse proxy, use the base Compose file with connected settings and proxy to its loopback port instead.

3. Open the bot in a private chat and send `/start`. Anyone can register. The **Открыть кабинет** button launches the HTTPS dashboard inside Telegram. Confirm the displayed account name. The website also supports Telegram OpenID Connect when opened in a regular browser. A new account starts with an empty feed.
4. Send `/addchat` and use the Telegram chat picker to select a group or channel. Repeat for each source. The bot checks its own administrator status and the sender’s membership with Telegram. If the bot still needs administrator rights, it returns a setup link for the chat administrator and a retry button. The website lists pending connections and lets users unsubscribe. An administrator promotion activates intake for a requested chat. Confirmed participants see published deadlines together in their personal dashboard.
5. To get the chat’s administrator link, send `/admin` and select the group or channel. The bot checks that the sender owns or administers that chat. It returns a link of the form `https://t.me/<bot>?start=admin_<signed-chat-id>` and a button opening the website's review queue. Opening a forwarded link repeats the rights check for the recipient. The site also verifies current Telegram rights before publishing or dismissing a draft for a self-service chat.
6. Post a new announcement in the connected chat and approve it on the website. Messages and edits recognized as deadlines go to review with their source chat and topic. The bot receives new deliveries after setup. Telegram does not offer historical chat import through the Bot API. [Telegram bot visibility FAQ](https://core.telegram.org/bots/faq#what-messages-will-my-bot-get)

Webhook registration subscribes to messages, channel posts, edits, and the `my_chat_member` and `chat_member` status updates. The server verifies Telegram's secret header. Membership events invalidate cached access. Expired subscriptions are checked again on the next dashboard or bot lookup, including after server downtime. Removing the bot's administrator role pauses intake. A user who leaves a source loses access to it. The source panel shows the last accepted delivery. Demo sign-in and fixture routes are available only in demo mode. [Telegram chat membership](https://core.telegram.org/bots/api#getchatmember)

### Legacy cohort invitations

Previously configured groups, enrollments and invitation links remain available. The owner CLI supports `group`, `source`, `member`, `invite` and `revoke-invite` for those cohorts. On the first self-service connection to an existing source, its previous members receive pending subscriptions and must pass the Telegram membership check for that source. Other sources in the cohort keep their original access model.

Legacy student invitations last seven days by default. The owner can set a lifetime of 1–365 days, replace the invitation by issuing a new one, or stop future enrollments with `python -m server.admin revoke-invite 'ИВТ-2-26'`. The new bot flow uses Telegram-verified subscriptions and requires no cohort invitation.

The link contains a random token in its URL fragment. The site submits it to the backend to load the group name and begin sign-in. The database stores its hash. A one-time, browser-bound OIDC state and PKCE protect the callback. The server validates the ID token's signature, issuer, audience and expiry, then rechecks the invitation before granting membership. Sessions expire after 14 days and use opaque tokens in HttpOnly, Secure, SameSite=Lax cookies. The database stores a hash of each session token and checks live membership and role on access.

### Using the bot

| Private command | Response |
| --- | --- |
| `/start` | Register a personal account and open the dashboard |
| `/addchat` | Choose a Telegram group or channel to follow |
| `/admin` | Verify administrator rights and get the chat's reusable setup link |
| `/id` | Show the sender's own numeric Telegram ID |
| `/deadlines` | Up to five upcoming incomplete assignments across the sender's sources |
| `/help` | Show the command guide |

The webhook checks the private sender against the private chat ID. Website sign-in and bot commands use the same Telegram account. Completion on the website removes an assignment from the bot's next lookup. When the selected sources span time zones, the bot labels timed deadlines with the source time zone.

The webhook returns a Bot API `sendMessage` response to Telegram. It records the command update ID for retry deduplication. Buttons in new bot replies launch a Telegram Mini App. The server verifies Telegram’s production Ed25519 signature, bot ID and timestamp before displaying the account name. Confirmation redeems a launch once and creates the same type of personal account as browser sign-in. Launch data expires after ten minutes. [Telegram Mini App verification](https://core.telegram.org/bots/webapps#validating-data-for-third-party-use) Telegram handles the message delivery itself and does not return a delivery receipt for this response method. To check the live setup, send `/deadlines` from an enrolled student's private chat after posting a future assignment in a configured source and approving it in the review queue. [Bot API webhook replies](https://core.telegram.org/bots/api#making-requests-when-getting-updates)

## Announcement format and review

The included `deadline_extractor.py` detects Russian and English deadlines locally. Each new message, caption or edit is evaluated against the original message timestamp in the source group's time zone. Only a positive result creates a review draft, with one editable row per detected deadline. Ordinary conversation, including meetings, cancellations and messages about work already submitted, is filtered according to the extractor’s scoring rules.

For example, `Lab 3 due Friday 23:59` gives one timed deadline. A list can use a deadline header and keep explicit subject and title columns:

```text
Дедлайны:
Математический анализ | Задачи 5.1–5.8 | 04.12.2026 23:59
Дискретная математика | Обход графа | 07.12.2026
```

The same relevance check applies to structured rows. For accepted rows, the editor retains the explicit subject and title. Free-text candidates use the extracted title and description; reviewers can select a missing subject. Date and time spans are highlighted in the original text, approximate dates are labelled, and a missing time stays empty. No deadline is published automatically. If a new edit is no longer relevant, any pending draft for its previous version is withdrawn. An already approved assignment remains available until a reviewer approves a deadline change.

The review queue, published task details and bot deadline list show the Telegram chat title and topic. Topic names come from creation and rename events or a reply quoting the topic service message. When the bot only knows the thread ID, the queue displays the number and lets the reviewer supply the name on publication. Each new assignment points to the exact message version approved by the reviewer. Older records use the original delivery and configured source label when Telegram metadata is unavailable.

The database retains text and captions for accepted announcements. New ignored or stale deliveries retain only the identifiers and timestamps needed for deduplication and ordering. Supported public and private message links follow Telegram’s chat and message identifiers. For basic groups without usable links, assignment details show the source label, message number and original announcement.

Each update is transactional. A unique delivery key handles retries, a per-group database lock serializes publishing, and the message revision timestamp plus update ID resolves out-of-order delivery. Previously published rows are matched by subject and title when proposing an edit. Reviewers confirm the target of uncertain matches. Review actions also check the pending draft and expected assignment revision. A deadline change retains its old and new values and the source notice. Completions have a unique assignment/student key and modify only the local database.

## Time and progress

- Explicit deadlines become overdue at the supplied local time. A date-only deadline stays open up to the next local midnight. Dates and calendar boundaries use the group timezone. Times are displayed in that timezone.
- The featured task is the earliest visible open assignment still due. Open rows sort by date, then time, with date-only work last on its day. The next-seven-days section includes tomorrow through today plus seven.
- The weekly numerator counts this student’s completed tasks due Monday through Sunday. The denominator counts every published task in that week. Filters affect the list and its section counts; weekly progress keeps its full-group denominator. The calendar dots respect search and subject. Subject counts respect search and selected date.
- The completed summary uses actual completion timestamps in the rolling previous seven days. A student earns credit for finishing overdue work. Reopening removes the current completion mark.

## Automated checks

Use the demo installer once to install the frontend dependencies. For direct commands, use Node 22.13+ on PATH or the checkout-local Node binary created by the installer. The backend test runner creates an in-memory PostgreSQL/PGlite instance; each test uses a disposable schema.

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/ruff check server tests
.venv/bin/ruff format --check server tests
npm run lint
npm run build
npm run test:ui
node scripts/demo.mjs --test
docker compose config --quiet
```

To run the same backend suite against full PostgreSQL, set `DATABASE_URL` to a **test database** whose role can create schemas and run `.venv/bin/python -m pytest -q tests`. The suite creates and drops only its generated schemas. It covers duplicate and concurrent delivery, edits, captions, reviewed splits and rescheduling, personal completion, date boundaries, role and group isolation, webhook authentication, signed OIDC callbacks using local test keys, self-service enrollment, and the handling of rotated, revoked and expired invitations. Frontend tests render React components and check filtering, date selection, 3/8 → 38%, empty states, completion/reopen, undo and failed-save rollback/retry, and the student invitation screen.

The local checks use Telegram update fixtures and a simulated OIDC provider. Live sign-in, BotFather settings and external webhook delivery require the owner's credentials and an HTTPS host.

## Project layout

| Location | Responsibility |
| --- | --- |
| `frontend/src/` | React/TypeScript dashboard, accessible calendar and dialogs, review editor |
| `server/app.py`, `server/auth.py` | FastAPI routes, personal dashboard, sessions and Telegram OIDC |
| `server/bot.py` | Private Telegram commands, personal deadline lookup and webhook replies |
| `server/ingest.py` | Shared parser, delivery deduplication, review and publication |
| `server/migrations/` | Ordered, transactional PostgreSQL schema migrations |
| `server/seed.py`, `fixtures/` | Week-relative demo data and local Bot API updates |
| `server/chats.py`, `server/miniapp.py` | Telegram-verified chat subscriptions, moderator checks and Mini App launch verification |
| `server/admin.py` | Operator provisioning and webhook registration |
| `tests/` | API/database integration and React interaction tests |

Roboto is served locally, including its Cyrillic subset. Its license is in `frontend/public/fonts/LICENSE`.
