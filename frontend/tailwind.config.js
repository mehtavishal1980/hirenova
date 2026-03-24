/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        surface: {
          DEFAULT: '#12121a',
          hover: '#1a1a28',
        },
        border: {
          DEFAULT: '#1f1f30',
          active: '#3b3b5c',
        },
        primary: {
          DEFAULT: '#6c5ce7',
          light: 'rgba(108,92,231,0.15)',
        },
        accent: {
          DEFAULT: '#00cec9',
          light: 'rgba(0,206,201,0.12)',
        },
        muted: '#8888a0',
        faint: '#55556a',
        success: '#00b894',
        warning: '#fdcb6e',
        danger: '#ff6b6b',
      },
      fontFamily: {
        sans: ['Inter', '-apple-system', 'sans-serif'],
        mono: ['JetBrains Mono', 'monospace'],
      },
      animation: {
        'fade-in': 'fadeIn 0.2s ease-out',
        'pulse-slow': 'pulse 2s cubic-bezier(0.4, 0, 0.6, 1) infinite',
      },
      keyframes: {
        fadeIn: {
          from: { opacity: 0, transform: 'translateY(6px)' },
          to: { opacity: 1, transform: 'translateY(0)' },
        },
      },
    },
  },
  plugins: [],
}
