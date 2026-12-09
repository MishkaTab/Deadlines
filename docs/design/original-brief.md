Build a complete, runnable web application called “сроки” for a Russian-speaking university study group. Students use it to see upcoming assignments, mark work as complete, and understand their progress. The backend collects assignments from Telegram. The attached image is the primary visual reference for the desktop dashboard.

Work directly in the repository. Inspect the existing project, preserve useful conventions, implement the application, run it, and verify the main user journeys. The deliverable is working software, including the frontend, backend, database migrations, Telegram integration, demo data, automated checks, and setup instructions. Use English for code and technical documentation. Use natural Russian for all user-facing text, including validation errors, empty states, and notifications.

## 1. Reproduce the attached design

Use the screenshot as the design target. At its approximate 1280 × 910 desktop viewport, match the layout, proportions, spacing, typography hierarchy, colors, borders, and information density.

- Left sidebar, approximately 230 px wide: bookmark logo and lowercase wordmark “сроки”, navigation for “Мои дедлайны”, “Выполненные”, and “Очередь проверки”, plus the signed-in user's name, group, avatar, and sign-out action at the bottom. Use the blue active navigation treatment from the reference. Show the review entry only to authorized reviewers.
- Main header: “Мои дедлайны”, subtitle “Все учебные задачи в одном месте”, subject dropdown “Все предметы”, and search field “Поиск…”.
- Main column: a compact featured card with a red left accent, “Ближайший дедлайн”, assignment title, subject, due date, countdown when applicable, and blue “Открыть задание” button. Follow it with the slim weekly progress bar and grouped task list.
- Task list: use the headings “Просрочено”, “Сегодня”, “Ближайшие 7 дней”, and “Позже”. Match the colored dots, count badges, compact rows, square checkboxes, two-line title and subject, and right-aligned due labels. The checkbox changes completion. Clicking the title opens the details.
- Right column, approximately 215 px wide: navigable month calendar with deadline dots, subject breakdown with colored markers and counts, and the “Задания из Telegram” entry. Make that entry open a panel showing the group’s configured sources and their connection status.
- Use near-black navy backgrounds, slightly lighter panels, thin cool-gray borders, white primary text, muted secondary text, saturated blue controls, and green progress. Choose a clean sans-serif font with good Cyrillic support. Render the interface as real components and text. Use simple vector icons.
- Keep the dashboard as compact as the reference. Place secondary information inside details or other views. On mobile, use compact navigation, stack the header controls, and put the calendar and subject breakdown behind an accessible disclosure. The task list must remain usable without horizontal scrolling.

Treat the screenshot’s names, numbers, dates, and percentages as illustrative. Derive them from application data. Use a real calendar with correct weekday alignment.

## 2. Implement the student experience

Assignments belong to a study group. Completion belongs to an individual student. Two students in the same group must see the same published deadlines and independent completion states.

- Show open assignments in chronological order within each section. Use the group’s configured timezone, defaulting to Europe/Moscow. An assignment with an explicit time becomes overdue when that time passes. A date-only assignment stays due through its local calendar day. Display “время не указано” in its details and omit the countdown.
- The featured card shows the earliest open assignment that is still due today or in the future. Overdue work remains visible in its own section. Handle the cases where only overdue work remains or all work is complete.
- Make subject filtering, text search, calendar navigation, date selection, and clearing filters work. Section counts must match visible rows. Keep the weekly progress metric group-wide for the signed-in student and label its scope clearly when filters are active.
- Assignment details show the full description, subject, absolute due date, time if known, source link when available, and any published deadline change. Include completion and reopen actions.
- Marking an assignment complete updates the list, featured card, progress, and completed view immediately. Offer “Отменить”. If saving fails, restore the previous state and show a clear retry message. Persist the result across reloads.
- The “Выполненные” view shows completed assignments, completion dates, and a reopen action. Include a small summary such as “За последние 7 дней вы закрыли 4 задания”, using correct Russian plural forms.
- Weekly progress means completed assignments due this Monday–Sunday divided by all published assignments due in that period. Three out of eight displays as 38%. The seven-day completion summary uses the student's actual completion timestamps, so finishing overdue work still receives credit. Handle an empty week explicitly. Keep feedback brief and encouraging.

