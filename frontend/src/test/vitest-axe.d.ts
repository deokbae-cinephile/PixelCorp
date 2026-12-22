import type { AxeCore } from 'vitest-axe';

declare module 'vitest' {
  interface Assertion<T = any> {
    toHaveNoViolations(): Promise<void>;
  }
  interface AsymmetricMatchersContaining {
    toHaveNoViolations(): Promise<void>;
  }
}

declare module 'vitest-axe' {
  export const toHaveNoViolations: any;
}
