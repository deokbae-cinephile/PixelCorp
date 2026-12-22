/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        // FloppyDisk 형광 초록 테마
        'phosphor': '#39FF14',
        'phosphor-dark': '#020802',
        'crt-green': {
          50: '#f0fff0',
          100: '#dcffdc',
          200: '#b8ffb8',
          300: '#7fff7f',
          400: '#39FF14',
          500: '#00cc00',
          600: '#009900',
          700: '#006600',
          800: '#003300',
          900: '#020802',
        },
      },
      fontFamily: {
        'pixel': ['Galmuri11', 'ui-monospace', 'monospace'],
        'pixel-mono': ['GalmuriMono11', 'ui-monospace', 'monospace'],
      },
      animation: {
        'flicker': 'flicker 0.15s infinite',
      },
      keyframes: {
        flicker: {
          '0%, 100%': { opacity: 1 },
          '50%': { opacity: 0.8 },
        },
      },
    },
  },
  plugins: [],
}
