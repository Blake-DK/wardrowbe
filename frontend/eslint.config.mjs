import nextCoreWebVitals from 'eslint-config-next/core-web-vitals';

const config = [
  ...nextCoreWebVitals,
  {
    // React Compiler checks new in eslint-plugin-react-hooks 7 (with eslint-config-next 16). This
    // app does not use the compiler, and existing code predates them: reported, not failed.
    rules: {
      'react-hooks/set-state-in-effect': 'warn',
      'react-hooks/refs': 'warn',
      'react-hooks/preserve-manual-memoization': 'warn',
      'react-hooks/immutability': 'warn',
    },
  },
  { ignores: ['.next/**', 'node_modules/**'] },
];

export default config;
