// Lightweight local runner. Containers and connected installations use ordinary PostgreSQL.
import { PGlite } from '@electric-sql/pglite';
import { PGLiteSocketServer } from '@electric-sql/pglite-socket';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { tmpdir } from 'node:os';
import { spawn } from 'node:child_process';
import { once } from 'node:events';

const testing = process.argv[2] === '--test';
const runtime = resolve(process.env.SROKI_RUNTIME || '.runtime');
if (!testing) mkdirSync(runtime, { recursive: true, mode: 0o700 });
const db = await PGlite.create(testing ? 'memory://' : join(runtime, 'db'));
const socketDir = mkdtempSync(join(tmpdir(), 'sroki-'));
const socket = new PGLiteSocketServer({
  db,
  path: join(socketDir, '.s.PGSQL.5432'),
  maxConnections: 32,
});
try {
  await socket.start();
  const port = process.env.PORT || '8017';
  const python = process.env.SROKI_PYTHON || resolve('.venv/bin/python');
  const args = testing
    ? ['-m', 'pytest', '-q', 'tests', ...process.argv.slice(3)]
    : ['-m', 'uvicorn', 'server.app:app', '--host', '127.0.0.1', '--port', port, '--no-access-log'];
  const dsn = 'postgresql:///postgres?user=postgres&host=' + encodeURIComponent(socketDir);
  const child = spawn(python, args, {
    stdio: 'inherit',
    env: { ...process.env, APP_MODE: 'demo', SROKI_EMBEDDED: '1', DATABASE_URL: dsn },
  });
  const stop = () => child.kill('SIGTERM');
  process.once('SIGINT', stop);
  process.once('SIGTERM', stop);
  if (!testing) console.log('Demo: http://127.0.0.1:' + port);
  const [code] = await once(child, 'exit');
  process.exitCode = code ?? 0;
} finally {
  await socket.stop();
  await db.close();
  rmSync(socketDir, { recursive: true, force: true });
}
