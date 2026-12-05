import js from '@eslint/js';
import globals from 'globals';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  { ignores: ['dist', 'node_modules', 'src/api/schema.d.ts'] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
    },
    rules: {
      'no-eval': 'error',
      'no-implied-eval': 'error',
      'no-new-func': 'error',
      'no-restricted-syntax': [
        'error',
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message:
            'dangerouslySetInnerHTML is forbidden in OpsPilot UI. Render untrusted text as plain text nodes only.',
        },
        {
          selector:
            "AssignmentExpression[left.type='MemberExpression'][left.property.name='innerHTML']",
          message:
            'Direct innerHTML assignment is forbidden in OpsPilot UI. Use React text nodes only.',
        },
        {
          selector:
            "CallExpression[callee.type='MemberExpression'][callee.object.name='document'][callee.property.name='write']",
          message: 'document.write is forbidden in OpsPilot UI.',
        },
      ],
    },
  }
);
