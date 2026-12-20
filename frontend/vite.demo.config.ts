import { defineConfig } from "vite";
import solid from "vite-plugin-solid";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  root: "src/demo",
  base: "./",
  publicDir: false,
  envDir: false,
  plugins: [solid(), tailwindcss()],
  build: { outDir: "../../dist-demo", emptyOutDir: true },
});
