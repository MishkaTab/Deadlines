import { expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Review } from '../../frontend/src/Review';
import type { Dashboard, Draft } from '../../frontend/src/model';

const draft: Draft = {
  id: 1,
  has_existing: false,
  reason: 'Уточните сроки.',
  body: '📚 До понедельника подготовить схему и отчёт',
  label: 'ИВТ · Тема №12',
  thread_id: 12,
  topic_name: null,
  sent_at: '2026-11-29T10:00:00Z',
  link: null,
  message_id: 51,
  fields: [
    {
      subject: 'Программирование',
      title: 'Схема',
      date_is_approximate: true,
      entities: [{ label: 'DATE', text: 'понедельника', start: 5, end: 17 }],
      description: '',
      due_date: '2026-11-30',
      due_time: null,
      target: null,
      revision: null,
    },
  ],
};
const data: Dashboard = {
  subjects: [],
  tasks: [],
  sources: [],
  now: draft.sent_at,
  me: {
    name: 'Алина',
    role: 'reviewer',
    group_name: 'ИВТ',
    timezone: 'Europe/Moscow',
    user_id: 1,
  },
};

it('validates the date on each selected split row and submits the entered local dates together', async () => {
  const posted = vi.fn(),
    finished = vi.fn();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      if (url.endsWith('/publish')) {
        posted(JSON.parse(init.body as string));
        return Response.json({ ok: true });
      }
      return Response.json(posted.mock.calls.length ? [] : [draft]);
    }),
  );
  try {
    render(<Review data={data} onChange={finished} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Добавить задание' }));
    expect(screen.getByRole('heading', { name: 'ИВТ · Тема №12' })).toBeTruthy();
    expect(screen.getByText('понедельника', { selector: 'mark' })).toBeTruthy();
    expect(screen.getByLabelText('Дата сдачи (примерная)')).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Название темы в Telegram/), {
      target: { value: 'Лабораторные' },
    });
    fireEvent.change(screen.getAllByLabelText('Название')[1], { target: { value: 'Отчёт' } });
    fireEvent.change(screen.getAllByLabelText(/Дата сдачи/)[1], {
      target: { value: '31.11.2026' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Опубликовать выбранные' }));
    expect(screen.getByRole('alert').textContent).toMatch(/Задание 2/);
    expect(posted).not.toHaveBeenCalled();
    fireEvent.change(screen.getAllByLabelText(/Дата сдачи/)[0], {
      target: { value: '01.12.2026' },
    });
    fireEvent.change(screen.getAllByLabelText(/Дата сдачи/)[1], {
      target: { value: '04.12.2026' },
    });
    fireEvent.change(screen.getAllByLabelText('Время, если указано')[1], {
      target: { value: '18:15' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Опубликовать выбранные' }));
    await waitFor(() => expect(finished).toHaveBeenCalled());
    expect(posted.mock.calls[0][0].topic_name).toBe('Лабораторные');
    expect(
      posted.mock.calls[0][0].tasks.map((t: { due_date: string; due_time: string | null }) => [
        t.due_date,
        t.due_time,
      ]),
    ).toEqual([
      ['2026-12-01', null],
      ['2026-12-04', '18:15'],
    ]);
  } finally {
    cleanup();
    vi.unstubAllGlobals();
  }
});


it('confirms the displayed queue, supports cancellation, and retries a failed dismissal', async () => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
  const drafts = [draft, { ...draft, id: 2 }];
  const send = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: 'Временная ошибка' }, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ dismissed: 2 }));
  const onChange = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/review/dismiss-all') {
      expect(init.method).toBe('POST');
      expect(JSON.parse(init.body as string)).toEqual({ draft_ids: [1, 2] });
      return send();
    }
    return Response.json(send.mock.calls.length === 2 ? [] : drafts);
  }));
  try {
    render(<Review data={data} onChange={onChange} />);
    const open = await screen.findByRole('button', { name: 'Отклонить все' });
    fireEvent.click(open);
    const dialog = screen.getByRole('dialog', { name: 'Отклонить все объявления?' });
    expect(dialog.textContent).toContain('Объявлений к отклонению: 2');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(send).not.toHaveBeenCalled();
    fireEvent.click(open);
    const confirm = within(screen.getByRole('dialog')).getByRole('button', { name: 'Отклонить все' });
    fireEvent.click(confirm);
    expect((await screen.findByRole('alert')).textContent).toContain('Временная ошибка');
    fireEvent.click(confirm);
    await screen.findByText('Очередь пуста');
    expect(onChange).toHaveBeenCalledWith('Отклонено объявлений: 2.');
    expect((open as HTMLButtonElement).disabled).toBe(true);
  } finally {
    cleanup();
    vi.unstubAllGlobals();
  }
});
