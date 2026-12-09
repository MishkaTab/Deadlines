import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { dateLabel, monday, shiftDay, type Subject, type Task } from './model';

const paths = {
  bookmark: <path d="M5 3h14v19l-7-6-7 6z" />,
  calendar: (
    <>
      <rect x="3" y="5" width="18" height="16" rx="3" />
      <path d="M7 2v6m10-6v6M3 10h18" />
    </>
  ),
  done: (
    <>
      <circle cx="12" cy="12" r="9.3" />
      <path d="m7.5 12 3 3 6-6" />
    </>
  ),
  shield: (
    <>
      <path d="m12 2 9 4v6c0 5-5 8.5-9 10-4-1.5-9-5-9-10V6z" />
      <path d="m8.5 11.5 2.5 2.5 4.5-5" />
    </>
  ),
  logout: (
    <>
      <path d="M10 4H5v16h5m-1-8h12m-4-4 4 4-4 4" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 6v6l4 2" />
    </>
  ),
  search: (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="m15 15 6 6" />
    </>
  ),
  down: <path d="m6 9 6 6 6-6" />,
  left: <path d="m15 5-7 7 7 7" />,
  right: <path d="m9 5 7 7-7 7" />,
  send: (
    <path
      fill="currentColor"
      stroke="none"
      d="M21.9 3.1 18.4 21c-.3 1.2-1 .8-1.7.4l-5.3-4-2.6 2.5c-.3.3-.5.5-1 .5l.4-5.4L18 6.2c.4-.4-.1-.6-.6-.3L5.3 13.5.6 12c-1-.3-.9-1 .2-1.4L20.4 3c.9-.4 1.6-.1 1.5.1Z"
    />
  ),
  close: <path d="m6 6 12 12M18 6 6 18" />,
  check: <path d="m4 12 5 5L20 6" />,
  plus: <path d="M12 4v16M4 12h16" />,
  book: (
    <>
      <path d="M3 5q5-2 9 1 4-3 9-1v14q-5-2-9 1-4-3-9-1zM12 6v14" />
    </>
  ),
};
export function Icon({ name, size = 20 }: { name: keyof typeof paths; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths[name]}
    </svg>
  );
}
export function Brand() {
  return (
    <span className="brand">
      <Icon name="bookmark" size={27} />
      deadlines
    </span>
  );
}

export function AccessPage({ children }: { children: ReactNode }) {
  return (
    <main className="access-page">
      <header className="access-header">
        <Brand />
      </header>
      <div className="access-stage">
        <section className="access-sheet paper">{children}</section>
      </div>
    </main>
  );
}

export function Modal({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby="dialog-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div className="modal-inner">
        <header>
          <h2 id="dialog-title">{title}</h2>
          <button className="icon" aria-label="Закрыть" onClick={close}>
            <Icon name="close" />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
export function Calendar({
  month,
  setMonth,
  today,
  date,
  setDate,
  tasks,
  subjectTasks,
  subjects,
  subject,
  chooseSubject,
  openSources,
}: {
  month: string;
  setMonth: (x: string) => void;
  today: string;
  date: string;
  setDate: (x: string) => void;
  tasks: Task[];
  subjectTasks: Task[];
  subjects: Subject[];
  subject: string;
  chooseSubject: (s: string) => void;
  openSources: () => void;
}) {
  const first = month.slice(0, 7) + '-01';
  const start = monday(first);
  const marked = new Map<string, string[]>();
  for (const task of tasks) {
    const colors = marked.get(task.due_date) || [];
    const color = subjects.find((s) => s.id === task.subject_id)?.color || '#1988ff';
    if (!colors.includes(color)) colors.push(color);
    marked.set(task.due_date, colors);
  }
  const changeMonth = (delta: number) => {
    const d = new Date(first + 'T12:00:00Z');
    d.setUTCMonth(d.getUTCMonth() + delta);
    setMonth(d.toISOString().slice(0, 10));
  };
  return (
    <aside className="rail" aria-label="Календарь и предметы">
      <div className="calendar">
        <header>
          <button className="icon" aria-label="Предыдущий месяц" onClick={() => changeMonth(-1)}>
            <Icon name="left" size={17} />
          </button>
          <strong>
            {new Date(first + 'T12:00:00Z').toLocaleDateString('ru-RU', {
              month: 'long',
              timeZone: 'UTC',
            })}{' '}
            {first.slice(0, 4)}
          </strong>
          <button className="icon" aria-label="Следующий месяц" onClick={() => changeMonth(1)}>
            <Icon name="right" size={17} />
          </button>
        </header>
        <div className="weekdays">
          {['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map((w) => (
            <span key={w}>{w}</span>
          ))}
        </div>
        <div className="days">
          {Array.from({ length: 42 }, (_, i) => shiftDay(start, i)).map((day) => (
            <button
              key={day}
              aria-label={dateLabel(day, true)}
              aria-current={day === today ? 'date' : undefined}
              aria-pressed={date === day}
              className={[
                day.slice(0, 7) !== first.slice(0, 7) ? 'adjacent' : '',
                day === today ? 'today' : '',
                day === date ? 'chosen' : '',
              ].join(' ')}
              onClick={() => {
                setDate(day === date ? '' : day);
                setMonth(day);
              }}
            >
              <span>{Number(day.slice(-2))}</span>
              <i>
                {marked
                  .get(day)
                  ?.slice(0, 3)
                  .map((c) => (
                    <b key={c} style={{ background: c }} />
                  ))}
              </i>
            </button>
          ))}
        </div>
      </div>
      <section className="breakdown">
        <h3>По предметам</h3>
        {subjects.map((s) => (
          <button
            key={s.id}
            aria-pressed={subject === String(s.id)}
            onClick={() => chooseSubject(subject === String(s.id) ? '' : String(s.id))}
          >
            <i style={{ background: s.color }} />
            <span>{s.name}</span>
            <small>{subjectTasks.filter((t) => t.subject_id === s.id).length}</small>
          </button>
        ))}
      </section>
      <button className="source-entry" onClick={openSources}>
        <Icon name="send" size={20} />
        Задания из Telegram
      </button>
    </aside>
  );
}
