import { useCallback, useEffect, useRef, useState } from 'react';
import { api, errorText, stamp, type Dashboard, type Draft, type Fields } from './model';
import { Icon, Modal } from './components';

const blank: Fields = {
  subject: '',
  title: '',
  description: '',
  due_date: '',
  due_time: null,
  target: null,
  revision: null,
};

function isoDate(value: string) {
  const parts = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(value.trim());
  if (!parts) return null;
  const iso = [parts[3], parts[2], parts[1]].join('-');
  const parsed = new Date(iso + 'T12:00:00Z');
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === iso
    ? iso
    : null;
}

function SourceText({ draft }: { draft: Draft }) {
  // Python offsets count Unicode code points, including a single position for an emoji.
  const chars = Array.from(draft.body);
  const spans = draft.fields
    .flatMap((f) => f.entities ?? [])
    .filter((e) => e.label === 'DATE' || e.label === 'TIME')
    .sort((a, b) => a.start - b.start);
  const chunks = [];
  let cursor = 0;
  for (const { start, end, text } of spans) {
    if (
      start < cursor ||
      end <= start ||
      end > chars.length ||
      chars.slice(start, end).join('') !== text
    )
      continue;
    chunks.push(chars.slice(cursor, start).join(''), <mark key={start}>{text}</mark>);
    cursor = end;
  }
  return (
    <blockquote>
      {draft.body ? [...chunks, chars.slice(cursor).join('')] : 'Текст объявления удалён.'}
    </blockquote>
  );
}

