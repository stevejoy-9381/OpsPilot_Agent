import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Feature 2.3 secret detector patterns (from tools/common/sanitize.py).
 * Scans the built production bundle (dist/assets/*.js) to ensure no secrets
 * or private tokens were leaked into the frontend bundle.
 */
const SECRET_PATTERNS: { name: string; regex: RegExp }[] = [
  {
    name: 'bearer_token',
    regex: /\bBearer\s+[A-Za-z0-9\-._~+/]{12,}=*/i,
  },
  {
    name: 'jwt',
    regex: /\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}\b/,
  },
  {
    name: 'connection_string_credentials',
    regex: /\b[a-zA-Z][a-zA-Z0-9+\-.]*:\/\/[^:\s/@]+:[^@\s/]+@/,
  },
  {
    name: 'prefixed_api_key',
    regex: /\b(?:sk_live_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})\b/,
  },
  {
    name: 'key_value_secret',
    regex: /\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|client[_-]?secret|private[_-]?key|passwd|password)\s*[:=]\s*['"][A-Za-z0-9\-._~+/=]{8,}['"]/i,
  },
];

describe('Built bundle secret scan', () => {
  it('contains no Feature 2.3 secret patterns in dist/assets/*.js', () => {
    const assetsDir = path.resolve(__dirname, '..', 'dist', 'assets');
    expect(fs.existsSync(assetsDir)).toBe(true);

    const jsFiles = fs
      .readdirSync(assetsDir)
      .filter((f) => f.endsWith('.js'));
    expect(jsFiles.length).toBeGreaterThan(0);

    for (const file of jsFiles) {
      const content = fs.readFileSync(path.join(assetsDir, file), 'utf8');
      for (const { name, regex } of SECRET_PATTERNS) {
        const match = regex.exec(content);
        expect(
          match,
          `Secret pattern "${name}" matched in ${file}: ${match?.[0]}`
        ).toBeNull();
      }
    }
  });
});
