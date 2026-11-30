const ORIGIN = 'https://nemt.sentryms.com';
/** Cookie, в которой start-session возвращает токен для заголовка `Basic`. */
const TOKEN_COOKIE = 'Ambulette-Rest-Authorization';

/** Простейшее хранилище cookie между запросами входа. */
class CookieJar {
  private readonly cookies = new Map<string, string>();

  store(res: Response): void {
    for (const line of res.headers.getSetCookie()) {
      const [pair] = line.split(';');
      const eq = pair.indexOf('=');
      if (eq > 0) this.cookies.set(pair.slice(0, eq).trim(), pair.slice(eq + 1).trim());
    }
  }

  get(name: string): string | undefined {
    return this.cookies.get(name);
  }

  header(): string {
    return [...this.cookies].map(([k, v]) => `${k}=${v}`).join('; ');
  }
}

async function call(jar: CookieJar, path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set('Cookie', jar.header());
  headers.set('X-Requested-With', 'XMLHttpRequest');
  const xsrf = jar.get('XSRF-TOKEN');
  if (xsrf) headers.set('X-XSRF-TOKEN', decodeURIComponent(xsrf));
  const res = await fetch(ORIGIN + path, {...init, headers, redirect: 'manual'});
  jar.store(res);
  return res;
}

/**
 * Входит в sentry по логину и паролю так же, как веб-клиент:
 * csrf-token → start-session. Возвращает токен из cookie для заголовка `Basic`.
 */
export async function loginSentry(username: string, password: string): Promise<string> {
  const jar = new CookieJar();
  await call(jar, '/auth/csrf-token');
  const start = await call(jar, '/auth/start-session', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({username, password}),
  });
  if (!start.ok) {
    const text = await start.text();
    throw new Error(`вход в sentry не удался: ${start.status} ${text.slice(0, 200)}`);
  }
  const token = jar.get(TOKEN_COOKIE);
  if (!token) {
    throw new Error(`sentry не выдал cookie ${TOKEN_COOKIE} после входа`);
  }
  return decodeURIComponent(token);
}
