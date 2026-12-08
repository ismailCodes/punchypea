/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    // Templates
    '../../templates/**/*.html',
    '../../**/templates/**/*.html',
    // Theme
    './src/**/*.css',
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"General Sans"', 'ui-sans-serif', 'system-ui', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'sans-serif'],
        display: ['"General Sans"', 'ui-sans-serif', 'system-ui', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'sans-serif'],
      },
      colors: {
        brand: {
          primary: 'var(--brand-primary, #1f1f1f)',
          'primary-hover': 'var(--brand-primary-hover, #333333)',
          secondary: 'var(--brand-secondary, #166534)',
        },
      },
    },
  },
  plugins: [],
}
