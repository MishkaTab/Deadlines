import { expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import CodeLogin from '../../frontend/src/CodeLogin';

it('opens the private bot and accepts a pasted code after a failed attempt', async () => {
  const signedIn = vi.fn();
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: 'Запросите новый код.' }, { status: 401 }))
    .mockResolvedValueOnce(Response.json({ ok: true }));
  vi.stubGlobal('fetch', fetcher);
  try {
    render(<CodeLogin onSignedIn={signedIn} />);
    expect(screen.getByRole('link', {name: 'Получить код в Telegram'}).getAttribute('href'))
      .toBe('/api/bot/open?action=login');
    const field = screen.getByLabelText('Код от бота deadlines');
    const submit = screen.getByRole('button', {name: 'Войти в кабинет'});
    fireEvent.change(field, {target: {value: 'EXPIRED'}});
    fireEvent.click(submit);
    expect((await screen.findByRole('alert')).textContent).toBe('Запросите новый код.');
    expect(signedIn).not.toHaveBeenCalled();
    fireEvent.change(field, {target: {value: 'AAAA-BBBB-CCCC'}});
    fireEvent.click(submit);
    await waitFor(() => expect(signedIn).toHaveBeenCalledOnce());
    const [url, request] = fetcher.mock.calls[1];
    expect(url).toBe('/api/auth/bot-code');
    expect(request.method).toBe('POST');
    expect(JSON.parse(request.body)).toEqual({code:'AAAA-BBBB-CCCC', embedded:false});
  } finally {
    cleanup();
    vi.unstubAllGlobals();
  }
});
