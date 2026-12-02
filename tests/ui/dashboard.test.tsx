import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, within } from '@testing-library/react';
import App from '../../frontend/src/App';
import {
  dayInZone,
  monday,
  pluralTasks,
  section,
  type Dashboard,
  type Task,
} from '../../frontend/src/model';

const instant = '2026-11-29T17:00:00Z';
const assignment = (
  id: number,
  title: string,
  due: string,
  time: string | null,
  done = false,
): Task => ({
  id,
  title,
  subject_id: (id % 2) + 1,
  description: 'Подробное описание',
  due_date: due,
  due_time: time,
  cutoff: time
    ? due + 'T' + time + ':00+03:00'
    : new Date(Date.parse(due + 'T00:00:00+03:00') + 86400000).toISOString(),
  completed_at: done ? instant : null,
  changes: [],
  revision: 1,
  source: 'Объявления',
  sent_at: instant,
  original_text: title,
  link: null,
  message_id: id,
});
let data: Dashboard;
let failSave = false;
function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}
beforeEach(() => {
  data = {
    now: instant,
    me: {
      name: 'Анна Лебедева',
      role: 'student',
      group_name: 'ИВТ',
      timezone: 'Europe/Moscow',
      user_id: 2,
    },
    sources: [],
    subjects: [
      { id: 1, name: 'История ИТ', color: 'red' },
      { id: 2, name: 'Математика', color: 'green' },
    ],
    tasks: [
      assignment(1, 'Эссе', '2026-11-23', '17:00'),
      assignment(2, 'Конспект', '2026-11-24', '18:00', true),
      assignment(3, 'Практика', '2026-11-25', '18:00', true),
      assignment(4, 'Семинар', '2026-11-26', null, true),
      assignment(5, 'Курсовая', '2026-11-27', '18:00'),
      assignment(6, 'Реферат', '2026-11-28', null),
      assignment(7, 'Контрольная', '2026-11-29', '23:59'),
      assignment(8, 'Чтение', '2026-11-29', null),
      assignment(9, 'Интегралы', '2026-12-04', '18:00'),
      assignment(10, 'История науки', '2026-12-13', null),
    ],
  };
  failSave = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init: RequestInit) => {
      if (path.endsWith('/config')) return response({ demo: true });
      if (path.endsWith('/dashboard')) return response(data);
      if (path.endsWith('/completion')) {
        if (failSave) return response({ detail: 'Не удалось сохранить отметку.' }, 503);
        const task = data.tasks.find((t) => path.includes('/' + t.id + '/'))!;
        task.completed_at = JSON.parse(init.body as string).done ? instant : null;
        return response({ completed_at: task.completed_at });
      }
      throw new Error('Unexpected request ' + path);
    }),
  );
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
async function start() {
  render(<App />);
  await screen.findByRole('heading', { name: 'Мои дедлайны' });
}
const btn = (name: string) => screen.getByRole('button', { name, exact: true });
const check = (title: string) => screen.getByRole('checkbox', { name: 'Выполнено: ' + title });
describe('student dashboard', () => {
  it('counts visible rows, keeps weekly scope, and combines calendar, subject and search filters', async () => {
    await start();
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('38');
    expect(screen.queryByRole('button', { name: 'Очередь проверки' })).toBeNull();
    fireEvent.change(screen.getByRole('combobox', { name: 'Предмет' }), { target: { value: '2' } });
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'интегралы' } });
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    expect(screen.getByText('Неделя · все предметы')).toBeTruthy();
    expect(screen.getByText('3 из 8 выполнено')).toBeTruthy();
    fireEvent.click(btn('Следующий месяц'));
    fireEvent.click(screen.getByRole('button', { name: /^4 декабря 2026/ }));
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: /^5 декабря 2026/ }));
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    expect(screen.getByText('Нет подходящих заданий')).toBeTruthy();
    fireEvent.click(btn('Сбросить фильтры'));
    expect(screen.getAllByRole('checkbox')).toHaveLength(7);
    expect(
      screen.getAllByRole('heading', { level: 2 }).some((x) => x.textContent === 'Просрочено3'),
    ).toBe(true);
  });
  it('completes, undoes, persists after remount and reopens work', async () => {
    await start();
    fireEvent.click(check('Контрольная'));
    await screen.findByRole('button', { name: 'Отменить' });
    expect(screen.getByRole('progressbar').getAttribute('aria-valuenow')).toBe('50');
    expect(screen.getByRole('heading', { name: 'Чтение' })).toBeTruthy();
    expect(document.querySelector('.countdown')).toBeNull();
    fireEvent.click(btn('Отменить'));
    await waitFor(() => expect(data.tasks[6].completed_at).toBeNull());
    fireEvent.click(check('Эссе'));
    await waitFor(() => expect(data.tasks[0].completed_at).toBeTruthy());
    cleanup();
    await start();
    fireEvent.click(btn('Выполненные'));
    expect(screen.getByText('За последние 7 дней вы закрыли 4 задания')).toBeTruthy();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Вернуть в список: Эссе' }));
    await waitFor(() => expect(data.tasks[0].completed_at).toBeNull());
    fireEvent.click(btn('Мои дедлайны'));
    expect(check('Эссе')).toBeTruthy();
  });
  it('restores the row on save failure and retries', async () => {
    await start();
    failSave = true;
    fireEvent.click(check('Контрольная'));
    await screen.findByText('Не удалось сохранить отметку.');
    expect(check('Контрольная')).toBeTruthy();
    expect(screen.getByText('3 из 8 выполнено')).toBeTruthy();
    failSave = false;
    fireEvent.click(btn('Повторить'));
    await screen.findByRole('button', { name: 'Отменить' });
    expect(screen.getByText('4 из 8 выполнено')).toBeTruthy();
  });
  it('shows date-only details without a clock or countdown', async () => {
    await start();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Чтение' } });
    expect(document.querySelector('.countdown')).toBeNull();
    fireEvent.click(btn('Открыть задание'));
    expect(within(screen.getByRole('dialog')).getByText(/время не указано/)).toBeTruthy();
  });
  it('handles overdue-only, all-complete and empty-week states', async () => {
    data.tasks = [assignment(1, 'Эссе', '2026-11-10', null)];
    await start();
    expect(screen.getByText('Ближайших дедлайнов нет')).toBeTruthy();
    expect(screen.getByText('Нет заданий на неделю')).toBeTruthy();
    fireEvent.click(check('Эссе'));
    await screen.findByText('Все задания выполнены');
  });
});
it('uses Moscow midnight, Monday–Sunday weeks and Russian plural forms', () => {
  const before = Date.parse('2026-11-29T20:59:59Z'),
    after = before + 1000;
  const zone = 'Europe/Moscow',
    t = assignment(8, 'Чтение', '2026-11-29', null);
  expect(section(t, before, dayInZone(before, zone))).toBe(1);
  expect(section(t, after, dayInZone(after, zone))).toBe(0);
  expect(monday(dayInZone(before, zone))).toBe('2026-11-23');
  expect(monday(dayInZone(after, zone))).toBe('2026-11-30');
  expect([1, 3, 5, 11, 21, 24].map(pluralTasks)).toEqual([
    'задание',
    'задания',
    'заданий',
    'заданий',
    'задание',
    'задания',
  ]);
});

