export interface Subject {
  id: number;
  name: string;
  color: string;
}
export interface Change {
  old_date: string;
  old_time: string | null;
  new_date: string;
  new_time: string | null;
  changed_at: string;
  source: string;
  link: string | null;
}
export interface Task {
  source_id?: number;
  timezone?: string;
  id: number;
  subject_id: number;
  title: string;
  description: string;
  due_date: string;
  due_time: string | null;
  cutoff: string;
  completed_at: string | null;
  source: string;
  sent_at: string;
  original_text: string;
  message_id: number;
  link: string | null;
  revision: number;
  changes: Change[];
}
export interface Dashboard {
  tasks: Task[];
  subjects: Subject[];
  subscriptions?: { chat_id: number; label: string; role: string }[];
  sources: {
    chat_id?: number;
    can_review?: boolean;
    id: number;
    label: string;
    enabled: boolean;
    last_seen: string | null;
  }[];
  me: {
    name: string;
    role: string;
    group_name: string;
    timezone: string;
    user_id: number;
  };
  now: string;
}
export interface Fields {
  date_is_approximate?: boolean;
  confidence?: number;
  entities?: { label: string; text: string; start: number; end: number }[];
  subject: string;
  title: string;
  description: string;
  due_date: string;
  due_time: string | null;
  new_task?: boolean;
  target: number | null;
  revision: number | null;
}
export interface Draft {
  source_id?: number;
  id: number;
  has_existing: boolean;
  thread_id: number | null;
  topic_name: string | null;
  fields: Fields[];
  reason: string;
  body: string;
  sent_at: string;
  label: string;
  link: string | null;
  message_id: number;
}
export type View = 'open' | 'done' | 'review';
export const names = {
  open: 'Мои дедлайны',
  done: 'Выполненные',
  review: 'Очередь проверки',
};
export const sections = ['Просрочено', 'Сегодня', 'Ближайшие 7 дней', 'Позже'];

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}
export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await fetch('/api' + path, {
    method,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-Sroki-Request': '1' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const result = await res.json().catch(() => ({}));
    throw new ApiError(
      typeof result.detail === 'string'
        ? result.detail
        : 'Не удалось сохранить изменения. Попробуйте ещё раз.',
      res.status,
    );
  }
  return res.json();
}
export function errorText(err: unknown) {
  return err instanceof ApiError ? err.message : 'Нет связи с сервером. Попробуйте ещё раз.';
}
export function dayInZone(instant: number | string, zone: string) {
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone: zone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(instant));
}
export function shiftDay(day: string, delta: number) {
  const d = new Date(day + 'T12:00:00Z');
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}
export function monday(day: string) {
  return shiftDay(day, -((new Date(day + 'T12:00:00Z').getUTCDay() + 6) % 7));
}
export function dateLabel(day: string, long = false) {
  return new Date(day + 'T12:00:00Z')
    .toLocaleDateString('ru-RU', {
      day: 'numeric',
      month: long ? 'long' : 'short',
      ...(long ? ({ year: 'numeric' } as const) : {}),
      timeZone: 'UTC',
    })
    .replace(/\.$/, '');
}
export function dueLabel(task: Task, today: string) {
  const day = task.due_date;
  const label =
    day === today
      ? 'Сегодня'
      : day === shiftDay(today, -1)
        ? 'Вчера'
        : day === shiftDay(today, 1)
          ? 'Завтра'
          : dateLabel(day);
  return label + (task.due_time ? ', ' + task.due_time.slice(0, 5) : '');
}
export function section(task: Task, now: number, today: string) {
  if (Date.parse(task.cutoff) <= now) return 0;
  if (task.due_date === today) return 1;
  return task.due_date <= shiftDay(today, 7) ? 2 : 3;
}
export function countdown(cutoff: string, now: number) {
  const mins = Math.max(0, Math.ceil((Date.parse(cutoff) - now) / 60000));
  if (mins >= 1440)
    return Math.floor(mins / 1440) + ' дн. ' + Math.floor((mins % 1440) / 60) + ' ч';
  return (
    Math.floor(mins / 60)
      .toString()
      .padStart(2, '0') +
    ' ч ' +
    (mins % 60).toString().padStart(2, '0') +
    ' мин'
  );
}
export function pluralTasks(n: number) {
  if (n % 100 >= 11 && n % 100 <= 14) return 'заданий';
  return n % 10 === 1 ? 'задание' : n % 10 >= 2 && n % 10 <= 4 ? 'задания' : 'заданий';
}
export function stamp(value: string, zone: string) {
  return new Date(value).toLocaleString('ru-RU', {
    timeZone: zone,
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}
