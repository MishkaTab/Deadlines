import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import Invitation from './Invitation';
import './style.css';

function onHashChange(notify: () => void) {
  window.addEventListener('hashchange', notify);
  return () => window.removeEventListener('hashchange', notify);
}

function Root() {
  const hash = useSyncExternalStore(onHashChange, () => window.location.hash);
  const token = new URLSearchParams(hash.slice(1)).get('join');
  return token === null ? <App /> : <Invitation key={token} token={token} />;
}

createRoot(document.getElementById('root')!).render(<Root />);
