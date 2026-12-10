import { useState, type FormEvent } from 'react';
import { AccessPage, Icon } from './components';
import { api, errorText } from './model';

export default function CodeLogin({ onSignedIn }: { onSignedIn: () => void }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await api('/auth/bot-code', 'POST', { code, embedded: window.self !== window.top });
      onSignedIn();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <AccessPage>
      <h1>Вход по коду из бота</h1>
      <p>
        В личном чате с ботом нажмите «Старт» или отправьте <b>/login</b>.
        Скопируйте код из ответа и введите его здесь в течение 5 минут.
      </p>
      <a className="secondary" href="/api/bot/open?action=login" target="_blank" rel="noopener noreferrer">
        <Icon name="send" size={18} /> Получить код в Telegram
      </a>
      <form className="code-login" onSubmit={(e) => void submit(e)}>
        <label htmlFor="login-code">Код от бота deadlines</label>
        <input
          id="login-code"
          type="text"
          required
          maxLength={64}
          autoComplete="one-time-code"
          autoCapitalize="characters"
          spellCheck={false}
          placeholder="XXXX-XXXX-XXXX"
          value={code}
          onChange={(e) => {
            setCode(e.target.value);
            setError('');
          }}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? 'login-code-error' : undefined}
        />
        {error && (
          <p className="error" id="login-code-error" role="alert">{error}</p>
        )}
        <button className="primary" disabled={busy || !code.trim()}>
          {busy ? 'Проверяем код…' : 'Войти в кабинет'}
        </button>
      </form>
      <a className="quiet" href="/api/auth/telegram">Войти через Telegram без кода</a>
    </AccessPage>
  );
}
