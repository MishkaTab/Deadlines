# deadlines

A Russian-language assignment dashboard for a university study group. Students share published deadlines and keep personal completion records. Reviewers turn Telegram announcements into assignments and resolve deadline changes.

## Start the local demo

From this directory, run:

```sh
./demo.sh
```

Open [the dashboard](http://127.0.0.1:8017/). The first visit signs in as **Алина Морозова**, the demo reviewer. The seed uses the current Moscow date and week. Click the profile at the bottom of the sidebar (the avatar on mobile) to switch to **Анна Лебедева** or **Иван Соколов**. Sign-out returns to a profile chooser.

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

   Open the bot's private chat and send `/start`. The **Открыть кабинет** button should lead to your public HTTPS origin. The first reviewer can send `/id` to see the numeric Telegram user ID needed for their role. You can rerun the registration command after changing the public URL or webhook secret.

3. Add the bot to the source group. For ordinary group announcements, make the bot an administrator or disable group privacy in BotFather and re-add it as needed. For channels, add it to the channel with access to posts. A privacy-enabled regular group bot receives a limited set of commands, replies and service updates. Plan around new deliveries after setup. Bots do not provide a historical chat import. [Telegram bot visibility FAQ](https://core.telegram.org/bots/faq#what-messages-will-my-bot-get)
4. Create the study group, assign its first reviewer and connect the source. Set `REVIEWER_TELEGRAM_ID` to the numeric **user ID** returned by `/id` and `SOURCE_CHAT_ID` to the numeric **chat ID** for the announcement group or channel. Use a different group name from the demo when sharing a development database.

```sh
docker compose exec app python -m server.admin group 'ИВТ-2-26' --timezone Europe/Moscow
docker compose exec app python -m server.admin member 'ИВТ-2-26' "$REVIEWER_TELEGRAM_ID" 'Мария Иванова' reviewer
docker compose exec app python -m server.admin source 'ИВТ-2-26' "$SOURCE_CHAT_ID" 'Объявления группы'
```

5. Issue an invitation on the server and share the printed link in the intended group's chat.

   ```sh
   docker compose exec app python -m server.admin invite 'ИВТ-2-26' --days 7
   ```

   Students open the link, check the group name and select **Вступить через Telegram**. The server verifies their Telegram identity, creates their profile on first use and grants the student role in this group. They immediately see its published assignments. Returning students can use **Войти через Telegram** on the home page. An account in several groups opens the most recently joined by invitation on ordinary sign-in and in the bot. Accounts with only manually provisioned memberships default to the earliest created group.

6. Post an announcement in the configured chat, approve the draft, then edit its deadline and approve the new draft. The webhook registration subscribes to `message`, `channel_post`, `edited_message`, and `edited_channel_post`. Telegram sends updates to `/api/telegram/webhook`. The server checks the secret header on every delivery and the configured source chat ID before importing announcements. Keep stable HTTPS ingress. A webhook and long polling cannot consume the same bot stream at the same time. [Telegram setWebhook](https://core.telegram.org/bots/api#setwebhook)

The source panel reports the last accepted delivery or that it is waiting for its first announcement. It describes observed delivery, without probing Telegram on every dashboard visit. Demo login and fixture routes return 404 in connected mode. Production startup rejects demo mode.

### Managing invitations

The owner CLI issues one current multi-use invitation per group. The default lifetime is seven days, with a configurable range of 1–365 days. Anyone with the link and a verified Telegram account can enroll, including someone who receives a forwarded link. Sharing the invitation in a private chat limits its initial audience. Telegram chat membership is not checked. To admit specific students individually, the owner can use the existing `member` command instead.

Running `invite` again replaces the group's link. To stop new enrollments immediately, run:

```sh
docker compose exec app python -m server.admin revoke-invite 'ИВТ-2-26'
```

Expiration, rotation and revocation also apply to students still completing Telegram sign-in. Existing members retain access. Redeeming a link preserves an existing member's role and completion history. Only the owner CLI can grant the reviewer role.

The link contains a random token in its URL fragment. The site submits it to the backend to load the group name and begin sign-in. The database stores its hash. A one-time, browser-bound OIDC state and PKCE protect the callback. The server validates the ID token's signature, issuer, audience and expiry, then rechecks the invitation before granting membership. Sessions expire after 14 days and use opaque tokens in HttpOnly, Secure, SameSite=Lax cookies. The database stores a hash of each session token and checks live membership and role on access.

### Using the bot

| Private command | Response |
| --- | --- |
| `/start` | A welcome message and a button that opens the dashboard |
| `/id` | The sender's own numeric Telegram ID to share with the group administrator |
| `/deadlines` | Up to five upcoming, incomplete assignments from the sender's enrolled group, in deadline order |
| `/help` | A short Russian command guide |

Telegram delivers commands to the same FastAPI webhook that receives announcements. A personal deadline lookup checks the Telegram sender against the private chat ID and reads current membership and completions from PostgreSQL. Date-only tasks show the date; timed tasks show local group time. Completing a task on the website removes it from the next bot lookup. A student waiting for enrollment is directed to request a group invitation.

The webhook returns a Bot API `sendMessage` response to Telegram. It records the command update ID for retry deduplication. The button opens the regular website sign-in flow. Telegram handles the message delivery itself and does not return a delivery receipt for this response method. To check the live setup, send `/deadlines` from an enrolled student's private chat after posting a future assignment in a configured source and approving it in the review queue. [Bot API webhook replies](https://core.telegram.org/bots/api#making-requests-when-getting-updates)

## Announcement format and review

Use **one task per line**, with the subject, title and local deadline separated by literal vertical bars:

```text
Математический анализ | Задачи 5.1–5.8 | 04.12.2026 23:59
Дискретная математика | Обход графа | 07.12.2026
```

The supported date is DD.MM.YYYY; use HH:MM in 24-hour local time when specified. Every imported announcement, including structured messages and edits, enters the review queue. The parser fills in the draft. Only an authorized reviewer can publish selected rows. Pending or dismissed edits leave the published assignment and its completion marks intact. New subjects are created on approval. A missing time stays null. Reviewers can correct incomplete dates, split captions, and link rescheduling notices before publication. The parser can recognize an existing subject, an explicit date/time, and **сегодня**, **завтра** or **послезавтра** relative to the original Telegram timestamp in the group’s timezone. Reviewers can divide a single sentence into several assignments and leave out unrelated lines.

The review queue, published task details and bot deadline list show the Telegram chat title and topic. Topic names come from creation and rename events or a reply quoting the topic service message. When the bot only knows the thread ID, the queue displays the number and lets the reviewer supply the name on publication. Each new assignment points to the exact message version approved by the reviewer. Older records use the original delivery and configured source label when Telegram metadata is unavailable.

The database records source chat, message and update IDs, initial and edited text/captions, original and revision timestamps, source labels and available Telegram links. A delivery log retains the input even for late, superseded updates. Supported public and private message links follow Telegram’s chat and message identifiers. For basic groups without usable links, assignment details show the source label, message number and original announcement.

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
| `server/app.py`, `server/auth.py` | FastAPI routes, group-scoped dashboard, sessions and Telegram OIDC |
| `server/bot.py` | Private Telegram commands, personal deadline lookup and webhook replies |
| `server/ingest.py` | Shared parser, delivery deduplication, review and publication |
| `server/migrations/` | Ordered, transactional PostgreSQL schema migrations |
| `server/seed.py`, `fixtures/` | Week-relative demo data and local Bot API updates |
| `server/admin.py` | Operator provisioning and webhook registration |
| `tests/` | API/database integration and React interaction tests |

Roboto is served locally, including its Cyrillic subset. Its license is in `frontend/public/fonts/LICENSE`.
