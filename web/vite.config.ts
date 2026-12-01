import { defineConfig } from "vite";

// GitHub Pages: set BASE_PATH=/<repo>/ (or leave the default relative base, which works
// under any sub-path because the site uses hash routes: #/incident/<id>).
export default defineConfig({
  base: process.env.BASE_PATH ?? process.env.LOCKSTEP_BASE ?? "./",
  build: {
    outDir: "dist",
    target: "es2022",
    chunkSizeWarningLimit: 900,
  },
  server: { port: 5173 },
});