it('shows a pending personal chat and lets the subscriber cancel it', async () => {
  data.tasks = [];
  data.subscriptions = [{ chat_id: -247, label: 'Семинар', role: 'pending' }];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, options: RequestInit) => {
      if (path.endsWith('/config')) return response({ demo: false });
      if (path.endsWith('/dashboard')) return response(data);
      if (path.endsWith('/subscriptions/-247') && options.method === 'DELETE') {
        data.subscriptions = [];
        return response({ ok: true });
      }
      throw new Error('Unexpected request ' + path);
    }),
  );
  await start();
  expect(screen.getByRole('link', { name: 'Подключить чат в Telegram' }).getAttribute('href')).toBe(
    '/api/bot/open?action=add',
  );
  fireEvent.click(btn('Задания из Telegram'));
  const modal = within(await screen.findByRole('dialog'));
  expect(modal.getByText('Семинар')).toBeTruthy();
  fireEvent.click(modal.getByRole('button', { name: 'Отменить подключение' }));
  await modal.findByText('Подписка удалена.');
  expect(modal.queryByText('Семинар')).toBeNull();
});

it('opens the personal account after confirming the identity supplied by Telegram', async () => {
  history.replaceState(null, '', '/?from=bot#tgWebAppData=signed-test');
  const calls: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string, init: RequestInit) => {
      calls.push(path);
      if (path.endsWith('/config')) return response({ demo: false });
      if (path.includes('/auth/miniapp')) {
        expect(JSON.parse(init.body as string).init_data).toBe('signed-test');
        return response(path.endsWith('/preview') ? { name: 'Анна Лебедева' } : { ok: true });
      }
      if (path.endsWith('/dashboard')) return response(data);
      throw new Error('Unexpected request ' + path);
    }),
  );
  render(<App />);
  const confirm = await screen.findByRole('button', { name: 'Продолжить как Анна Лебедева' });
  expect(location.hash).toBe('');
  expect(calls).not.toContain('/api/auth/miniapp');
  fireEvent.click(confirm);
  await screen.findByRole('heading', { name: 'Мои дедлайны' });
  expect(calls).toContain('/api/auth/miniapp');
});
