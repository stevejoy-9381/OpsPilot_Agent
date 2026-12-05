import '@testing-library/jest-dom';
import { configure } from '@testing-library/react';
import * as matchers from 'vitest-axe/matchers';
import { expect } from 'vitest';

expect.extend(matchers);
configure({ asyncUtilTimeout: 4000 });