function Editor({
  draft,
  data,
  finished,
}: {
  draft: Draft;
  data: Dashboard;
  finished: (message: string) => void;
}) {
  const [rows, setRows] = useState(() =>
    (draft.fields.length ? draft.fields : [blank]).map((f) => ({
      ...f,
      due_date: f.due_date.split('-').reverse().join('.'),
      selected: true,
    })),
  );
  const [topicName, setTopicName] = useState('');
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  function edit(i: number, patch: Partial<Fields & { selected: boolean }>) {
    setRows((prev) => prev.map((v, j) => (i === j ? { ...v, ...patch } : v)));
  }
  function link(i: number, choice: string) {
    const id = Number(choice);
    const task = data.tasks.find((t) => t.id === id);
    edit(
      i,
      task
        ? {
            target: id,
            revision: task.revision,
            subject: data.subjects.find((s) => s.id === task.subject_id)!.name,
            title: draft.has_existing ? rows[i].title : task.title,
            description: draft.has_existing ? rows[i].description : task.description,
          }
        : { target: null, revision: null, new_task: choice === 'new' },
    );
  }
  async function save(dismiss = false) {
    if (!dismiss) {
      for (const [i, row] of rows.entries()) {
        if (!row.selected) continue;
        const fieldError =
          !row.title.trim() || !row.subject.trim()
            ? 'заполните название и предмет.'
            : !isoDate(row.due_date)
              ? 'введите дату в формате ДД.ММ.ГГГГ.'
              : row.due_time && !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(row.due_time)
                ? 'укажите время в формате ЧЧ:ММ.'
                : '';
        if (fieldError) {
          setError('Задание ' + (i + 1) + ': ' + fieldError);
          return;
        }
      }
    }
    setBusy(true);
    setError('');
    try {
      const tasks = rows
        .filter((r) => r.selected)
        .map((r) => ({
          title: r.title,
          subject: r.subject,
          description: r.description,
          due_date: isoDate(r.due_date),
          due_time: r.due_time || null,
          new_task: Boolean(r.new_task),
          target: r.target,
          revision: r.revision,
        }));
      await api(
        '/review/' + draft.id + (dismiss ? '/dismiss' : '/publish'),
        'POST',
        dismiss
          ? undefined
          : {
              tasks,
              topic_name: draft.topic_name ? undefined : topicName.trim() || undefined,
            },
      );
      finished(dismiss ? 'Объявление отклонено.' : 'Задания опубликованы.');
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <article className="review-card panel">
      <div className="original paper">
        <div className="kicker">
          <Icon name="send" size={16} />
          Источник в Telegram
        </div>
        <h3>{draft.label}</h3>
        <p className="muted small">
          Сообщение № {draft.message_id} · {stamp(draft.sent_at, data.me.timezone)}
        </p>
        <SourceText draft={draft} />
        {draft.link && (
          <a href={draft.link} target="_blank" rel="noreferrer">
            Открыть в Telegram
          </a>
        )}
        <p className="muted">{draft.reason}</p>
      </div>
      <form
        lang="ru"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <datalist id={'subjects-' + draft.id}>
          {data.subjects.map((s) => (
            <option key={s.id}>{s.name}</option>
          ))}
        </datalist>
        {draft.thread_id && !draft.topic_name && (
          <div className="fields">
            <label>
              Название темы в Telegram (если известно)
              <input
                maxLength={128}
                value={topicName}
                disabled={busy}
                onChange={(e) => setTopicName(e.target.value)}
              />
            </label>
          </div>
        )}
        {rows.map((row, i) => (
          <fieldset key={i} disabled={busy}>
            <legend>
              <label>
                <input
                  type="checkbox"
                  checked={row.selected}
                  onChange={(e) => edit(i, { selected: e.target.checked })}
                />
                Задание {i + 1}
              </label>
            </legend>
            <div className="fields" inert={!row.selected}>
              <label>
                Связать с заданием
                <select
                  value={row.target ?? (row.new_task || !draft.has_existing ? 'new' : '')}
                  onChange={(e) => link(i, e.target.value)}
                >
                  {draft.has_existing && (
                    <option value="" disabled>
                      Выберите задание или действие
                    </option>
                  )}
                  <option value="new">Новое задание</option>
                  {data.tasks
                    .filter((t) => t.source_id === draft.source_id)
                    .map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.title}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Предмет
                <input
                  list={'subjects-' + draft.id}
                  maxLength={200}
                  value={row.subject}
                  onChange={(e) => edit(i, { subject: e.target.value })}
                />
              </label>
              <label>
                Название
                <input
                  maxLength={500}
                  value={row.title}
                  onChange={(e) => edit(i, { title: e.target.value })}
                />
              </label>
              <label>
                Описание
                <textarea
                  rows={2}
                  value={row.description}
                  onChange={(e) => edit(i, { description: e.target.value })}
                />
              </label>
              <div className="two">
                <label>
                  {row.date_is_approximate ? 'Дата сдачи (примерная)' : 'Дата сдачи'}
                  <input
                    type="text"
                    placeholder="ДД.ММ.ГГГГ"
                    maxLength={10}
                    value={row.due_date}
                    onChange={(e) => edit(i, { due_date: e.target.value })}
                  />
                </label>
                <label>
                  Время, если указано
                  <input
                    type="text"
                    placeholder="ЧЧ:ММ"
                    maxLength={5}
                    value={row.due_time || ''}
                    onChange={(e) => edit(i, { due_time: e.target.value || null })}
                  />
                </label>
              </div>
            </div>
          </fieldset>
        ))}
        <button
          type="button"
          className="secondary"
          onClick={() =>
            setRows([...rows, { ...blank, subject: rows.at(-1)?.subject || '', selected: true }])
          }
        >
          <Icon name="plus" size={16} />
          Добавить задание
        </button>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <div className="actions">
          <button className="primary" disabled={busy || !rows.some((r) => r.selected)}>
            Опубликовать выбранные
          </button>
          <button type="button" className="quiet" disabled={busy} onClick={() => void save(true)}>
            Отклонить
          </button>
        </div>
      </form>
    </article>
  );
}
export function Review({ data, onChange }: { data: Dashboard; onChange: (s: string) => void }) {
  const [drafts, setDrafts] = useState<Draft[] | null>(null),
    [error, setError] = useState('');
  const [selection, setSelection] = useState<number[] | null>(null),
    [dismissing, setDismissing] = useState(false),
    [dismissError, setDismissError] = useState('');
  const loadVersion = useRef(0);
  const load = useCallback(async () => {
    const version = ++loadVersion.current;
    try {
      const current = await api<Draft[]>('/review');
      if (version !== loadVersion.current) return;
      setDrafts(current);
      setError('');
    } catch (e) {
      if (version === loadVersion.current) setError(errorText(e));
    }
  }, []);
  useEffect(() => {
    void load();
    const id = setInterval(() => void load(), 30000);
    return () => clearInterval(id);
  }, [load]);

  async function dismissAll() {
    if (!selection || dismissing) return;
    setDismissing(true);
    setDismissError('');
    try {
      const { dismissed } = await api<{ dismissed: number }>('/review/dismiss-all', 'POST', {
        draft_ids: selection,
      });
      const processed = new Set(selection);
      setDrafts((previous) => previous?.filter((draft) => !processed.has(draft.id)) ?? null);
      setSelection(null);
      onChange(`Отклонено объявлений: ${dismissed}.`);
      void load();
    } catch (e) {
      setDismissError(errorText(e));
    } finally {
      setDismissing(false);
    }
  }
  return (
    <section className="review-list">
      {drafts && (
        <div className="review-toolbar">
          <span>
            Объявлений на проверке: <b>{drafts.length}</b>
          </span>
          <button
            className="secondary dismiss-all"
            disabled={drafts.length === 0 || dismissing}
            onClick={() => {
              setSelection(drafts.map((draft) => draft.id));
              setDismissError('');
            }}
          >
            Отклонить все
          </button>
        </div>
      )}
      {selection && (
        <Modal
          title="Отклонить все объявления?"
          close={() => {
            if (!dismissing) setSelection(null);
          }}
        >
          <p>
            Объявлений к отклонению: <b>{selection.length}</b>. Они будут убраны из очереди проверки.
          </p>
          {dismissError && (
            <p role="alert" className="error">
              {dismissError}
            </p>
          )}
          <div className="actions">
            <button className="secondary" disabled={dismissing} onClick={() => setSelection(null)}>
              Отмена
            </button>
            <button
              className="primary confirm-dismiss"
              disabled={dismissing}
              onClick={() => void dismissAll()}
            >
              {dismissing ? 'Отклоняем…' : 'Отклонить все'}
            </button>
          </div>
        </Modal>
      )}
      {error && (
        <p className="error" role="alert">
          {error} <button onClick={() => void load()}>Повторить</button>
        </p>
      )}
      {drafts === null ? (
        <p className="muted">Загрузка объявлений…</p>
      ) : drafts.length === 0 ? (
        <div className="empty panel">
          <Icon name="shield" size={30} />
          <h3>Очередь пуста</h3>
          <p>Все объявления проверены.</p>
        </div>
      ) : (
        drafts.map((d) => (
          <Editor
            key={d.id}
            draft={d}
            data={data}
            finished={(msg) => {
              onChange(msg);
              void load();
            }}
          />
        ))
      )}
    </section>
  );
}
