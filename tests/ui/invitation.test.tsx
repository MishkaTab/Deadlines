import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import Invitation from '../../frontend/src/Invitation';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('shows the cohort before requesting Telegram login and handles a revoked invitation', async () => {
  const expired = 'Ссылка отозвана. Попросите у администратора новую ссылку.';
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ group_name: 'ИВТ-2-26' }))
    .mockResolvedValueOnce(Response.json({ detail: expired }, { status: 410 }));
  vi.stubGlobal('fetch', fetcher);
  render(<Invitation token="sample-token" />);
  await screen.findByText('ИВТ-2-26');
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: 'Вступить через Telegram' }));
  expect((await screen.findByRole('alert')).textContent).toBe(expired);
  expect(screen.queryByRole('button')).toBeNull();
  expect(
    fetcher.mock.calls.map(([url, init]) => [url, init.method, JSON.parse(init.body)]),
  ).toEqual([
    ['/api/invites/preview', 'POST', { token: 'sample-token' }],
    ['/api/invites/start', 'POST', { token: 'sample-token' }],
  ]);
});

it('explains an expired callback and offers a return to the dashboard', async () => {
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  render(<Invitation token="" />);
  expect((await screen.findByRole('alert')).textContent).toContain('новую ссылку');
  expect(screen.getByRole('link', { name: 'В кабинет' }).getAttribute('href')).toBe('/');
  expect(fetcher).not.toHaveBeenCalled();
});
