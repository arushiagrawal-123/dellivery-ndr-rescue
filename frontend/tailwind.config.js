/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "system-ui", "-apple-system", "sans-serif"],
      },
      colors: {
        wa: {
          header: "#075E54",
          teal: "#128C7E",
          green: "#25D366",
          outgoing: "#D9FDD3",
          bg: "#EFEAE2",
        },
      },
    },
  },
  plugins: [],
};
