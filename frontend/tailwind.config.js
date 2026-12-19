/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./pages/**/*.{js,jsx}",
    "./components/**/*.{js,jsx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "Manrope",
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "sans-serif",
        ],
        serif: ["'Instrument Serif'", "Georgia", "'Times New Roman'", "serif"],
        display: ["'Instrument Serif'", "Georgia", "'Times New Roman'", "serif"],
      },
      colors: {
        ivory: "#FAF7F2",
        wine: {
          DEFAULT: "#521324",
          deep: "#3E0E1C",
          soft: "#F3E4E7",
        },
        ink: "#171214",
        peach: "#F6E7DA",
        lavender: "#E9E4F2",
        sage: "#E7EDE4",
        blush: "#F7E8E4",
        hairline: "#E7DFD6",
        warmgrey: "#6F6A64",
        stone2: "#A79E94",
        gold: "#C9A227",
        success: "#1F9D63",
        danger: "#D64545",
      },
      borderRadius: {
        card: "20px",
        frame: "24px",
      },
      boxShadow: {
        float: "0 24px 60px -24px rgba(23, 18, 20, 0.28)",
        soft: "0 10px 36px -16px rgba(23, 18, 20, 0.18)",
      },
      maxWidth: {
        site: "1200px",
      },
    },
  },
  plugins: [],
};