## 3. Implement Telegram ingestion and review

Use a real server-side Telegram Bot API integration. Support new messages, channel posts, and edits from configured group sources. Keep the bot token on the server. Validate the webhook secret and source chat ID before processing an update. Document which updates the bot can receive and the setup needed for groups and channels.

Build one ingestion pipeline that can also accept local Telegram update fixtures for development and tests. A student marking work complete must never modify a Telegram message.

- Store source chat ID, message ID, update ID, original text or caption, message timestamp, and an available source link. Preserve enough provenance for a reviewer to trace each assignment back to its announcement. Show a readable source label when Telegram provides no usable link.
- Automatically publish valid structured announcements. Document the supported format and include a copyable example such as “Математический анализ | Задачи 5.1–5.8 | 04.12.2026 23:59”. Support a date without a time.
- For free-form announcements, prefill a review draft with the information that can be extracted reliably. Support multiple assignments from one message. A reviewer must be able to split a message, correct fields, publish selected tasks, or dismiss the draft.
- Resolve relative dates such as “завтра” from the original message timestamp in the group timezone. Route ambiguous dates, uncertain matches, and unclear rescheduling messages to review. Never invent a submission time.
- Handle Telegram retries idempotently, including concurrent delivery. An edit to a source message must update or propose changes to its existing assignments without creating duplicates. Preserve assignments’ identities and personal completion records when a deadline moves. If an edit changes the number or order of tasks and matching is uncertain, send it to review.
- In “Очередь проверки”, show the source text next to editable fields. Allow reviewers to approve, split, dismiss, or link a rescheduling notice to an existing assignment. Publishing a change must update the student dashboard and record the previous due date.
- Provide server-side authorization for every review action. Enforce group membership for every read and write. Keep unapproved drafts out of student views.

## 4. Make it runnable

Respect an existing suitable stack. For an empty repository, use React and TypeScript for the frontend, FastAPI for the backend, and PostgreSQL with versioned migrations. Use a simple deployment structure. Provide a reproducible local startup command, an environment example without secrets, and a README.

Provide two working modes:

1. Local demo mode starts without Telegram credentials. Seed a reviewer and two students in one group, realistic Russian assignments spanning all four dashboard sections, completed work, and a pending review item. Anchor demo dates to the current local week at seed time. Make it easy to switch demo identities and replay a sample Telegram update through the real ingestion pipeline.
2. Connected mode uses verified Telegram sign-in, server-managed sessions, explicit group membership, and the configured bot webhook. Document bot setup, authentication configuration, webhook registration, and how to authorize the first reviewer. Disable demo identity switching and fixture ingestion in production.

Model groups, memberships and roles, subjects, Telegram sources and messages, assignments, review drafts, deadline changes, and per-user completions. Enforce uniqueness and consistency in the database. Keep credentials out of client bundles, logs, fixtures, and version control.

## 5. Verify the result before finishing

Run the available build, migrations, linting, and relevant tests. Start the app and exercise its normal UI. Check the desktop dashboard against the attachment at approximately 1280 × 910 and inspect a mobile viewport around 390 px wide. Fix clipping, overlapping controls, unreadable text, and broken interactions.

Verify these acceptance scenarios:

1. Replay a structured Telegram announcement twice. Exactly one published assignment appears. Replay an edit changing the due date. The same assignment moves to the correct section.
2. Replay an ambiguous announcement containing two tasks. A reviewer splits and publishes it. Students see both assignments after approval.
3. Student A completes an assignment. It moves to “Выполненные” and updates A’s progress. Student B still sees it as open. Undo and reopen work after persistence.
4. A date-only assignment has no fabricated time or countdown. Relative dates, midnight, and Monday week boundaries behave correctly in the group timezone.
5. Search, subject filters, calendar selection, counts, and empty states agree with the underlying data.
6. A student cannot access review operations by calling the API directly. A member of another group cannot read or modify this group’s records.
7. A fresh checkout can launch the demo by following the README. Clearly distinguish fixture-based verification from checks performed against a live Telegram bot.

At the end, give a concise handoff with the exact startup command, how to open the demo, how to try the Telegram-to-dashboard workflow, which checks passed, and which live integration steps still require the owner's credentials.