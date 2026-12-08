import type { Config } from "tailwindcss";

// Kayla Health's real palette (pulled from their live site CSS) and spacing
// conventions — never their fonts (Inter / DM Serif Display). Font stack is
// the Apple system stack instead (see globals.css).
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  darkMode: "media",
  theme: {
    extend: {
      colors: {
        ink: "#0b2c4c",
        "ink-deep": "#10273d",
        teal: "#08708a",
        coral: "#f87861",
        muted: "#52677a",
        paper: "#fffdf9",
        "paper-cool": "#f8fafc",
        peach: "#fbf0e8",
        mint: "#e8f1ec",
        lavender: "#f1f0f7",
        hairline: "#dfe6e7",
        // Badge/status colors — intentionally low-saturation, not in Kayla's
        // own palette, kept consistent with the warm-professional tone.
        "verified-green": "#3f8f6f",
        "verified-green-bg": "#e6f2ec",
        "verified-yellow": "#b8862f",
        "verified-yellow-bg": "#faf1e2",
        "verified-red": "#c15b4f",
        "verified-red-bg": "#f8e9e7",
      },
      fontFamily: {
        sans: [
          "-apple-system",
          "BlinkMacSystemFont",
          '"SF Pro Text"',
          '"SF Pro Display"',
          '"Segoe UI"',
          "Roboto",
          "system-ui",
          "sans-serif",
        ],
      },
      borderRadius: {
        lg: "1.25rem",
        md: "0.875rem",
        sm: "0.625rem",
      },
      boxShadow: {
        soft: "0 12px 30px rgba(11, 44, 76, 0.06)",
        softer: "0 4px 14px rgba(11, 44, 76, 0.05)",
      },
    },
  },
  plugins: [],
};

export default config;
