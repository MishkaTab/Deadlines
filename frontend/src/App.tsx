import { useCallback, useEffect, useRef, useState } from 'react';
import { AccessPage, Brand, Calendar, Icon, Modal } from './components';
import { Review } from './Review';
import CodeLogin from './CodeLogin';
import Home, { rememberReview } from './Home';
import {
  api,
  ApiError,
  countdown,
  dateLabel,
  dayInZone,
  dueLabel,
  errorText,
  monday,
  names,
  pluralTasks,
  section,
  sections,
  shiftDay,
  stamp,
  type Dashboard,
  type Task,
  type View,
} from './model';

const people = [
  ['reviewer', 'Алина Морозова', 'Редактор'],
  ['anna', 'Анна Лебедева', 'Студентка'],
  ['ivan', 'Иван Соколов', 'Студент'],
];
type Popup = 'sources' | 'profile' | number | null;
type Notice = { text: string; label?: string; act?: () => void };
const navIcons = { open: 'calendar', done: 'done', review: 'shield' } as const;
const signInErrors: Record<string, string> = {
  browser:
    'Вход начался в другом браузере. Нажмите «Войти через Telegram» здесь или откройте кабинет в личном чате с ботом.',
  restart: 'Запрос на вход истёк или уже использован. Нажмите «Войти через Telegram» ещё раз.',
  cancelled: 'Вход отменён в Telegram.',
  configuration:
    'Telegram отклонил настройки входа для сайта. Вы можете открыть кабинет через бота.',
  provider: 'Telegram не завершил авторизацию. Попробуйте снова или откройте кабинет через бота.',
  network: 'Сайт не дождался ответа Telegram. Попробуйте снова или откройте кабинет через бота.',
  identity:
    'Не удалось подтвердить вход через Telegram. Запросите у бота код для входа.',
};
export default function App() {
  const [data, setData] = useState<Dashboard | null>(null),
    [demo, setDemo] = useState(false),
    [ready, setReady] = useState(false);
  const [view, setView] = useState<View>('open'),
    [pop, setPop] = useState<Popup>(null),
    [notice, setNotice] = useState<Notice | null>(null);
  const [search, setSearch] = useState(''),
    [subject, setSubject] = useState(''),
    [date, setDate] = useState('');
  const [month, setMonth] = useState(''),
    [mobileRail, setMobileRail] = useState(false),
    [now, setNow] = useState(Date.now());
  const [loginError, setLoginError] = useState(''),
    [pending, setPending] = useState(false),
    [reviewKey, setReviewKey] = useState(0);
  const [sourceMsg, setSourceMsg] = useState(''),
    [replaying, setReplaying] = useState(false);
  const [launch, setLaunch] = useState<{ raw: string; name: string } | null>(null);
  const generation = useRef(0),
    busy = useRef(false),
    offset = useRef(0);
  const load = useCallback(async () => {
    const g = ++generation.current;
    const d = await api<Dashboard>('/dashboard');
    if (g !== generation.current || busy.current) return;
    offset.current = Date.parse(d.now) - Date.now();
    setNow(Date.parse(d.now));
    // Treat the same subject from different chats as one dashboard filter.
    const byName = new Map<string, number>();
    const ids = new Map<number, number>();
    for (const subject of d.subjects) {
      const id = byName.get(subject.name) ?? subject.id;
      byName.set(subject.name, id);
      ids.set(subject.id, id);
    }
    setData({
      ...d,
      subjects: d.subjects.filter((s) => ids.get(s.id) === s.id),
      tasks: d.tasks.map((t) => ({
        ...t,
        subject_id: ids.get(t.subject_id) ?? t.subject_id,
      })),
    });
    if (
      d.me.role === 'reviewer' &&
      (location.hash === '#review' || sessionStorage.getItem('open-review'))
    ) {
      sessionStorage.removeItem('open-review');
      history.replaceState(null, '', location.pathname + location.search);
      setView('review');
    } else if (d.me.role !== 'reviewer') {
      sessionStorage.removeItem('open-review');
      setView((v) => (v === 'review' ? 'open' : v));
    }
    setMonth((m) => m || dayInZone(d.now, d.me.timezone));
  }, []);
  async function login(key: string) {
    try {
      await api('/demo/login/' + key, 'POST');
      localStorage.removeItem('sroki-signed-out');
      await load();
      setLoginError('');
      setView('open');
      setPop(null);
      clear();
      setNotice(null);
    } catch (e) {
      setLoginError(errorText(e));
    }
  }
  async function boot() {
    try {
      const cfg = await api<{ demo: boolean }>('/config');
      setDemo(cfg.demo);
      const query = new URLSearchParams(location.search);
      if (!cfg.demo && query.get('login') === 'code') return;
      if (!cfg.demo && query.get('from') === 'bot') {
        const raw = new URLSearchParams(location.hash.slice(1)).get('tgWebAppData');
        if (query.get('view') === 'review') sessionStorage.setItem('open-review', '1');
        history.replaceState(null, '', location.pathname);
        if (raw) {
          const { name } = await api<{ name: string }>('/auth/miniapp/preview', 'POST', {
            init_data: raw,
          });
          setLaunch({ raw, name });
          return;
        }
      }
      try {
        await load();
      } catch (e) {
        if (!(e instanceof ApiError) || e.status !== 401) throw e;
        if (cfg.demo && !localStorage.getItem('sroki-signed-out')) await login('reviewer');
      }
      const result = new URLSearchParams(location.search).get('login');
      if (result)
        setLoginError(
          signInErrors[result] ?? 'Начните новый вход или откройте кабинет через бота.',
        );
    } catch (e) {
      setLoginError(errorText(e));
    } finally {
      setReady(true);
    }
  }
  useEffect(() => {
    void boot();
  }, []); // Bootstrap once; subsequent sign-ins are explicit.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() + offset.current), 5000);
    return () => clearInterval(id);
  }, []);
  const user = data?.me.user_id;
  useEffect(() => {
    if (!user) return;
    async function refresh() {
      if (busy.current || document.hidden) return;
      try {
        await load();
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) {
          setData(null);
          setPop(null);
          setLoginError(e.message);
        }
      }
    }
    const id = setInterval(refresh, 30000);
    window.addEventListener('focus', refresh);
    return () => {
      clearInterval(id);
      window.removeEventListener('focus', refresh);
    };
  }, [user, load]);
  useEffect(() => {
    if (!notice) return;
    const id = setTimeout(() => setNotice(null), 7500);
    return () => clearTimeout(id);
  }, [notice]);
  function clear() {
    setSearch('');
    setSubject('');
    setDate('');
  }
  function navigate(v: View) {
    setView(v);
    clear();
    setPop(null);
    setMobileRail(false);
  }
  async function confirmLaunch() {
    if (!launch || pending) return;
    setPending(true);
    try {
      await api('/auth/miniapp', 'POST', {
        init_data: launch.raw,
        embedded: window.self !== window.top,
      });
      setLaunch(null);
      await load();
      setLoginError('');
    } catch (e) {
      setLoginError(errorText(e));
    } finally {
      setPending(false);
    }
  }
  async function disconnect(chat: number) {
    setPending(true);
    try {
      await api('/subscriptions/' + chat, 'DELETE');
      await load();
      setSourceMsg('Подписка удалена.');
    } catch (e) {
      setSourceMsg(errorText(e));
    } finally {
      setPending(false);
    }
  }
  async function logout() {
    try {
      await api('/logout', 'POST');
      generation.current++;
      localStorage.setItem('sroki-signed-out', '1');
      setData(null);
      setNotice(null);
      setPop(null);
      setLoginError('');
    } catch (e) {
      setNotice({ text: errorText(e) });
    }
  }
  function patch(id: number, completed_at: string | null) {
    setData(
      (d) =>
        d && {
          ...d,
          tasks: d.tasks.map((t) => (t.id === id ? { ...t, completed_at } : t)),
        },
    );
  }
  async function complete(task: Task, done: boolean) {
    if (busy.current) return;
    busy.current = true;
    generation.current++;
    setPending(true);
    setNotice(null);
    patch(task.id, done ? new Date(Date.now() + offset.current).toISOString() : null);
    try {
      const result = await api<{ completed_at: string | null }>(
        '/assignments/' + task.id + '/completion',
        'PUT',
        { done },
      );
      patch(task.id, result.completed_at);
      setNotice({
        text: done ? 'Задание выполнено' : 'Задание снова в списке',
        label: 'Отменить',
        act: () => void complete({ ...task, completed_at: result.completed_at }, !done),
      });
    } catch {
      patch(task.id, task.completed_at);
      setNotice({
        text: 'Не удалось сохранить отметку.',
        label: 'Повторить',
        act: () => void complete(task, done),
      });
    } finally {
      busy.current = false;
      setPending(false);
    }
  }
  async function replay(kind: string) {
    setReplaying(true);
    setSourceMsg('');
    try {
      const r = await api<{ status: string }>('/demo/replay/' + kind, 'POST');
      setSourceMsg(
        (
          {
            review: 'Объявление в очереди проверки.',
            duplicate: 'Это обновление уже обработано.',
            stale: 'Уже получена более новая версия.',
          } as Record<string, string>
        )[r.status] || 'Обновление обработано.',
      );
      await load();
      setReviewKey((v) => v + 1);
    } catch (e) {
      setSourceMsg(errorText(e));
    } finally {
      setReplaying(false);
    }
  }
  if (!data) {
    if (ready && !demo && new URLSearchParams(location.search).get('login') === 'code') {
      return <CodeLogin onSignedIn={() => window.location.replace(location.pathname)} />;
    }
    if (!ready || launch) {
      return (
        <AccessPage>
          {!ready ? (
            <p role="status">Загрузка дедлайнов…</p>
          ) : (
            launch && (
              <>
                <h1>Вход в кабинет</h1>
                <p className="muted">
                  Подтвердите, с каким аккаунтом Telegram открыть ваши задания.
                </p>
                {loginError && (
                  <p role="alert" className="error">
                    {loginError}
                  </p>
                )}
                <button className="primary" onClick={() => void confirmLaunch()} disabled={pending}>
                  Продолжить как {launch.name}
                </button>
                <a href="/?login=code" className="quiet">Войти по коду из бота</a>
              </>
            )
          )}
        </AccessPage>
      );
    }
    return (
      <Home
        error={loginError}
        actions={
          demo ? (
            <details className="home-profiles">
              <summary className="home-primary">
                Выбрать демо-профиль <Icon name="down" size={18} />
              </summary>
              {people.map(([key, name, role]) => (
                <button key={key} className="person-choice" onClick={() => void login(key)}>
                  <b>{name}</b>
                  <span>{role}</span>
                </button>
              ))}
            </details>
          ) : (
            <>
              <a className="home-primary" href="/?login=code" onClick={rememberReview}>
                <Icon name="send" size={19} />
                Войти по коду из бота
              </a>
              <a
                className="home-bot-link"
                href={loginError ? '/api/bot/open?action=start' : '/api/bot/open?action=add'}
              >
                {loginError ? 'Открыть кабинет в боте' : 'Подключить чат в боте'}
                <Icon name="right" size={15} />
              </a>
            </>
          )
        }
      />
    );
  }
  const { me, tasks, subjects } = data,
    today = dayInZone(now, me.timezone),
    week = monday(today);
  const subj = (t: Task) => subjects.find((s) => s.id === t.subject_id)?.name || '';
  const filtered = !!(search.trim() || subject || date);
  const pool = tasks.filter((t) => (view === 'done' ? !!t.completed_at : !t.completed_at));
  const query = search.trim().toLocaleLowerCase('ru');
  const searched = pool.filter((t) =>
    [t.title, subj(t), t.description].join(' ').toLocaleLowerCase('ru').includes(query),
  );
  const calendarTasks = searched.filter((t) => !subject || String(t.subject_id) === subject);
  const matchesDate = (t: Task) => !date || t.due_date === date;
  const visible = calendarTasks.filter(matchesDate);
  const featured = visible.find((t) => section(t, now, today) > 0);
  const weekTasks = tasks.filter((t) => t.due_date >= week && t.due_date <= shiftDay(week, 6));
  const doneCount = weekTasks.filter((t) => t.completed_at).length,
    percent = weekTasks.length ? Math.round((doneCount / weekTasks.length) * 100) : 0;
  const recent = tasks.filter(
    (t) =>
      t.completed_at &&
      Date.parse(t.completed_at) >= now - 7 * 86400000 &&
      Date.parse(t.completed_at) <= now + 1000,
  ).length;
  const detail = tasks.find((t) => t.id === pop);
  function row(t: Task) {
    return (
      <div className={'task-row' + (view === 'done' ? ' completed' : '')} key={t.id}>
        <label className="box">
          <input
            type="checkbox"
            checked={!!t.completed_at}
            disabled={pending}
            aria-label={(t.completed_at ? 'Вернуть в список: ' : 'Выполнено: ') + t.title}
            onChange={() => void complete(t, !t.completed_at)}
          />
          <span>
            <Icon name="check" size={15} />
          </span>
        </label>
        <button className="task-title" onClick={() => setPop(t.id)}>
          <strong>{t.title}</strong>
          <small title={t.source}>
            {subj(t)} · {t.source}
          </small>
        </button>
        <span
          className={
            'task-date' + (!t.completed_at && section(t, now, today) === 0 ? ' overdue' : '')
          }
        >
          {t.completed_at ? 'Закрыто ' + stamp(t.completed_at, me.timezone) : dueLabel(t, today)}
        </span>
      </div>
    );
  }
  return (
    <div className="shell">
      <header className="app-header">
        <Brand />
        <nav aria-label="Разделы">
          {(Object.keys(names) as View[])
            .filter((v) => v !== 'review' || me.role === 'reviewer')
            .map((v) => (
              <button
                key={v}
                className={v === view ? 'active' : ''}
                aria-current={v === view ? 'page' : undefined}
                onClick={() => navigate(v)}
              >
                <Icon name={navIcons[v]} size={18} />
                <span>{names[v]}</span>
              </button>
            ))}
        </nav>
        <div className="account">
          <button
            className="profile"
            disabled={pending}
            onClick={() => setPop('profile')}
            aria-label={'Профиль: ' + me.name}
          >
            <span className="avatar">{me.name[0]}</span>
            <span>
              <b>{me.name}</b>
              <small>{demo ? me.group_name : 'Личный кабинет'}</small>
            </span>
          </button>
          <button
            className="icon"
            disabled={pending}
            aria-label="Выйти"
            onClick={() => void logout()}
          >
            <Icon name="logout" />
          </button>
        </div>
      </header>
      <main className="workspace">
        <header className="top">
          <div>
            <h1>
              {view === 'open' ? (
                <>
                  Мои <em>дедлайны</em>
                </>
              ) : view === 'review' ? (
                <>
                  Очередь <em>проверки</em>
                </>
              ) : (
                names[view]
              )}
            </h1>
            <p>
              {view === 'open'
                ? 'Задания из ваших чатов в порядке сдачи.'
                : view === 'done'
                  ? 'За последние 7 дней вы закрыли ' + recent + ' ' + pluralTasks(recent)
                  : 'Сверьте задания с объявлением и опубликуйте верные сроки.'}
            </p>
          </div>
          {view !== 'review' && (
            <div className="controls">
              <div className="select-wrap">
                <select
                  aria-label="Предмет"
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                >
                  <option value="">Все предметы</option>
                  {subjects.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
                <Icon name="down" size={17} />
              </div>
              <label className="search">
                <Icon name="search" size={23} />
                <input
                  placeholder="Найти задание"
                  aria-label="Поиск"
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </label>
            </div>
          )}
        </header>
        {view === 'review' ? (
          <Review
            key={reviewKey}
            data={data}
            onChange={(s) => {
              setNotice({ text: s });
              void load().catch((e) => setNotice({ text: errorText(e) }));
            }}
          />
        ) : (
          <>
            {filtered && (
              <div className="filter-note">
                <span>
                  {date ? dateLabel(date, true) + ' · ' : ''}Найдено: {visible.length}
                </span>
                <button onClick={clear}>Сбросить фильтры</button>
              </div>
            )}
            <button
              className="rail-toggle secondary"
              aria-expanded={mobileRail}
              aria-controls="calendar-rail"
              onClick={() => setMobileRail(!mobileRail)}
            >
              <Icon name="calendar" />
              Календарь и предметы
              <Icon name="down" size={16} />
            </button>
            <div className="dashboard-grid">
              <div className="main-column">
                {view === 'open' && (
                  <>
                    {featured ? (
                      <section className="featured paper">
                        <div className="feature-copy">
                          <div className="feature-label">
                            <Icon name="clock" size={15} />
                            Ближайший дедлайн
                          </div>
                          <h2>{featured.title}</h2>
                          <small>{subj(featured)}</small>
                        </div>
                        <div className="feature-time">
                          <span>
                            <Icon name="calendar" size={18} />
                            {dueLabel(featured, today)}
                          </span>
                          {featured.due_time && (
                            <span className="countdown">
                              <Icon name="clock" size={18} />
                              {countdown(featured.cutoff, now)}
                            </span>
                          )}
                        </div>
                        <button className="primary" onClick={() => setPop(featured.id)}>
                          Открыть задание <Icon name="right" size={16} />
                        </button>
                      </section>
                    ) : (
                      <div className="panel feature-empty">
                        <Icon name={visible.length ? 'clock' : 'done'} size={24} />
                        <div>
                          <b>
                            {visible.length
                              ? 'Ближайших дедлайнов нет'
                              : filtered
                                ? 'Нет подходящих заданий'
                                : tasks.length
                                  ? 'Все задания выполнены'
                                  : 'Дедлайнов пока нет'}
                          </b>
                          <small>
                            {visible.length
                              ? 'Остались задания с истёкшим сроком.'
                              : filtered
                                ? 'Попробуйте изменить фильтры.'
                                : tasks.length
                                  ? 'Можно немного отдохнуть.'
                                  : 'Здесь появятся проверенные дедлайны из ваших чатов.'}
                          </small>
                          {!demo && !data.sources.length && (
                            <a href="/api/bot/open?action=add">Подключить чат в Telegram</a>
                          )}
                        </div>
                      </div>
                    )}
                    <section className="progress panel" aria-label="Прогресс за неделю">
                      <strong>{filtered ? 'Неделя · все предметы' : 'На этой неделе'}</strong>
                      <span>
                        {weekTasks.length
                          ? doneCount + ' из ' + weekTasks.length + ' выполнено'
                          : 'Нет заданий на неделю'}
                      </span>
                      <div
                        className="track"
                        role="progressbar"
                        aria-label="Выполнено за неделю"
                        aria-valuenow={percent}
                        aria-valuemin={0}
                        aria-valuemax={100}
                      >
                        <i style={{ width: percent + '%' }} />
                      </div>
                      <b>{weekTasks.length ? percent + '%' : '—'}</b>
                    </section>
                    {sections.map((s, i) => {
                      const group = visible.filter((t) => section(t, now, today) === i);
                      return (
                        group.length > 0 && (
                          <section className={'task-group group-' + i} key={s}>
                            <h2>
                              <i />
                              {s}
                              <span>{group.length}</span>
                            </h2>
                            <div className="task-list panel">{group.map(row)}</div>
                          </section>
                        )
                      );
                    })}
                  </>
                )}
                {view === 'done' &&
                  (visible.length ? (
                    <div className="task-list panel">
                      {visible
                        .slice()
                        .sort((a, b) => Date.parse(b.completed_at!) - Date.parse(a.completed_at!))
                        .map(row)}
                    </div>
                  ) : (
                    <div className="empty panel">
                      <Icon name="done" size={30} />
                      <h3>{filtered ? 'Ничего не найдено' : 'Здесь будут выполненные задания'}</h3>
                      <p>
                        {filtered
                          ? 'Измените поиск или сбросьте фильтры.'
                          : 'Отметьте готовую работу в списке дедлайнов.'}
                      </p>
                    </div>
                  ))}
              </div>
              <div id="calendar-rail" className={'rail-wrap' + (mobileRail ? ' expanded' : '')}>
                <Calendar
                  month={month || today}
                  setMonth={setMonth}
                  today={today}
                  date={date}
                  setDate={setDate}
                  tasks={calendarTasks}
                  subjectTasks={searched.filter(matchesDate)}
                  subjects={subjects}
                  subject={subject}
                  chooseSubject={setSubject}
                  openSources={() => {
                    setPop('sources');
                    setSourceMsg('');
                  }}
                />
              </div>
            </div>
          </>
        )}
      </main>
      {detail && (
        <Modal title={detail.title} close={() => setPop(null)}>
          <div className="detail-sub">
            <i
              style={{
                background: subjects.find((s) => s.id === detail.subject_id)?.color,
              }}
            />
            {subj(detail)}
          </div>
          <p className="description">{detail.description}</p>
          <dl>
            <dt>Срок сдачи</dt>
            <dd>
              {dateLabel(detail.due_date, true)} ·{' '}
              {detail.due_time ? detail.due_time.slice(0, 5) : 'время не указано'}
            </dd>
            <dt>Часовой пояс</dt>
            <dd>{detail.timezone ?? me.timezone}</dd>
            <dt>Источник</dt>
            <dd>
              {detail.link ? (
                <a href={detail.link} target="_blank" rel="noreferrer">
                  {detail.source} · № {detail.message_id}
                </a>
              ) : (
                detail.source + ' · № ' + detail.message_id
              )}
            </dd>
            {detail.completed_at && (
              <>
                <dt>Выполнено</dt>
                <dd>{stamp(detail.completed_at, me.timezone)}</dd>
              </>
            )}
          </dl>
          <details className="provenance">
            <summary>Исходное объявление</summary>
            <small>
              {stamp(detail.sent_at, me.timezone)} · № {detail.message_id}
            </small>
            <p>{detail.original_text}</p>
          </details>
          {detail.changes.length > 0 && (
            <section className="history">
              <h3>Изменения срока</h3>
              {detail.changes.map((c, i) => (
                <p key={i}>
                  {dateLabel(c.old_date, true)} {c.old_time?.slice(0, 5)} →{' '}
                  {dateLabel(c.new_date, true)} {c.new_time?.slice(0, 5)}
                  <small>
                    {c.link ? (
                      <a href={c.link} target="_blank" rel="noreferrer">
                        {c.source}
                      </a>
                    ) : (
                      c.source
                    )}
                  </small>
                </p>
              ))}
            </section>
          )}
          <button
            className="primary"
            disabled={pending}
            onClick={() => {
              void complete(detail, !detail.completed_at);
              setPop(null);
            }}
          >
            {detail.completed_at ? 'Вернуть в список' : 'Отметить выполненным'}
          </button>
        </Modal>
      )}
      {pop === 'sources' && (
        <Modal title="Задания из Telegram" close={() => setPop(null)}>
          {!demo && (
            <p>
              <a className="primary" href="/api/bot/open?action=add">
                Подключить чат в Telegram
              </a>
            </p>
          )}
          {!demo && sourceMsg && <p role="status">{sourceMsg}</p>}
          {!data.sources.length && <p>Подключённых чатов пока нет.</p>}
          {data.subscriptions
            ?.filter((s) => s.role === 'pending')
            .map((s) => (
              <div className="source-card" key={s.chat_id}>
                <Icon name="send" />
                <div>
                  <strong>{s.label}</strong>
                  <small>Ожидает прав администратора для бота</small>
                  <button
                    className="quiet"
                    disabled={pending}
                    onClick={() => void disconnect(s.chat_id)}
                  >
                    Отменить подключение
                  </button>
                </div>
              </div>
            ))}
          {data.sources.map((s) => (
            <div className="source-card" key={s.id}>
              <Icon name="send" />
              <div>
                <strong>{s.label}</strong>
                <small>
                  {!s.enabled
                    ? 'Отключён'
                    : demo
                      ? 'Демо-источник'
                      : s.last_seen
                        ? 'Обновления поступают'
                        : 'Ожидаем первое объявление'}
                </small>
                {!demo && s.enabled && (
                  <small>
                    {s.can_review
                      ? 'Можете проверять объявления'
                      : 'Получаете опубликованные дедлайны'}
                  </small>
                )}
                {data.subscriptions?.some(
                  (sub) => sub.chat_id === s.chat_id && sub.role !== 'pending',
                ) && (
                  <button
                    className="quiet"
                    disabled={pending}
                    onClick={() => void disconnect(s.chat_id!)}
                  >
                    Отписаться
                  </button>
                )}
                {s.last_seen && (
                  <small>Последнее обновление · {stamp(s.last_seen, me.timezone)}</small>
                )}
              </div>
            </div>
          ))}
          {demo && me.role === 'reviewer' && (
            <section className="samples">
              <h3>Проверить на примере</h3>
              <p className="muted">Выберите объявление для учебной группы.</p>
              <div className="actions">
                {[
                  ['structured', 'Новое задание'],
                  ['edit', 'Перенос срока'],
                  ['review', 'На проверку'],
                ].map(([k, v]) => (
                  <button
                    disabled={replaying}
                    key={k}
                    className="secondary"
                    onClick={() => void replay(k)}
                  >
                    {v}
                  </button>
                ))}
              </div>
              <p className="feedback" role="status">
                {sourceMsg}
              </p>
              {sourceMsg.includes('очереди') && (
                <button className="quiet" onClick={() => navigate('review')}>
                  Открыть очередь проверки
                </button>
              )}
            </section>
          )}
        </Modal>
      )}
      {pop === 'profile' && (
        <Modal title={me.name} close={() => setPop(null)}>
          <p className="muted">
            {demo ? me.group_name : 'Личный кабинет'} ·{' '}
            {me.role === 'reviewer' ? 'Проверка объявлений' : 'Мои дедлайны'}
          </p>
          {demo && (
            <>
              <h3>Сменить демо-профиль</h3>
              {people.map(([key, name, role]) => (
                <button className="person-choice" key={key} onClick={() => void login(key)}>
                  <b>{name}</b>
                  <span>{name === me.name ? 'Текущий профиль' : role}</span>
                </button>
              ))}
            </>
          )}
          <button className="quiet" onClick={() => void logout()}>
            Выйти из аккаунта
          </button>
        </Modal>
      )}
      {notice && (
        <div className="toast" role="status">
          {notice.text}
          {notice.act && <button onClick={notice.act}>{notice.label}</button>}
          <button className="icon" aria-label="Скрыть уведомление" onClick={() => setNotice(null)}>
            <Icon name="close" size={16} />
          </button>
        </div>
      )}
    </div>
  );
}
