import { useEffect, useState } from 'react';
import { Icon } from './components';
import { api, ApiError, errorText } from './model';

export default function Invitation({ token }: { token: string }) {
  const [group, setGroup] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    if (!token) {
      setError('Приглашение недействительно. Попросите у администратора новую ссылку.');
      return;
    }
    api<{ group_name: string }>('/invites/preview', 'POST', { token })
      .then((r) => {
        if (active) setGroup(r.group_name);
      })
      .catch((e) => {
        if (active) setError(errorText(e));
      });
    return () => {
      active = false;
    };
  }, [token]);

  async function join() {
    setBusy(true);
    setError('');
    try {
      const r = await api<{ url: string }>('/invites/start', 'POST', { token });
      window.location.assign(r.url);
    } catch (e) {
      if (e instanceof ApiError && e.status === 410) setGroup('');
      setError(errorText(e));
      setBusy(false);
    }
  }
  return (
    <main className="welcome">
      <div className="welcome-card panel">
        <div className="brand">
          <Icon name="bookmark" size={30} />
          deadlines
        </div>
        <h1>Приглашение в группу</h1>
        {group ? (
          <p>
            Войдите через Telegram, чтобы вступить в группу <strong>{group}</strong> и увидеть её
            задания.
          </p>
        ) : (
          !error && <p role="status">Проверяем приглашение…</p>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {group && (
          <button className="primary" onClick={() => void join()} disabled={busy}>
            {busy ? 'Переходим в Telegram…' : 'Вступить через Telegram'}
          </button>
        )}
        <a className="quiet" href="/">
          В кабинет
        </a>
      </div>
    </main>
  );
}
