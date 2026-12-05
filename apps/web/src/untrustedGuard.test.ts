import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { UNTRUSTED_FIELD_NAMES } from './components/untrustedFields';

function collectSourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      out.push(...collectSourceFiles(full));
    } else if (
      (entry.name.endsWith('.ts') || entry.name.endsWith('.tsx')) &&
      !entry.name.endsWith('.test.ts') &&
      !entry.name.endsWith('.test.tsx') &&
      entry.name !== 'schema.d.ts'
    ) {
      out.push(full);
    }
  }
  return out;
}

const FORBIDDEN_SINKS: { name: string; regex: RegExp }[] = [
  { name: 'dangerouslySetInnerHTML', regex: /\bdangerouslySetInnerHTML\b/ },
  { name: 'innerHTML', regex: /\.innerHTML\b/ },
  { name: 'eval', regex: /\beval\s*\(/ },
  { name: 'new Function', regex: /\bnew\s+Function\s*\(/ },
  { name: 'document.write', regex: /\bdocument\.write\s*\(/ },
];

describe('CI Code Scan & Security Gates', () => {
  it('forbids dangerous DOM/eval sinks and raw untrusted field rendering outside UntrustedText.tsx', () => {
    const srcDir = path.resolve(__dirname);
    const files = collectSourceFiles(srcDir);
    const violations: string[] = [];

    for (const file of files) {
      const content = fs.readFileSync(file, 'utf8');
      const rel = path.relative(srcDir, file);
      const lines = content.split(/\r?\n/);

      lines.forEach((line, idx) => {
        for (const sink of FORBIDDEN_SINKS) {
          if (sink.regex.test(line)) {
            violations.push(`${rel}:${idx + 1} contains forbidden sink "${sink.name}"`);
          }
        }

        if (file.endsWith('.tsx') && path.basename(file) !== 'UntrustedText.tsx') {
          for (const field of UNTRUSTED_FIELD_NAMES) {
            const directJsxRe = new RegExp(`\\{[^}]*\\.${field}(?:\\?\\.text|\\b)[^}]*\\}`);
            if (
              directJsxRe.test(line) &&
              !line.includes('text={') &&
              !line.includes('label={') &&
              !line.includes('origin={')
            ) {
              violations.push(
                `${rel}:${idx + 1} renders untrusted field "${field}" directly`
              );
            }
          }
        }
      });
    }

    expect(violations).toEqual([]);
  });

  it('enforces sourcemap: false and anti-clickjacking headers in vite.config.ts', () => {
    const viteCfg = fs.readFileSync(
      path.resolve(__dirname, '..', 'vite.config.ts'),
      'utf8'
    );
    expect(viteCfg).toContain('sourcemap: false');
    expect(viteCfg).toContain("'X-Frame-Options': 'DENY'");
    expect(viteCfg).toContain("frame-ancestors 'none'");
    expect(viteCfg).toContain("object-src 'none'");
    expect(viteCfg).toContain("script-src 'self'");
  });
});
