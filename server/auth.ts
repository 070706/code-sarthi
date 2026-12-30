import crypto from 'crypto';
import type {NextFunction, Request, Response} from 'express';
import {loadStore, type UserRecord} from './store.ts';

// Signing key comes from env var when configured, else ephemeral in-memory random bytes (never hardcoded)
const JWT_SECRET = process.env.JWT_SECRET?.trim() || crypto.randomBytes(32).toString('hex');
const TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7; // 7 days

export function hashPassword(password: string): string {
  const salt = crypto.randomBytes(16).toString('hex');
  const derived = crypto.scryptSync(password, salt, 64).toString('hex');
  return `${salt}:${derived}`;
}

export function verifyPassword(password: string, storedHash: string): boolean {
  const parts = storedHash.split(':');
  if (parts.length !== 2) return false;
  const [salt, expectedHex] = parts;
  if (!salt || !expectedHex) return false;
  const derived = crypto.scryptSync(password, salt, 64);
  const expected = Buffer.from(expectedHex, 'hex');
  if (derived.length !== expected.length) return false;
  return crypto.timingSafeEqual(derived, expected);
}

function base64UrlEncode(input: Buffer | string): string {
  return Buffer.from(input)
    .toString('base64')
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '');
}

function base64UrlDecode(input: string): string {
  const pad = input.length % 4 === 0 ? '' : '='.repeat(4 - (input.length % 4));
  const b64 = input.replace(/-/g, '+').replace(/_/g, '/') + pad;
  return Buffer.from(b64, 'base64').toString('utf-8');
}

export function signJwt(payload: {sub: string; email: string}): string {
  const now = Math.floor(Date.now() / 1000);
  const header = base64UrlEncode(JSON.stringify({alg: 'HS256', typ: 'JWT'}));
  const body = base64UrlEncode(
    JSON.stringify({
      sub: payload.sub,
      email: payload.email,
      iat: now,
      exp: now + TOKEN_TTL_SECONDS,
    })
  );
  const signingInput = `${header}.${body}`;
  const sig = crypto.createHmac('sha256', JWT_SECRET).update(signingInput).digest();
  return `${signingInput}.${base64UrlEncode(sig)}`;
}

export function verifyJwt(token: string): {sub: string; email: string; exp: number} | null {
  const segments = token.split('.');
  if (segments.length !== 3) return null;
  const [header, body, sigB64] = segments;
  if (!header || !body || !sigB64) return null;

  const signingInput = `${header}.${body}`;
  const expectedSig = base64UrlEncode(crypto.createHmac('sha256', JWT_SECRET).update(signingInput).digest());
  const a = Buffer.from(sigB64);
  const b = Buffer.from(expectedSig);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;

  try {
    const claims = JSON.parse(base64UrlDecode(body)) as {sub: string; email: string; exp: number};
    if (!claims.sub || !claims.exp || claims.exp < Math.floor(Date.now() / 1000)) {
      return null;
    }
    return claims;
  } catch {
    return null;
  }
}

export function sanitizeUser(user: UserRecord) {
  return {
    id: user.id,
    email: user.email,
    fullName: user.fullName,
    role: user.role,
    githubUsername: user.githubUsername,
    githubConnected: user.githubConnected,
    createdAt: user.createdAt,
  };
}

export interface AuthedRequest extends Request {
  user?: UserRecord;
}

export function requireAuth(req: AuthedRequest, res: Response, next: NextFunction): void {
  const header = req.headers.authorization || '';
  if (!header.startsWith('Bearer ')) {
    res.status(401).json({error: 'Authentication required.'});
    return;
  }
  const token = header.slice(7).trim();
  const claims = verifyJwt(token);
  if (!claims) {
    res.status(401).json({error: 'Session expired or invalid token.'});
    return;
  }
  const store = loadStore();
  const user = store.users.find((u) => u.id === claims.sub);
  if (!user) {
    res.status(401).json({error: 'User account not found.'});
    return;
  }
  req.user = user;
  next();
}
